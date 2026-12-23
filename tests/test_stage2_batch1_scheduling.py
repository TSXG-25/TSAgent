"""Stage 2 · Batch 1 offline tests covering B1, B2, B4, B5, B7, D4, D6."""
from __future__ import annotations

import asyncio
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from agent import project_cloud, project_research as research
from agent.project_decision import (
    DecisionInput,
    FileAssignment,
    WorkPlan,
    WorkStep,
    assign_single_writers,
    decide,
    propose_work_plan,
)
from agent.project_research import (
    EvidenceClaim,
    TopicQuery,
    _search_round,
    reconcile_evidence_conflicts,
)
from agent.service.contracts import EventStreamRequest, StartRunRequest


def test_b1_single_vs_multi_step_work_plan():
    """B1: Model decides single-step vs multi-step based on task complexity."""
    async def fake_ask(system, data, schema, *, stage, max_tokens=1024):
        req = data["user_request"]
        if "工具" in req:
            return schema.model_validate({
                "mode": "multi_step",
                "rationale": "需要调研、原型开发与独立验收",
                "steps": [
                    {"step_id": "s1", "kind": "research", "owner": "researcher", "goal": "调研旅行清单参考实现", "depends_on": []},
                    {"step_id": "s2", "kind": "prototype", "owner": "programmer", "goal": "实现可保存的旅行清单小样", "depends_on": ["s1"]},
                    {"step_id": "s3", "kind": "verify", "owner": "verifier", "goal": "独立验证勾选重启不丢", "depends_on": ["s2"]},
                ],
            }), {"stage": stage}
        return schema.model_validate({
            "mode": "single_step",
            "rationale": "单步查资料即可完成",
            "steps": [
                {"step_id": "s1", "kind": "research", "owner": "researcher", "goal": "检索旅行清单资料", "depends_on": []},
            ],
        }), {"stage": stage}

    p_find = asyncio.run(propose_work_plan("找资料看看旅行清单怎么做", local_ask=fake_ask))
    p_build = asyncio.run(propose_work_plan("帮我做成一个旅行清单工具", local_ask=fake_ask))
    assert p_find.mode == "single_step" and len(p_find.steps) == 1
    assert p_build.mode == "multi_step" and [s.kind for s in p_build.steps] == ["research", "prototype", "verify"]


def test_b2_verify_cannot_pass_without_candidate_and_dependency():
    """B2: Dependency order is enforced; verify cannot pass before prototype yields a candidate."""
    # Verify without depending on prototype must fail validation
    with pytest.raises(ValueError, match="must depend on a prototype"):
        WorkPlan(
            request="做工具",
            mode="multi_step",
            steps=[
                WorkStep(step_id="s1", kind="prototype", owner="programmer", goal="写代码"),
                WorkStep(step_id="s2", kind="verify", owner="verifier", goal="独立验收", depends_on=[]),
            ],
        )

    plan = WorkPlan(
        request="做工具",
        mode="multi_step",
        steps=[
            WorkStep(step_id="s1", kind="research", owner="researcher", goal="查参考"),
            WorkStep(step_id="s2", kind="prototype", owner="programmer", goal="写代码", depends_on=["s1"]),
            WorkStep(step_id="s3", kind="verify", owner="verifier", goal="独立验收", depends_on=["s2"]),
        ],
    )
    assert [s.step_id for s in plan.ready_steps()] == ["s1"]
    with pytest.raises(ValueError, match="前置依赖"):
        plan.mark_completed("s3")

    plan.mark_completed("s1")
    assert [s.step_id for s in plan.ready_steps()] == ["s2"]
    # Prototype marked completed WITHOUT candidate_ref still blocks verify!
    plan.mark_completed("s2", candidate_ref="")
    assert plan.ready_steps() == []
    with pytest.raises(ValueError, match="候选版本尚未产出"):
        plan.mark_completed("s3")

    # Once candidate_ref is attached, verify becomes ready and can pass
    plan.steps[1].candidate_ref = "commit:abc1234"
    assert [s.step_id for s in plan.ready_steps()] == ["s3"]
    plan.mark_completed("s3")
    assert plan.steps[2].status == "completed"


