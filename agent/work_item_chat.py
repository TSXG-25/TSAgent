"""Omni's work-item turn. The classifier selects a reference, never execution parameters."""
from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Awaitable, Callable, Mapping

import httpx

from agent.flash_budget import BudgetPause, allocation_for_store, record_work_item_cost
from agent.runtime_store import SqliteRuntimeStore
from agent.security import redact_sensitive_text


def _link(task_id: str) -> str:
    return f"[打开事项](#/w/sun?item={task_id})"


@dataclass
class WorkItemChat:
    store: SqliteRuntimeStore
    tenant: str
    user: str
    run_id: str
    text: str
    plan_request: Mapping[str, Any] | None = None
    research_request: Mapping[str, Any] | None = None
    dispatch: Callable[[Any], Awaitable[Any]] | None = None
    stop: Callable[[Any], Awaitable[Any]] | None = None
    search: Callable[[Any], Awaitable[Any]] | None = None
    merged: set[str] | None = None

    async def research(
        self,
        ctx: Any,
        task_id: str,
        public_topic: str,
        *,
        max_retry_rounds: int = 2,
        allow_flash: bool = False,
        goal_items: tuple[str, ...] | list[str] = (),
        collaborative: bool = False,
        max_collab_rounds: int = 3,
        fresh: bool = False,
        query_kinds: tuple[str, ...] = (),
        research_plan: Any | None = None,
        project_summary: str = "",
        rework_attempt: int = 0,
    ) -> str:
        from datetime import datetime, timezone
        from agent.interruption import await_interruptibly
        from agent.project_research import (
            collaborative_research,
            collect_topic_evidence,
            format_public_tech_summary,
            inspect_project_profile,
            render_collaborative_report,
            render_research_report,
            save_research_dossier,
        )

        if query_kinds:
            # Work already owns the private prompt. A public search topic cannot replace it.
            public_topic = redact_sensitive_text(public_topic)
            item = self.store.get_work_item(self.tenant, self.user, task_id)
        else:
            goal = "\n".join([public_topic.strip(), *(g.strip() for g in goal_items if g.strip())])
            item = self.store.update_work_item(
                self.tenant, self.user, task_id, goal=goal, next_step="", draft_if_empty=True,
            )
        if not project_summary and item.repository_root:
            project_summary = format_public_tech_summary(
                await asyncio.to_thread(inspect_project_profile, item.repository_root, public_topic, byte_budget=4096)
            )
        effective_goals = list(goal_items)
        if research_plan is not None and not effective_goals:
            effective_goals = list(research_plan.goals)
        checkpoint_path = (
            Path(self.store.path).resolve().parent
            / "research-checkpoints"
            / f"{item.task_id}.json"
        )
        event_suffix = f":rework{rework_attempt}" if rework_attempt else ""
        if collaborative or allow_flash or effective_goals or fresh:
            from time import monotonic
            started = monotonic()
            def report_round(summary: dict[str, int]) -> None:
                self.store.append_event(
                    self.tenant, ctx.session_id, self.run_id,
                    event_id=f"research-round:{self.run_id}:{summary['round']}{event_suffix}",
                    event_type="project.research_round", timestamp=datetime.now(timezone.utc).isoformat(),
                    payload={"task_id": item.task_id, "rework_attempt": rework_attempt, **summary},
                )

            extra_research: dict[str, Any] = {}
            if research_plan is not None:
                extra_research["research_plan"] = research_plan
            if project_summary:
                extra_research["project_summary"] = project_summary
            draft = await await_interruptibly(
                collaborative_research(
                    public_topic,
                    goal_items=effective_goals,
                    allow_flash=allow_flash,
                    max_rounds=max_collab_rounds,
                    on_round=report_round,
                    checkpoint_path=checkpoint_path,
                    fresh=fresh,
                    query_kinds=query_kinds,
                    **extra_research,
                ),
                view=ctx.cancellation_view,
            )
            # C7: persist a reviewable dossier grouped by goal with exact URL/version/quote
            dossier_path = (
                Path(self.store.path).resolve().parent
                / "research-dossiers"
                / f"{item.task_id}.json"
            )
            save_research_dossier(
                draft, dossier_path, run_id=self.run_id,
                research_plan=research_plan, rework_attempt=rework_attempt,
            )
            record_work_item_cost(
                item.task_id,
                model_micro_cny=draft.new_model_micro_cny,
                search_credits=draft.new_search_credits,
                elapsed_ms=int((monotonic() - started) * 1000),
                note=f"公开调研「{draft.topic[:40]}」{draft.rounds_completed} 轮",
                allocation=allocation_for_store(self.store.path),
            )
            self.store.append_event(
                self.tenant, ctx.session_id, self.run_id, event_id=f"project-research:{self.run_id}{event_suffix}",
                event_type="project.research", timestamp=datetime.now(timezone.utc).isoformat(),
                payload=dict(
                    draft.model_dump(mode="json"),
                    task_id=item.task_id,
                    rework_attempt=rework_attempt,
                    checkpoint_path=str(checkpoint_path),
                    dossier_path=str(dossier_path),
                ),
            )
            return render_collaborative_report(draft)

        extra_collect: dict[str, Any] = {}
        if research_plan is not None:
            extra_collect["research_plan"] = research_plan
        if project_summary:
            extra_collect["project_summary"] = project_summary
        packet = await await_interruptibly(
            collect_topic_evidence(public_topic, max_retry_rounds=max_retry_rounds, **extra_collect),
            view=ctx.cancellation_view,
        )
        self.store.append_event(
            self.tenant, ctx.session_id, self.run_id, event_id=f"project-research:{self.run_id}{event_suffix}",
            event_type="project.research", timestamp=datetime.now(timezone.utc).isoformat(),
            payload=dict(packet.model_dump(mode="json"), task_id=item.task_id, rework_attempt=rework_attempt),
        )
        return render_research_report(packet)

    async def plan(self, ctx: Any, task_id: str, public_topic: str = "", allow_flash: bool = False) -> str:
        from datetime import datetime, timezone
        from agent.interruption import await_interruptibly
        from agent.model_policy import DEEPSEEK_MODEL
        from agent.project_planning import (
            MAX_RESEARCH_REWORKS,
            ResearchReworkRequested,
            explore_project_profile,
            make_plan,
            prior_research_for_item,
            triage_and_brief,
        )
        from agent.project_research import (
            ModelOutputError,
            ResearchPlan,
            capture_visual_baseline_diagnosis,
            format_public_tech_summary,
            inspect_project_profile,
            network_error,
        )

        spec = self.plan_request or {}
        prev_id = str(spec.get("previous_plan_run_id") or "").strip()
        previous_plan_text = ""
        if prev_id:
            previous_plan_text = self.store.read_work_item_plan_text(self.tenant, self.user, task_id, prev_id)
            # Pre-split plans stored a separate reusable draft.
            proposal = self.store.work_item_plan_proposal(self.tenant, prev_id)
            previous_plan_text = proposal.get("revision_text", previous_plan_text)
        item = self.store.begin_work_item_plan(self.tenant, self.user, task_id, self.run_id)
        instruction = self.text
        base = self.store.work_item_base_commit(self.tenant, item)

        def persist(kind: str, record: dict, *, suffix: str = "") -> None:
            self.store.append_event(
                self.tenant, ctx.session_id, self.run_id, event_id=f"{kind}:{self.run_id}{suffix}",
                event_type=f"project.{kind}", timestamp=datetime.now(timezone.utc).isoformat(),
                payload=dict(record, task_id=task_id, baseline=base),
            )

        options = {"research": "mechanism", "skills": "skill", "examples": "project"}
        kinds = tuple(kind for flag, kind in options.items() if spec.get(flag))
        selected = any(key in spec for key in options)
        allocation = allocation_for_store(self.store.path)
        roles: dict[str, Any] = {k: spec[k] for k in ("planner", "coordinator") if k in spec}
        if previous_plan_text:
            roles["previous_plan"] = previous_plan_text
        rework_count = 0
        round_suffix = ""
        if allow_flash:
            roles["on_review"] = lambda record: persist("review", record, suffix=round_suffix)
            roles["on_decision"] = lambda record: persist("decision", record, suffix=round_suffix)
        scope: dict[str, Any] = {}
        case_urls: list[str] = []
        if self.plan_request is not None:
            if spec.get("examples"):
                roles.update(reference_dir=Path(self.store.path).resolve().parent / "plan-references" / self.run_id,
                             case_urls=case_urls)

            def on_plan(text: str, result: dict) -> None:
                scope.update(
                    decision=result.get("decision"),
                    allowed_paths=result["allowed_paths"],
                    verification_command=result["verification_command"],
                    questions=result["questions"],
                    non_goals=result.get("non_goals", []),
                    assets=result.get("assets", []),
                    local_asset_manifest=result.get("local_asset_manifest", ""),
                    reference_images=result.get("reference_images", []),
                    visual_criteria=result.get("visual_criteria", []),
                    visual_viewport=result.get("visual_viewport", "desktop"),
                    visual_check_actions=[{k: v for k, v in step.items() if k != "expect" or v}
                                          for step in result.get("visual_check_actions", [])],
                )

            roles.update(use_skills=spec.get("skills", True), use_examples=spec.get("examples", True), on_plan=on_plan)
            if selected:
                roles["compact"] = True

        from agent.identity_context import load_cross_model_identity_context, render_identity_constraint
        identity_ctx = await load_cross_model_identity_context(self.store, self.tenant, self.user, task_id=task_id)
        planner_name = str(roles.get("planner") or (DEEPSEEK_MODEL if allow_flash else "local"))

        all_calls: list[dict] = []
        preparation_note = ""
        diagnosis = ""
        prior_research: dict[str, Any] = {}
        try:
            async with AsyncExitStack() as stack:
                if base:
                    # Plan on the exact version selected for execution. A candidate can
                    # exist only on its Git branch while the user's checkout stays dirty.
                    from agent.service.codex_work_item import _add_worktree

                    root = Path(stack.enter_context(TemporaryDirectory(prefix="work-plan-"))) / "project"
                    await _add_worktree(stack, Path(item.repository_root), root, base)
                    item = replace(item, repository_root=str(root))

                goal_text = item.goal.strip() or item.original_text
                profile = await asyncio.to_thread(inspect_project_profile, item.repository_root, goal_text)
                if selected:
                    if item.repository_root and base:
                        visual_diag, _ = await capture_visual_baseline_diagnosis(
                            item.repository_root, base, cache_dir=Path(self.store.path).resolve().parent,
                        )
                        if visual_diag:
                            profile["visual_diagnosis"] = visual_diag
                    if item.repository_root and not profile["summary"].get("full_source_included", True):
                        profile, explore_calls = await await_interruptibly(
                            explore_project_profile(
                                item.repository_root, goal_text, profile,
                                planner=planner_name, allocation=allocation,
                            ),
                            view=ctx.cancellation_view,
                        )
                        all_calls.extend(explore_calls)

                    existing_research = (
                        prior_research_for_item(self.store, self.tenant, task_id)
                        if spec.get("reuse_research") else {}
                    )
                    persist("triaging", {"requested_research": bool(kinds), "has_web_entry": bool(profile["summary"].get("has_web_entry"))})
                    decision, _ = await await_interruptibly(
                        triage_and_brief(
                            goal_text, profile, planner=planner_name,
                            requested_research=bool(kinds), research_kinds=kinds,
                            clarified=bool(spec.get("clarified")),
                            revise_plan=bool(spec.get("revise_plan")),
                            previous_plan=previous_plan_text,
                            prior_research=existing_research or None,
                            instruction=instruction if instruction != goal_text else "",
                            allocation=allocation, calls=all_calls,
                        ),
                        view=ctx.cancellation_view,
                    )
                    diagnosis = decision.project_diagnosis

                    if decision.action == "ask_user":
                        cost = sum(call.get("upper_micro_cny", 0) for call in all_calls)
                        if cost:
                            record_work_item_cost(task_id, model_micro_cny=cost, note="方向澄清", allocation=allocation)
                        clarify_text = redact_sensitive_text(decision.project_diagnosis)
                        self.store.append_event(
                            self.tenant, ctx.session_id, self.run_id, event_id=f"project-plan:{self.run_id}",
                            event_type="project.planned", timestamp=datetime.now(timezone.utc).isoformat(),
                            payload={
                                "task_id": task_id, "baseline": base, "phase": "clarify",
                                "diagnosis": clarify_text, "reason": decision.reason,
                                "calls": all_calls, "allowed_paths": [], "verification_command": "",
                                "questions": [q.model_dump(mode="json") for q in decision.questions],
                            },
                        )
                        return clarify_text

                    active_research_plan = (
                        decision.research_plan if decision.action == "research_and_plan" else None
                    )
                    effective_kinds = kinds or ("mechanism", "project")
                    tech_summary = format_public_tech_summary(profile)
                    if active_research_plan is not None:
                        persist("research_plan", {
                            "public_topic": active_research_plan.public_topic,
                            "goals": list(active_research_plan.goals),
                            "out_of_scope": list(active_research_plan.out_of_scope),
                            "reason": decision.reason,
                        })
                        persist("preparing", {"sources": list(effective_kinds)})
                        try:
                            await self.research(
                                ctx, task_id, active_research_plan.public_topic,
                                collaborative=True, query_kinds=effective_kinds, allow_flash=False,
                                fresh=bool(spec.get("fresh")),
                                research_plan=active_research_plan, project_summary=tech_summary,
                            )
                        except (ModelOutputError, httpx.HTTPError) as exc:
                            reason = network_error(exc) if isinstance(exc, httpx.HTTPError) else str(exc)
                            preparation_note = f"准备资料未完成。{reason} 请在方案中安排补查或原型验证，不得声称已核实。"

                    if spec.get("reuse_research") or (active_research_plan is not None and not preparation_note):
                        prior_research = prior_research_for_item(self.store, self.tenant, task_id, case_urls=case_urls)

                    while True:
                        round_suffix = f":r{rework_count}" if rework_count else ""
                        persist("designing", {"preparation_note": preparation_note}, suffix=round_suffix)
                        try:
                            plan, calls = await await_interruptibly(
                                make_plan(
                                    item, public_topic=public_topic.strip(), allow_flash=allow_flash,
                                    prior_research=prior_research, allocation=allocation,
                                    instruction=preparation_note,
                                    identity_context=render_identity_constraint(identity_ctx),
                                    profile=profile, research_plan=active_research_plan,
                                    can_reject_research=bool(
                                        active_research_plan is not None
                                        and not preparation_note
                                        and rework_count < MAX_RESEARCH_REWORKS
                                    ),
                                    **roles,
                                ),
                                view=ctx.cancellation_view,
                            )
                            all_calls.extend(calls)
                            review = scope.get("decision") or {}
                            if (review.get("action") != "investigate" or rework_count >= MAX_RESEARCH_REWORKS
                                    or preparation_note or not (kinds or active_research_plan)):
                                break
                            # Preserve the approved public topic and exclusions for the one follow-up.
                            topic = (active_research_plan.public_topic.strip() if active_research_plan
                                     else public_topic.strip() or (prior_research.get("topic") or "").strip())
                            check = redact_sensitive_text(review["next_check"]).strip()
                            if not topic or not check:
                                break
                            active_research_plan = ResearchPlan(
                                public_topic=topic,
                                goals=[check], search_angles=[check], acceptance_criteria=[check],
                                out_of_scope=active_research_plan.out_of_scope if active_research_plan else [],
                            )
                            roles["previous_plan"] = plan
                            rework_reason = redact_sensitive_text(review["reason"])
                        except ResearchReworkRequested as rework:
                            all_calls.extend(rework.calls)
                            active_research_plan = rework.revised_plan
                            rework_reason = rework.reason
                        rework_count += 1
                        persist("research_rework", {
                            "attempt": rework_count,
                            "reason": rework_reason,
                            "revised_topic": active_research_plan.public_topic,
                            "out_of_scope": list(active_research_plan.out_of_scope),
                        }, suffix=f":{rework_count}")
                        try:
                            await self.research(
                                ctx, task_id, active_research_plan.public_topic,
                                collaborative=True, query_kinds=effective_kinds, allow_flash=False,
                                fresh=True, research_plan=active_research_plan,
                                project_summary=tech_summary, rework_attempt=rework_count,
                            )
                            prior_research = prior_research_for_item(self.store, self.tenant, task_id, case_urls=case_urls)
                        except (ModelOutputError, httpx.HTTPError) as exc:
                            reason = network_error(exc) if isinstance(exc, httpx.HTTPError) else str(exc)
                            preparation_note = f"调研补查未完成。{reason} 请按已有信息与项目现状直接制订方案。"
                else:
                    prior_research = prior_research_for_item(self.store, self.tenant, task_id, case_urls=case_urls)
                    plan, calls = await await_interruptibly(
                        make_plan(
                            item, public_topic=public_topic.strip(), allow_flash=allow_flash,
                            prior_research=prior_research, allocation=allocation,
                            instruction=instruction if self.plan_request is None else preparation_note,
                            identity_context=render_identity_constraint(identity_ctx),
                            **roles,
                        ),
                        view=ctx.cancellation_view,
                    )
                    all_calls.extend(calls)
        except BudgetPause as exc:
            scope.clear()
            scope.update(phase="pause", reason=str(exc), allowed_paths=[], verification_command="", questions=[])
            plan = f"### 规划已暂停\n{exc}。请检查预算或改用本地规划，再更新方案。"
            if draft := roles.get("previous_plan"):
                plan += "\n\n" + draft
        except httpx.HTTPError as exc:
            raise ValueError(f"规划服务未完成请求（{network_error(exc)}）。请检查模型连接后重试，或改选本地千问并关闭云端独立复审。") from exc
        coordination = scope.pop("decision", None)
        if coordination and coordination["action"] != "prototype":
            scope.update(phase="clarify" if coordination["action"] == "clarify" else "pause",
                         reason=redact_sensitive_text(coordination["reason"] + " · " + coordination["next_check"]),
                         allowed_paths=[], verification_command="")
        cost = sum(call.get("upper_micro_cny", 0) for call in all_calls)
        if cost:
            record_work_item_cost(task_id, model_micro_cny=cost, note="项目规划", allocation=allocation)
        self.store.append_event(
            self.tenant, ctx.session_id, self.run_id, event_id=f"project-plan:{self.run_id}",
            event_type="project.planned", timestamp=datetime.now(timezone.utc).isoformat(),
            payload={
                "task_id": task_id, "baseline": base, "phase": "plan", "diagnosis": diagnosis,
                "calls": all_calls, "prior_research": prior_research,
                "preparation_note": preparation_note, **scope,
            },
        )
        return plan

    def candidates(self) -> list[dict[str, str]]:
        return [
            {
                "id": item.task_id,
                "idea": redact_sensitive_text(item.original_text)[:120],
                "goal": redact_sensitive_text(item.goal)[:120],
                "next": redact_sensitive_text(item.next_step)[-120:],
            }
            for item in self.store.list_work_items(self.tenant, self.user, limit=20, exclude=self.merged)
        ]

    async def handle(self, ctx: Any, action: str, target: str, candidates: list[dict[str, str]]) -> str:
        scope = self.tenant, self.user
        if action == "capture" and not target:
            item = self.store.create_work_item(*scope, f"chat:{self.run_id}", self.text)
            return f"已记入收集箱，尚未开工。{_link(item.task_id)}"
        if action == "list":
            lines = [f"- {row['goal'] or row['idea']} {_link(row['id'])}" for row in candidates]
            return "最近的事项\n\n" + "\n".join(lines) if lines else "收集箱里还没有事项。"
        if action == "search":
            needle = target.strip()
            if not needle:
                return "想搜什么？告诉我关键词，比如项目名或里面的一句话。"
            assert self.search is not None
            from agent.service.contracts import SearchWorkItemsRequest

            results = await self.search(SearchWorkItemsRequest(self.tenant, self.user, f"chat:{self.run_id}", needle))
            if not results:
                return f"没有找到包含「{needle}」的事项。可以[查看事项列表](#/w/sun)。"
            lines = [
                f"- {redact_sensitive_text(row.goal or row.original_text)[:120]} {_link(row.task_id)}"
                for row in results[:8]
            ]
            return "找到这些事项\n\n" + "\n".join(lines)
        if action not in {"note", "status", "start", "continue", "pause", "stop", "plan"} or not any(
            row["id"] == target for row in candidates
        ):
            return "还没确定对应的事项。请告诉我项目名或具体要改的部分，也可以[查看事项列表](#/w/sun)。"
        if action == "plan":
            return await self.plan(ctx, target)
        item = self.store.get_work_item(*scope, target)
        title = redact_sensitive_text(item.goal or item.original_text)[:120]
        if action == "note":
            self.store.append_work_item_note(*scope, target, self.text)
            return f"已追加到「{title}」的下一步。执行目标未变，未派发。{_link(item.task_id)}"
        if action == "start" and not item.scope_requested:
            item = self.store.request_work_item_scope(*scope, target)
        runs = self.store.list_work_item_runs(self.tenant, target)
        lines = [f"「{title}」{_link(item.task_id)}"]
        if not item.allowed_paths:
            plan_id = self.store.work_item_plan(*scope, target)
            proposal = self.store.work_item_plan_proposal(self.tenant, plan_id) if plan_id else {}
            if proposal.get("phase") in {"clarify", "pause"}:
                lines.append("等待你更新方案。" + proposal["reason"])
            elif not item.scope_requested:
                lines.append("已记下，尚未开始。点「开始」后可确认范围。")
            else:
                lines.append("等待你确认仓库和允许修改的路径，核验命令可选。")
        else:
            lines.append("范围已确认。")
        if runs:
            progress = self.store.work_item_progress(self.tenant, target).get(runs[0].run_id, {})
            if progress.get("stage") == "awaiting_reply":
                lines.append("等待你的回复。" + progress["detail"])
            else:
                lines.append(f"最近更新的尝试：{runs[0].run_status}。")
        base = self.store.work_item_base_commit(self.tenant, item)
        if base:
            source = "已采用版本" if item.adopted_verification_run_id else "初始基线"
            lines.append(f"续做起点为{source} {base[:12]}。")
        if item.next_step:
            lines.append(f"下一步备忘：{redact_sensitive_text(item.next_step)}")
        if action in {"start", "continue"} and item.aelia_managed:
            from agent.service.contracts import StartWorkItemRequest

            assert self.dispatch is not None
            if any(r.run_status in ("CREATED", "RUNNING", "SUSPENDED", "WAITING_USER") for r in runs):
                lines.append("已有尝试在进行，没有重复派发。")
            else:
                handle = await self.dispatch(StartWorkItemRequest(
                    self.tenant, self.user, f"aelia-{self.run_id}", target, "aelia",
                ))
                lines.append(f"霄正在按已确认范围评估是否派给 Codex。跟踪编号 {handle.run_id}。")
            return "\n\n".join(lines)
        if action == "stop" or (action == "pause" and any(
            r.run_status in ("CREATED", "RUNNING", "SUSPENDED", "WAITING_USER") for r in runs
        )):
            assert self.stop is not None
            from agent.service.contracts import WorkItemLookupRequest

            result = await self.stop(WorkItemLookupRequest(self.tenant, self.user, f"chat:{self.run_id}", target))
            count = len(result.cancelled_run_ids)
            detail = f"取消了 {count} 个进行中的尝试；" if count else "当前没有进行中的尝试；"
            lines.append(f"已停止。{detail}后续自动派发已撤销，已产出的版本保留。想重新开工随时说。")
        elif action == "pause":
            lines.append("当前没有进行中的尝试，本次没有取消任务。")
        elif action in {"start", "continue"} and item.allowed_paths:
            lines.append("本次没有派发。若要执行备忘中的新要求，先修改范围并确认目标，再从事项页派发。")
        return "\n\n".join(lines)