def test_b4_concurrent_sources_survive_stalled_site(monkeypatch):
    """B4: Concurrent searches return fast-site results even when another source stalls."""
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)

    async def stalled_ddg(self, query, max_results=4):
        await asyncio.sleep(5.0)  # stalls far longer than source_timeout_s
        return SimpleNamespace(sources=[])

    monkeypatch.setattr(research.DuckDuckGoSearchProvider, "available", lambda self: True)
    monkeypatch.setattr(research.DuckDuckGoSearchProvider, "search", stalled_ddg)

    def respond_gh(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"items": [{
            "full_name": "open/fast-repo",
            "default_branch": "main",
            "license": {"spdx_id": "MIT"},
            "description": "Fast result",
            "pushed_at": "2026-12-20T00:00:00Z",
            "html_url": "https://github.com/open/fast-repo",
        }]})

    async def run():
        attempts: list[dict] = []
        t0 = time.perf_counter()
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond_gh)) as client:
            repos, web_docs, leads = await _search_round(
                client,
                [
                    TopicQuery(kind="project", terms="fast agent", strategy="并发测试1"),
                    TopicQuery(kind="mechanism", terms="fast docs", strategy="并发测试2"),
                ],
                1,
                attempts,
                source_timeout_s=0.15,
            )
        elapsed = time.perf_counter() - t0
        return repos, attempts, elapsed

    repos, attempts, elapsed = asyncio.run(run())
    assert elapsed < 1.5  # ran concurrently, not sequentially blocked
    assert len(repos) == 1 and repos[0]["repo"] == "open/fast-repo"
    gh_attempts = [a for a in attempts if a["source"] == "github"]
    ddg_attempts = [a for a in attempts if a["source"] == "duckduckgo"]
    assert all(a["hits"] == 1 for a in gh_attempts)
    assert len(ddg_attempts) == 2 and all("error" in a for a in ddg_attempts)


def test_b5_single_writer_preserves_all_suggestions():
    """B5: Only one writer owns each file; additional writers/reviewers keep suggestions without overwriting."""
    plan = assign_single_writers([
        FileAssignment(worker="luna-a", path="src/checklist.tsx", role="writer", suggestion="实现勾选与本地保存"),
        FileAssignment(worker="luna-b", path="src/checklist.tsx", role="writer", suggestion="增加空状态提示"),
        FileAssignment(worker="qwen-rev", path="./src/checklist.tsx", role="reviewer", suggestion="按钮间距留足 12px"),
        FileAssignment(worker="luna-b", path="tests/checklist.test.tsx", role="writer"),
    ])
    assert plan.writers == {
        "src/checklist.tsx": "luna-a",
        "tests/checklist.test.tsx": "luna-b",
    }
    notes = plan.suggestions["src/checklist.tsx"]
    assert len(notes) == 3
    assert any(n["worker"] == "luna-b" and n["role"] == "reviewer_demoted" and "空状态" in n["suggestion"] for n in notes)
    assert any(n["worker"] == "qwen-rev" and n["role"] == "reviewer" and "12px" in n["suggestion"] for n in notes)


def test_d4_conflict_reconciliation_excludes_stale_price_and_flags_ties():
    """D4: Newer date/version supersedes stale pricing; different scopes partition; ties stay unresolved."""
    claims = [
        EvidenceClaim(claim_id="C-old", subject="deepseek-flash-input-price", value="¥10/M", scope="api", version="v1.0", effective_date="2025-01-01"),
        EvidenceClaim(claim_id="C-new", subject="deepseek-flash-input-price", value="¥2/M", scope="api", version="v2.0", effective_date="2026-12-01"),
        EvidenceClaim(claim_id="C-free", subject="tavily-quota", value="1000/month", scope="free-tier", effective_date="2026-12-01"),
        EvidenceClaim(claim_id="C-pay", subject="tavily-quota", value="pay-per-call", scope="paygo", effective_date="2026-12-01"),
        EvidenceClaim(claim_id="C-tie1", subject="default-timeout", value="30s", scope="default", effective_date="2026-12-01"),
        EvidenceClaim(claim_id="C-tie2", subject="default-timeout", value="60s", scope="default", effective_date="2026-12-01"),
    ]
    active, resolutions = reconcile_evidence_conflicts(claims)
    active_ids = {c.claim_id for c in active}
    # Old price must NOT leak into active claims!
    assert "C-new" in active_ids and "C-old" not in active_ids
    # Different scopes stay side by side
    assert "C-free" in active_ids and "C-pay" in active_ids
    # Tie stays unresolved for D6 escalation
    by_subj = {r.subject: r for r in resolutions}
    assert by_subj["deepseek-flash-input-price"].status == "resolved_by_recency"
    assert by_subj["deepseek-flash-input-price"].superseded_ids == ["C-old"]
    assert by_subj["tavily-quota"].status == "scope_partitioned"
    assert by_subj["default-timeout"].status == "unresolved"
    assert set(by_subj["default-timeout"].conflicting_ids) == {"C-tie1", "C-tie2"}


def test_d6_cloud_only_called_for_genuine_ambiguity(monkeypatch):
    """D6: Unambiguous single option triggers zero cloud calls; conflict escalates to coordinator."""
    cloud_calls = 0

    async def fake_ask(*args, **kwargs):
        nonlocal cloud_calls
        cloud_calls += 1
        return '{"action":"clarify","reason":"两份同日期文档冲突，需用户确认","evidence_refs":["E1"],"acceptance_ids":["price"],"next_check":"确认后重算"}', {"upper_micro_cny": 500}

    monkeypatch.setattr(project_cloud, "ask", fake_ask)

    # Single legal action -> 0 cloud calls
    single = DecisionInput(
        goal="计算预算", phase="verification",
        criteria={"price": "使用新版价格"}, evidence={"E1": "2026-12 价目表"},
        checks={"price": "passed"},
    )
    res_single = asyncio.run(decide(single, "deepseek-flash"))
    assert res_single["decision"]["action"] == "deliver" and res_single["receipt"] is None and cloud_calls == 0

    # Genuine conflict -> 2 options ["investigate", "clarify"] -> calls coordinator
    ambiguous = DecisionInput(
        goal="确认超时阈值", phase="verification",
        criteria={"price": "超时阈值一致"}, evidence={"E1": "冲突记录"},
        checks={"price": "conflict"},
    )
    res_amb = asyncio.run(decide(ambiguous, "deepseek-flash"))
    assert res_amb["decision"]["action"] == "clarify" and cloud_calls == 1


def test_b7_urgent_task_preempts_non_urgent_and_resumes_after(tmp_path: Path):
    """B7: Urgent run pauses active non-urgent run at pause gate, finishes first, then resumes original run."""
    from tests.test_ha_r1_harness import service_at

    async def scenario():
        service, store = service_at(tmp_path)
        order: list[str] = []
        bg_started = asyncio.Event()
        bg_allow_checkpoint = asyncio.Event()

        class FakeLauncher:
            async def start(self, *, session_context, run_context, request):
                view = run_context.durable_store_view
                if request.metadata.get("urgent") is True:
                    view.transition_run_with_event(
                        run_status="RUNNING",
                        event_id=f"start:{view.run_id}",
                        event_type="run_started",
                        timestamp="2026-12-24T00:00:00Z",
                        payload={},
                    )
                    order.append("urgent:start")
                    await asyncio.sleep(0.02)
                    order.append("urgent:done")
                    view.transition_run_with_event(
                        run_status="COMPLETED",
                        event_id=f"done:{view.run_id}",
                        event_type="run_completed",
                        timestamp="2026-12-24T00:00:01Z",
                        payload={},
                    )
                    return
                order.append("bg:step1")
                bg_started.set()
                await bg_allow_checkpoint.wait()
                # Check cooperative pause gate (same gate AgentLoop checks at tool boundary)
                gate = getattr(run_context, "_pause_gate", None)
                if gate is not None:
                    order.append("bg:paused")
                    await gate.wait()
                    order.append("bg:resumed")
                order.append("bg:step2")
                view.transition_run_with_event(
                    run_status="COMPLETED",
                    event_id=f"done:{view.run_id}",
                    event_type="run_completed",
                    timestamp="2026-12-24T00:00:02Z",
                    payload={},
                )

        service._launcher = FakeLauncher()
        try:
            bg_handle = await service.start_run(StartRunRequest(
                tenant_id="t", user_id="u", session_id="s-bg", request_id="r-bg",
                request_text="非紧急调研", origin_planet="sun",
            ))
            await asyncio.wait_for(bg_started.wait(), timeout=2.0)
            # Mark bg run RUNNING in store (as normal runtime does)
            bg_managed = service._runs[bg_handle.run_id]
            bg_managed.run_context.durable_store_view.transition_run_with_event(
                run_status="RUNNING",
                event_id=f"start:{bg_handle.run_id}",
                event_type="run_started",
                timestamp="2026-12-24T00:00:00Z",
                payload={},
            )

            # Now launch an urgent task: it must pause bg, finish first, and resume bg!
            urgent_handle = await service.start_run(StartRunRequest(
                tenant_id="t", user_id="u", session_id="s-urgent", request_id="r-urgent",
                request_text="先做明早要用的材料", origin_planet="sun",
                metadata={"urgent": True},
            ))
            # Wait deterministically until preemption installs the pause gate
            for _ in range(100):
                if getattr(bg_managed.run_context, "_pause_gate", None) is not None:
                    break
                await asyncio.sleep(0.005)
            bg_allow_checkpoint.set()

            async for _ in service.stream_events(EventStreamRequest(
                tenant_id="t", user_id="u", session_id="s-urgent", request_id="ev-u", run_id=urgent_handle.run_id,
            )):
                pass
            async for _ in service.stream_events(EventStreamRequest(
                tenant_id="t", user_id="u", session_id="s-bg", request_id="ev-b", run_id=bg_handle.run_id,
            )):
                pass

            snap_u = store.read_run_snapshot("t", urgent_handle.run_id, session_id="s-urgent")
            snap_b = store.read_run_snapshot("t", bg_handle.run_id, session_id="s-bg")
            assert snap_u.head.run_status == "COMPLETED"
            assert snap_b.head.run_status == "COMPLETED"
            assert order.index("urgent:done") < order.index("bg:step2")
            assert "bg:paused" in order and "bg:resumed" in order
        finally:
            await service.close()

    asyncio.run(scenario())
