"""UniversalAgent — 薄层状态机主循环。

Runtime 只做状态迁移。
真正的业务逻辑全部委托给 ExecutionOrchestrator。
这样 Runtime 永远不会变胖。

P0.1: Runtime Recovery —— 最后一道防线。
任何 Exception 都被 Runtime 捕获 → 结构化分类 → 友好回答 → Session 继续。
Python Traceback 永不暴露到 CLI。
"""
import logging
import time
import asyncio
import os
from enum import Enum
from pathlib import Path
from typing import Any, Optional

from agent.event_bus import Subscription
from agent.state import AgentState
from agent.effect_truth import enforce_completion_gate, execution_truth
from agent.goal import GoalState, GoalStatus, GoalVerifier
from agent.inbox import AgentInbox
from agent.runtime_gates import (
    freshness_required_for,
    has_fresh_evidence,
    is_empty_or_punctuation_request,
    output_required,
)
from agent.orchestrator import ExecutionOrchestrator
from agent.bootstrap import print_timings as print_bootstrap_timings
from agent.runtime_context import (
    ApplicationContext,
    RunContext,
    SessionContext,
)
from agent.runtime_budget import RunBudget
from agent.interruption import (
    CancellationSafetyClass,
    InterruptionReason,
    RunInterruptionRequested,
    SafeCancellationBoundary,
    cancellation_scope,
)
from agent.failure import (
    ClassificationSource,
    FailurePolicy,
    failure_fact,
)
from agent.execution_errors import ModelOutputError, ProviderError, stable_error_message

logger = logging.getLogger(__name__)

FACT_EXTRACTION_TIMEOUT = float(os.getenv("TSAGENT_FACT_TIMEOUT", "15"))
DEFAULT_WORKSPACE_ROOT = Path(__file__).resolve().parent.parent


def _has_committed_memory_evidence(result: object) -> bool:
    """Return whether the learning boundary produced a durable commit."""

    commit_evidence = getattr(result, "commit_evidence", None)
    if commit_evidence is None:
        return False
    return any(
        bool(getattr(receipt, "committed", False))
        for receipt in commit_evidence
    )



def _fact_capture_suffix(memory_action: str, facts: object) -> str:
    if memory_action != "remember":
        return ""
    if _has_committed_memory_evidence(facts):
        values = [
            str(getattr(commit, "value", "") or "")
            for commit in getattr(facts, "commit_evidence", ())
            if getattr(commit, "committed", False)
        ]
        detail = ("：" + "、".join(v for v in values if v)) if any(values) else ""
        return f"\n已记住{detail}。"
    return "\n未保存到记忆：没有可确认写入长期记忆的事实。"



_REME_MEMORY_HINT = (
    "只记录有长期价值的实质内容：用户偏好与个人事实、项目决策与结论、"
    "可复用经验、当前进度与卡点。不记录：搜索与调试过程、临时路径、"
    "工具报错原文、一次性约束、聊天过程本身。"
)

# §〇-style handoff budget: one screen, ~30 seconds to resume work.
_HANDOFF_MAX_CHARS = 2000


def _session_handoff(
    state: AgentState, user_input: str, final_answer: str
) -> str:
    """Build the handoff entry: last work, outcome, next step, blocker.

    Only turns with substantive tool effects or an open target produce a
    handoff — the write-back criterion is "did this change something",
    not "did we talk".  Persisted under the canonical `handoff.latest`
    fact key so the newest handoff overwrites (latest-wins), matching
    the §〇 semantics.
    """
    did_work = any(
        task.get("observations") for task in (state.get("plan") or [])
    )
    pending = _runtime_pending_target(state)
    if not did_work and not pending:
        return ""
    status = str(state.get("runtime_terminal_status", "") or "")
    failure = str(state.get("runtime_failure_code", "") or "")
    lines = [
        f"上次: {str(user_input or '')[:120]}",
        f"结果: {status or 'completed'} — {str(final_answer or '')[:300]}",
        f"下一步: {pending or '无'}",
        f"卡点: {failure or '无'}",
    ]
    return "\n".join(lines)[:_HANDOFF_MAX_CHARS]


def _log_reme_task_result(task: "asyncio.Task[str]") -> None:
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.warning(
            "长期记忆记录失败，不影响当前回答: %s",
            stable_error_message(exc, fallback="reme auto_memory failed")[:200],
        )


def _runtime_has_unfinished_work(state: AgentState) -> bool:
    """Project the current Runtime cache to the continuation contract signal.

    Conversation Runtime does not store tasks or plans.  It receives only this
    boolean so a later bare "继续" can distinguish plan resumption from chat.
    """
    tasks = state.get("plan", []) or []
    return any(
        str(task.get("status", "pending")) not in {"succeeded", "skipped"}
        for task in tasks
        if isinstance(task, dict)
    )


def _runtime_pending_target(state: AgentState) -> str:
    """Project one pending target without copying the Runtime plan to Conversation."""
    for task in state.get("plan", []) or []:
        if not isinstance(task, dict):
            continue
        if str(task.get("status", "pending")) in {"succeeded", "skipped"}:
            continue
        target = str(task.get("target", "") or "").strip()
        if target:
            return target
    return ""


def _verified_file_artifacts(state: AgentState) -> list[dict[str, str]]:
    """Project only verifier-approved file outputs for durable publication.

    Executor receipts carry canonical paths and digests, including partial
    files from a failed Task. Finalizer selects still-valid receipts; this
    projection never derives paths from Task.target or the Task's verb.
    """

    return [
        {
            "reference": item["path"],
            "digest": item["digest"],
            "artifact_type": "file",
            "producer_workflow_id": "runtime-execution",
            "producer_stage_id": f"task:{item['producer_task_id']}",
            "producer_task_id": item["producer_task_id"],
        }
        for item in state.get("file_artifact_evidence", [])
        if item["path"] in state.get("verified_artifact_paths", [])
    ]


def _build_run_evidence(
    state: AgentState,
    final_answer: str,
    transitions: int,
    user_input: str = "",
) -> dict:
    """Project the last run into benchmark-safe continuation evidence.

    This is deliberately a small read-only projection. It exposes verifier
    outcomes and resolved targets without making ConversationState own plans,
    tasks, or artifacts.
    """
    tasks = list(state.get("plan", []) or [])
    observations = [
        observation
        for task in tasks
        for observation in (task.get("observations", []) or [])
        if isinstance(observation, dict)
    ]
    snapshot = state.get("conversation_snapshot")
    failed_tasks = [
        task for task in tasks if str(task.get("status", "")) == "failed"
    ]
    pending_tasks = [
        task for task in tasks
        if str(task.get("status", "pending")) not in {"succeeded", "skipped"}
    ]
    failure_code = str(state.get("runtime_failure_code", "") or "")
    budget_exhausted = bool(state.get("budget_exhausted", False))
    terminal_status = str(state.get("runtime_terminal_status", "") or "")
    truth = execution_truth(state)
    freshness_required = freshness_required_for(state)
    source_grounding_required = bool(state.get("source_grounding_required", False))
    fresh_evidence = has_fresh_evidence(state)
    answer_required = output_required(state)
    user_visible_output_verified = bool(str(final_answer or "").strip())
    goal_decision = GoalVerifier.verify(state, final_answer)
    goal_state = GoalState.from_dict(state.get("goal_state")).with_decision(
        goal_decision
    )
    state["goal_state"] = goal_state.to_dict()
    state["goal_evidence"] = [item.to_dict() for item in goal_decision.evidence]
    state["goal_missing"] = list(goal_decision.missing)
    outputs_verified = goal_decision.can_complete
    # Preserve the stable boundary error even when GoalVerifier has already
    # converted a stale COMPLETED status into BLOCKED/FAILED.  The generic
    # runtime fallback below must not hide a more actionable contract reason.
    if "fresh external evidence" in goal_decision.missing:
        failure_code = "RESEARCH_TOOL_UNAVAILABLE"
    elif "user-visible output" in goal_decision.missing:
        failure_code = "MISSING_USER_OUTPUT"
    elif not failure_code and goal_decision.blocker:
        failure_code = goal_decision.blocker
    if not terminal_status:
        terminal_status = (
            "COMPLETED"
            if outputs_verified
            else "BLOCKED"
            if goal_decision.status is GoalStatus.BLOCKED
            else "FAILED_TERMINAL"
        )
    elif terminal_status == "COMPLETED" and not outputs_verified:
        terminal_status = (
            "BLOCKED"
            if goal_decision.status is GoalStatus.BLOCKED
            else "FAILED_TERMINAL"
        )
    elif truth.unresolved_required_effects and terminal_status == "COMPLETED":
        # A stale caller-provided status cannot override missing effect
        # evidence.  The Service launcher consumes this projection to choose
        # run_blocked/run_failed instead of publishing run_completed.
        terminal_status = (
            "BLOCKED" if truth.unsupported_effects else "FAILED_TERMINAL"
        )
    elif truth.unresolved_requested_outcomes and terminal_status == "COMPLETED":
        terminal_status = "FAILED_TERMINAL"
    if (
        (freshness_required or source_grounding_required)
        and not fresh_evidence
        and terminal_status in {"", "COMPLETED"}
    ):
        terminal_status = "BLOCKED"
        failure_code = "RESEARCH_TOOL_UNAVAILABLE"
    if (
        answer_required
        and not user_visible_output_verified
        and terminal_status in {"", "COMPLETED"}
    ):
        terminal_status = "FAILED_TERMINAL"
        failure_code = "MISSING_USER_OUTPUT"
    if not failure_code and truth.unsupported_effects:
        failure_code = "UNSUPPORTED_CAPABILITY"
    if not failure_code and truth.unresolved_required_effects:
        failure_code = "UNVERIFIED_EFFECT"
    if not failure_code and truth.unresolved_requested_outcomes:
        failure_code = "EXECUTION_EVIDENCE_MISSING"
    if not failure_code and failed_tasks:
        failure_code = next(
            (
                str(task.get("error_code", ""))
                for task in failed_tasks
                if str(task.get("error_code", "")).strip()
            ),
            "TASK_EXECUTION_FAILED",
        )
    if not failure_code and terminal_status not in {"", "COMPLETED"}:
        failure_code = "RUNTIME_EXECUTION_INCOMPLETE"
    failed_component = next(
        (
            str(task.get("failed_component", ""))
            for task in failed_tasks
            if str(task.get("failed_component", "")).strip()
        ),
        "runtime",
    )
    failure_class = str(state.get("runtime_failure_class", "") or "")
    if not failure_class:
        failure_class = "provider" if failure_code.startswith("PROVIDER_") else "execution"
    retryable = bool(state.get("runtime_failure_retryable", False)) or failure_code in {
        "PROVIDER_TIMEOUT",
        "PROVIDER_NETWORK",
        "PROVIDER_UNAVAILABLE",
    }
    return {
        "resolved_request": state.get("resolved_request", (state.get("goal_state") or {}).get("objective", "")),
        "goal_missing": list(state.get("goal_missing", [])),
        "action_observations": [
            {
                "task_id": item.get("task_id", ""),
                "tool": item.get("tool", ""),
                "input": dict(item.get("input") or {}),
                "result": {
                    "ok": item["result"].get("ok", False),
                    "verified": item["result"].get("verified", False),
                    "error_code": item["result"].get("error_code", ""),
                    "content": str(item["result"].get("content", ""))[:12000],
                    "content_truncated": len(str(item["result"].get("content", ""))) > 12000,
                },
            }
            for item in AgentInbox.from_dict(state.get("inbox")).next_step[-8:]
            if "result" in item
        ],
        "conversation_intent": state.get("conversation_intent", ""),
        "requires_execution": any(
            outcome != "USER_VISIBLE_OUTPUT"
            for outcome in truth.requested_outcomes
        ) or bool(state.get("conversation_intent") == "continue_plan"),
        "execution_progress": len(observations),
        "verified_success": any(
            observation.get("status") == "succeeded"
            for observation in observations
        ),
        "resolved_target": state.get("resolved_target", ""),
        "resolved_symbol": state.get("resolved_symbol", ""),
        "pending_target": _runtime_pending_target(state),
        "previous_answer": getattr(snapshot, "last_answer", "") if snapshot else "",
        "answer": final_answer or "",
        "answer_required": answer_required,
        "user_visible_output_verified": user_visible_output_verified,
        "freshness_required": freshness_required,
        "source_grounding_required": source_grounding_required,
        "fresh_evidence": fresh_evidence,
        "transitions": transitions,
        "runtime_pending": _runtime_has_unfinished_work(state),
        "terminal_status": terminal_status,
        "terminal_outputs_verified": outputs_verified,
        "effect_truth_ok": truth.can_complete,
        "requested_outcomes": list(truth.requested_outcomes),
        "execution_evidence": [dict(item) for item in truth.execution_evidence],
        "unresolved_requested_outcomes": list(
            truth.unresolved_requested_outcomes
        ),
        "required_effects": [dict(item) for item in truth.required_effects],
        "verified_effects": [dict(item) for item in truth.verified_effects],
        "unsupported_effects": [dict(item) for item in truth.unsupported_effects],
        "failed_effects": [dict(item) for item in truth.failed_effects],
        "unresolved_required_effects": [
            dict(item) for item in truth.unresolved_required_effects
        ],
        "verified_artifacts": _verified_file_artifacts(state),
        "task_failures": [
            {
                "id": str(task.get("id", "")),
                "error": str(task.get("error", ""))[:300],
                "error_code": str(task.get("error_code", "")),
            }
            for task in failed_tasks
        ],
        "failure_code": failure_code,
        "failure_detail": str(state.get("runtime_failure_detail", "") or "")[:300],
        "failure_class": failure_class,
        "failed_component": failed_component,
        "retryable": retryable,
        "budget_exhausted": budget_exhausted,
        "goal_status": goal_decision.status.value,
        "goal_round": goal_state.round,
        "goal_max_rounds": goal_state.max_rounds,
        "goal_contract": goal_state.to_dict(),
        "goal_missing": list(goal_decision.missing),
        "goal_evidence": [item.to_dict() for item in goal_decision.evidence],
        "acceptance_evidence": list(state.get("acceptance_evidence", [])),
    }


def _advance_goal_round(state: AgentState, reason: str) -> bool:
    """Admit one bounded reasoning round before planning or replanning."""
    goal = GoalState.from_dict(state.get("goal_state"))
    next_goal = goal.next_round()
    if next_goal.status is GoalStatus.FAILED and next_goal.blocker:
        state["goal_state"] = next_goal.to_dict()
        state["runtime_terminal_status"] = "FAILED_TERMINAL"
        state["runtime_failure_code"] = next_goal.blocker
        state["budget_exhausted"] = True
        return False
    state["goal_state"] = next_goal.to_dict()
    inbox = AgentInbox.from_dict(state.get("inbox"))
    inbox.add_turn(
        f"Goal round {next_goal.round}/{next_goal.max_rounds}: {reason}"
    )
    state["inbox"] = inbox.to_dict()
    return True


class RuntimeState(str, Enum):
    INIT = "INIT"
    PLAN = "PLAN"
    LOOP = "LOOP"
    FINISH = "FINISH"
    FAIL = "FAIL"


def _build_repo_context(user_input: str, repository_indexer) -> str:
    """根据用户输入搜索相关代码片段。"""
    from agent.security import is_internal_storage_path

    if repository_indexer is None:
        raise RuntimeError("REPOSITORY_INDEX_UNAVAILABLE: request requires a workspace index")
    repository_indexer.ensure_built()
    hits = repository_indexer.search_similar(user_input, k=5)
    hits = [
        hit for hit in hits
        if not is_internal_storage_path(hit.get("path", ""))
    ]
    if not hits:
        return ""
    return "\n\n".join(f"[{h['path']}]\n{h['content']}" for h in hits)


class UniversalAgent:
    """薄层状态机。
    
    职责：
    1. 状态迁移（INIT → PLAN → EXECUTE → FINISH/FAIL）
    2. 初始上下文构建
    3. 调用 Orchestrator 处理各阶段
    4. 耗时统计和输出
    """

    def __init__(
        self,
        user_id: str = "default",
        *,
        tenant_id: str = "default",
        session_context: Optional[SessionContext] = None,
        run_context: Optional[RunContext] = None,
        workspace: Optional[Any] = None,
        failure_policy: Optional[FailurePolicy] = None,
    ):
        self.user_id = user_id
        if session_context is None:
            self._application_context = ApplicationContext(
                workspace_root=(
                    workspace
                    if isinstance(workspace, Path)
                    else DEFAULT_WORKSPACE_ROOT
                ),
            )
            self._session_context = self._application_context.create_session(
                user_id=user_id,
                tenant_id=tenant_id,
            )
            self._owns_session_context = True
        else:
            self._application_context = session_context.application
            self._session_context = session_context
            self._owns_session_context = False
        self._memory_namespace = self._session_context.memory_namespace
        self._memory_view = self._session_context.memory_view
        self._workspace = (
            workspace
            if workspace is not None
            else self._application_context.workspace_root
        )
        self.orchestrator = ExecutionOrchestrator(
            session_context=self._session_context,
        )
        self._timings: dict = {}
        self.last_run_evidence: dict = {}
        self._wall_total_seconds = 0.0
        self._last_timing_profile: dict = {}
        self._pending_execution_target = ""
        self._run_context: Optional[RunContext] = None
        self._task_subscription: Optional[Subscription] = None
        self._failure_policy = failure_policy or FailurePolicy()
        if run_context is not None:
            self.attach_run(run_context)

    @property
    def session_context(self) -> SessionContext:
        return self._session_context

    @property
    def run_context(self) -> Optional[RunContext]:
        return self._run_context

    def close(self) -> None:
        """Release process resources for the attached logical Run."""
        run_context = self._run_context
        self.detach_run()
        if run_context is not None and not run_context.closed:
            run_context.close()
        if self._owns_session_context:
            self._session_context.close()
            self._application_context.close()

    def attach_run(self, run_context: RunContext) -> None:
        """Attach this Agent to an existing logical RunContext."""
        run_context.ensure_open()
        if run_context.session is not self._session_context:
            raise ValueError("RunContext belongs to another SessionContext")
        self._session_context.activate_run(run_context.run_id)
        if self._run_context is not None and self._run_context is not run_context:
            raise RuntimeError("agent is already attached to another RunContext")
        self._run_context = run_context
        bind_run_context = getattr(self.orchestrator, "bind_run_context", None)
        if callable(bind_run_context):
            bind_run_context(run_context)

    def detach_run(self) -> None:
        """Detach the Agent without closing the logical Run or its stores."""
        run_context = self._run_context
        if self._task_subscription is not None:
            self._task_subscription.close()
            self._task_subscription = None
        clear_run_context = getattr(self.orchestrator, "clear_run_context", None)
        if callable(clear_run_context):
            clear_run_context()
        self._run_context = None
        if run_context is not None:
            self._session_context.deactivate_run(run_context.run_id)

    def _ensure_run_subscription(self) -> RunContext:
        """Create or reuse the logical Run and bind its event subscription."""
        run_context = self._run_context
        if run_context is None:
            run_context = self._session_context.create_run(workspace=self._workspace)
            self.attach_run(run_context)
        else:
            run_context.ensure_open()
            bind_run_context = getattr(self.orchestrator, "bind_run_context", None)
            if callable(bind_run_context):
                bind_run_context(run_context)
        if self._task_subscription is None:
            self._task_subscription = run_context.event_bus.subscribe(
                "task_end", self._on_task_end,
            )
        return run_context

    def _emit(self, event_type: str, data: object) -> None:
        if self._run_context is None:
            raise RuntimeError("agent has no active RunContext")
        self._run_context.event_bus.emit(event_type, data)

    def _emit_progress(self, event_type: str, data: object) -> None:
        """Emit optional UI progress only when a scoped Run bus is present."""

        run_context = self._run_context
        event_bus = getattr(run_context, "event_bus", None)
        if event_bus is not None:
            event_bus.emit(event_type, data)

    async def _on_task_end(self, data):
        print(f"[EVENT] Task {data['task']} ended with {data['status']}")

    def _print_timing_summary(self) -> dict:
        print_bootstrap_timings()
        # Merge orchestrator timings
        orch_timings = self.orchestrator.get_timings()
        all_timings = dict(self._timings)
        all_timings.update(orch_timings)
        # ``plan`` used to duplicate the nested ``plan_llm`` span.  Keep the
        # canonical child span and report wall time separately from summed
        # exclusive spans so nested instrumentation cannot inflate TOTAL.
        if (
            "plan" in all_timings
            and "plan_llm" in all_timings
            and abs(all_timings["plan"] - all_timings["plan_llm"]) < 0.01
        ):
            all_timings.pop("plan", None)
        exclusive_total = sum(max(float(value), 0.0) for value in all_timings.values())
        wall_total = self._wall_total_seconds or exclusive_total
        print("=" * 50)
        print("⚡ 执行耗时 Profile")
        print("=" * 50)
        for name, elapsed in sorted(all_timings.items(), key=lambda x: -x[1]):
            pct = (elapsed / wall_total * 100) if wall_total > 0 else 0
            bar = "█" * int(pct / 5) + "░" * (20 - int(pct / 5))
            print(f"  {name:20s} {elapsed:>6.2f}s  {bar} {pct:.0f}%")
        print(f"  {'EXCLUSIVE TOTAL':20s} {exclusive_total:>6.2f}s")
        print(f"  {'WALL TOTAL':20s} {wall_total:>6.2f}s")
        print("=" * 50 + "\n")
        self._last_timing_profile = {
            "wall_total": round(wall_total, 3),
            "exclusive_total": round(exclusive_total, 3),
            "spans": {name: round(float(value), 3) for name, value in all_timings.items()},
            "llm_calls": sum(
                1 for name in all_timings if name.endswith("llm") or name == "answer_gen"
            ),
            "replan_count": int(getattr(self.orchestrator, "replan_count", 0)),
        }
        return dict(self._last_timing_profile)

    def _recover(self, e: Exception, user_input: str, user_id: str) -> str:
        """Runtime Recovery：异常 → 结构化分类 → 友好回答 → Session 继续。

        返回最终答案；Traceback 永不暴露到 CLI。
        """
        layer, code, friendly = self._classify(e)
        error_message = stable_error_message(e, fallback="runtime failure")
        failure = failure_fact(
            code,
            message=error_message,
            component=layer,
            classification_source=ClassificationSource.LEGACY_FALLBACK,
        )
        directive = self._failure_policy.resolve(failure, {})
        logger.error(
            "Runtime recovered: layer=%s code=%s error=%s",
            layer,
            code,
            error_message,
        )
        # 结构化记录（供 Recovery Dataset / Metrics）
        self._emit("runtime_recovered", {
            "layer": layer,
            "error_code": code,
            "error": error_message[:300],
            "recovery_directive": directive.to_dict(),
        })
        answer = f"抱歉，刚才在处理「{user_input[:30]}」时遇到了一点问题（{friendly}），请换一种说法再试试。"
        return answer

    @staticmethod
    def _classify(e: Exception) -> tuple:
        """异常 → (layer, error_code, friendly_hint)。"""
        if isinstance(e, ModelOutputError):
            return "provider", e.code, "模型输出自动修正后仍不符合要求"
        if isinstance(e, ProviderError):
            return "provider", e.code, "LLM 服务调用失败"
        name = type(e).__name__
        msg = str(e)
        if "unexpected keyword" in msg or "TypeError" in msg:
            return "integration", "TOOL_CONTRACT", "接口参数不匹配"
        if "TimeoutError" in name or "timeout" in msg.lower():
            return "tool", "TOOL_TIMEOUT", "工具执行超时"
        if "ValidationError" in name or "validation" in msg.lower():
            return "compiler", "CONTRACT_VIOLATION", "计划不合法"
        if "KeyError" in name or "IndexError" in name:
            return "runtime", "DATA_ACCESS", "内部数据访问异常"
        return "runtime", f"{name.upper()}", "内部错误"

    async def run(self, user_input: str) -> str:
        """Run one message inside the attached logical RunContext."""
        self._ensure_run_subscription()
        view = (
            self._run_context.cancellation_view
            if self._run_context is not None
            else None
        )
        with cancellation_scope(view):
            try:
                self._interruption_boundary(SafeCancellationBoundary.BEFORE_PLANNER)
                if is_empty_or_punctuation_request(user_input):
                    return self._run_invalid_request(user_input)
                return await self._run_in_context(user_input)
            except RunInterruptionRequested as interruption:
                return self._interrupted_result(interruption)

    def _evidence_workspace_root(self) -> Optional[Path]:
        workspace = (
            getattr(self._run_context, "workspace", None)
            if self._run_context is not None
            else None
        ) or getattr(self, "_workspace", None)
        if workspace is None:
            return None
        try:
            # Path.root is the anchor "/" — never getattr(root, "root", root).
            if isinstance(workspace, (str, Path)):
                return Path(workspace)
            return Path(workspace.root)
        except (TypeError, ValueError, AttributeError):
            return None

    def _workspace_change_evidence(self, state: AgentState) -> Optional[dict]:
        baseline = state.get("_workspace_baseline")
        root = self._evidence_workspace_root()
        if not isinstance(baseline, dict) or root is None or not root.is_dir():
            return None
        from agent.workspace_diff import diff_workspace, snapshot_workspace

        return diff_workspace(
            baseline, snapshot_workspace(root, capture_content=False)
        )

    def _run_invalid_request(self, user_input: str) -> str:
        """Reject an empty/punctuation-only request without cognition calls."""

        answer = "当前输入为空或仅包含标点，请提供具体问题或任务。"
        self.last_run_evidence = {
            "terminal_status": "BLOCKED",
            "terminal_outputs_verified": False,
            "runtime_pending": False,
            "task_failures": [],
            "failure_code": "INVALID_REQUEST",
            "failure_class": "input",
            "failed_component": "input_validation",
            "retryable": False,
            "answer": answer,
            "answer_required": True,
            "user_visible_output_verified": True,
            "freshness_required": False,
            "source_grounding_required": False,
            "fresh_evidence": True,
            "effect_truth_ok": True,
            "request_output": False,
        }
        return answer

    def _interruption_boundary(
        self,
        boundary: SafeCancellationBoundary,
        safety_class: CancellationSafetyClass = CancellationSafetyClass.BOUNDARY_ONLY,
    ) -> None:
        run_context = self._run_context
        if run_context is None or run_context.cancellation_view is None:
            return
        run_context.cancellation_view.raise_if_requested(boundary, safety_class)

    def _memory_learning_source_ref(self) -> str:
        if self._run_context is not None:
            return f"run:{self._run_context.run_id}"
        return f"session:{self._memory_namespace}"

    def _interrupted_result(self, signal: RunInterruptionRequested) -> str:
        """Publish process-local evidence; Launcher owns durable convergence."""

        intent = signal.observation.record.intent
        timed_out = intent.reason is InterruptionReason.RUN_TIMEOUT
        answer = (
            "本次运行已达到时间上限，并在安全边界停止。"
            if timed_out
            else "已收到取消请求，本次运行已在安全边界停止。"
        )
        partial = signal.execution_evidence
        artifacts = list(partial.get("verified_artifacts", []))
        artifact_paths = [
            str(item["reference"])
            for item in artifacts
            if str(item.get("reference", "")).strip()
        ]
        if artifact_paths:
            answer += " 已核验并保留的文件：" + "、".join(artifact_paths) + "。"
        completed_actions = list(partial.get("completed_actions", []))
        if completed_actions:
            summaries = [
                f"{item['verb']} {item['target']}".strip()
                for item in completed_actions
                if str(item.get("verb", "")).strip()
                or str(item.get("target", "")).strip()
            ]
            if summaries:
                answer += " 已完成步骤：" + "；".join(summaries) + "。"
        interrupted_action = partial.get("interrupted_action")
        if isinstance(interrupted_action, dict):
            action_summary = " ".join(
                value
                for value in (
                    str(interrupted_action.get("verb", "") or "").strip(),
                    str(interrupted_action.get("target", "") or "").strip(),
                )
                if value
            )
            answer += " 尚未完成的步骤：" + (
                action_summary or "当前步骤"
            ) + "。"
            if interrupted_action.get("side_effect_state") == "UNKNOWN":
                target = str(interrupted_action.get("target", "") or "").strip()
                label = f"「{target}」" if target else "当前步骤"
                answer += f"{label}的执行效果未能确认，未自动重放。"
        self.last_run_evidence = {
            "terminal_status": "CANCELLING",
            "terminal_outputs_verified": False,
            "runtime_pending": True,
            "task_failures": [],
            "failure_code": intent.reason.value,
            "interruption_requested": True,
            "interruption_request_id": intent.request_id,
            "interruption_reason": intent.reason.value,
            "interruption_phase": intent.phase.value,
            "interruption_boundary": signal.observation.boundary.value,
            "interruption_intent_revision": intent.revision,
            "partial_execution_evidence": dict(partial),
            "verified_artifacts": artifacts,
            "completed_actions": completed_actions,
            "interrupted_action": interrupted_action,
            "answer": answer,
            "answer_required": True,
            "user_visible_output_verified": True,
        }
        return answer

    async def _run_in_context(self, user_input: str) -> str:
        """State machine body; caller owns the RunContext lifecycle."""
        # ── 初始化 ──
        self._timings = {}
        self.orchestrator.reset_timings()
        self.orchestrator.replan_count = 0
        budget = RunBudget.from_env()
        budget.start()
        bind_budget = getattr(self.orchestrator, "bind_run_budget", None)
        if callable(bind_budget):
            bind_budget(budget)
        t0 = time.perf_counter()

        normalized_input = user_input
        context = {"runtime_pending_target": self._pending_execution_target}
        repo_context = ""

        self._timings["init"] = round(time.perf_counter() - t0, 3)

        # ── 状态机循环 ──
        rt_state = RuntimeState.INIT
        state: AgentState = {
            "messages": [],
            "plan": [],
            "current_task_index": 0,
            "artifacts": {},
            "memory_context": "\n\n".join(
                part for part in (context.get("long_term", ""), context.get("facts", ""))
                if part
            ),
            "repo_context": repo_context,
            "retries": 0,
            "workflow": None,
            "answer_required": True,
            "fresh_evidence": False,
            "request_output": False,
            "original_request": user_input,
            "goal_state": GoalState(
                objective=user_input,
                max_rounds=budget.max_goal_rounds,
            ).to_dict(),
            "goal_evidence": [],
            "goal_missing": [],
            "acceptance_evidence": [],
            "inbox": AgentInbox(next_turn=[user_input]).to_dict(),
            "execution_mode": "result_driven",
        }
        best_answer = None
        loop_started = time.perf_counter()
        transitions = 0
        runtime_terminal_status = ""
        runtime_failure_code = ""
        budget_exhausted = False

        # ── 状态机循环（P0.1: Runtime Recovery 最后防线）──
        try:
            while rt_state not in (RuntimeState.FINISH, RuntimeState.FAIL):
                transitions += 1
                if not budget.consume_transition():
                    budget_code = budget.exhausted_code()
                    logger.warning(
                        "Runtime execution budget exhausted: code=%s transitions=%s elapsed=%.1fs",
                        budget_code,
                        transitions,
                        time.perf_counter() - loop_started,
                    )
                    best_answer = best_answer or "任务执行达到时间或步骤上限，已停止继续重试。"
                    runtime_terminal_status = "FAILED_TERMINAL"
                    runtime_failure_code = budget_code or "RUNTIME_BUDGET_EXHAUSTED"
                    budget_exhausted = True
                    state["runtime_terminal_status"] = runtime_terminal_status
                    state["runtime_failure_code"] = runtime_failure_code
                    state["budget_exhausted"] = True
                    rt_state = RuntimeState.FINISH
                    break

                if rt_state == RuntimeState.INIT:
                    rt_state = RuntimeState.PLAN

                elif rt_state == RuntimeState.PLAN:
                    self._emit_progress("stage_started", {
                        "stage_id": "planning",
                        "phase": "planning",
                    })
                    if not _advance_goal_round(state, "plan/reason"):
                        rt_state = RuntimeState.FINISH
                        continue
                    # 委托 Orchestrator
                    self._interruption_boundary(
                        SafeCancellationBoundary.BEFORE_PLANNER
                    )
                    state, next_state, answer = await self.orchestrator.plan(
                        user_input=normalized_input,
                        user_id=self._memory_namespace,
                        context=context,
                        repo_context=repo_context,
                        runtime_state=state,
                    )
                    if answer:
                        best_answer = answer
                    self._interruption_boundary(
                        SafeCancellationBoundary.AFTER_PLANNER
                    )
                    self._emit_progress("stage_completed", {
                        "stage_id": "planning",
                        "phase": "planning",
                        "task_count": len(state.get("plan", []) or []),
                    })
                    rt_state = RuntimeState[next_state] if isinstance(next_state, str) else next_state

                elif rt_state == RuntimeState.LOOP:
                    self._emit_progress("stage_started", {
                        "stage_id": "loop",
                        "phase": "execution",
                    })
                    self._interruption_boundary(
                        SafeCancellationBoundary.BEFORE_TOOL
                    )
                    answer = await self.orchestrator.run_loop(
                        state,
                        normalized_input,
                        self._memory_namespace,
                    )
                    if answer:
                        best_answer = answer
                    self._emit_progress("stage_completed", {
                        "stage_id": "loop",
                        "phase": "execution",
                    })
                    rt_state = RuntimeState.FINISH

        except RunInterruptionRequested as interruption:
            # Cooperative control flow must reach ``run()`` so the Service
            # launcher can converge the durable intent instead of recording a
            # generic Runtime failure.
            self.orchestrator.verify_goal(
                state,
                "Runtime interrupted before final delivery.",
            )
            artifacts = _verified_file_artifacts(state)
            touched_paths = {
                str(path).replace("\\", "/").strip("/")
                for path in interruption.execution_evidence.get("files_written", [])
                if str(path).strip()
            }
            for operation in interruption.execution_evidence.get("file_operations", []):
                if isinstance(operation, dict):
                    touched_paths.update(
                        str(operation[key]).replace("\\", "/").strip("/")
                        for key in ("path", "source", "destination")
                        if str(operation.get(key, "")).strip()
                    )
            artifacts = [
                item for item in artifacts
                if str(item["reference"]).replace("\\", "/").strip("/")
                not in touched_paths
            ]
            completed_actions = []
            for task in state.get("plan", []) or []:
                if not isinstance(task, dict) or str(task.get("status", "")) != "succeeded":
                    continue
                observations = [
                    str(observation.get("summary", "")).strip()
                    for observation in task.get("observations", []) or []
                    if isinstance(observation, dict)
                    and str(observation.get("summary", "")).strip()
                ]
                completed_actions.append({
                    "task_id": str(task.get("id", "")),
                    "verb": str(task.get("verb", "")),
                    "target": str(task.get("target", "")),
                    "observations": observations,
                })
            active_task = next((
                task for task in state.get("plan", []) or []
                if isinstance(task, dict)
                and str(task.get("status", "pending"))
                not in {"succeeded", "skipped", "failed"}
            ), None)
            interrupted_action = None
            if active_task is not None:
                verb = str(active_task.get("verb", "")).lower()
                interrupted_action = {
                    "task_id": str(active_task.get("id", "")),
                    "verb": verb,
                    "target": str(active_task.get("target", "")),
                    "side_effect_state": (
                        "NONE"
                        if verb in {"read", "search", "fetch", "list", "explain", "analyze"}
                        else "UNKNOWN"
                    ),
                }
                for key in ("completed_tool", "files_written", "file_operations"):
                    if key in interruption.execution_evidence:
                        interrupted_action[key] = interruption.execution_evidence[key]
            interruption.execution_evidence.update({
                "verified_artifacts": artifacts,
                "completed_actions": completed_actions,
                "interrupted_action": interrupted_action,
            })
            raise
        except Exception as e:
            # P0.1: Runtime Recovery —— 不暴露 Traceback，Session 继续
            print(f"  ⚠️ Runtime 捕获异常并恢复: {type(e).__name__}")
            best_answer = self._recover(e, user_input, self._memory_namespace)
            runtime_terminal_status = "FAILED_TERMINAL"
            runtime_failure_code = e.code if isinstance(e, (ProviderError, ModelOutputError)) else "RUNTIME_EXCEPTION"
            state["runtime_terminal_status"] = runtime_terminal_status
            state["runtime_failure_code"] = runtime_failure_code
            # Persist a sanitized diagnostic into the durable failure payload;
            # the traceback itself is never exposed to the user.
            state["runtime_failure_detail"] = (
                f"{type(e).__name__}: {stable_error_message(e)[:200]}"
            )
            rt_state = RuntimeState.FINISH

        # ExecutionStage/Planner store deterministic terminal facts in the
        # AgentState.  Carry them back to the launcher before applying the
        # generic FAIL fallback; otherwise a deliberate BLOCKED/FAILED result
        # is overwritten as REPLAN_EXHAUSTED.
        runtime_terminal_status = runtime_terminal_status or str(
            state.get("runtime_terminal_status", "") or ""
        )
        runtime_failure_code = runtime_failure_code or str(
            state.get("runtime_failure_code", "") or ""
        )
        if rt_state == RuntimeState.FAIL and not runtime_failure_code:
            runtime_terminal_status = "FAILED_TERMINAL"
            runtime_failure_code = "REPLAN_EXHAUSTED"
            state["runtime_terminal_status"] = runtime_terminal_status
            state["runtime_failure_code"] = runtime_failure_code

        # Finalizer also enforces this boundary for direct callers.  Keeping a
        # Runtime-level projection here guarantees Service terminal evidence
        # cannot be based on a successful-looking answer.
        effect_truth = enforce_completion_gate(state)
        if not effect_truth.can_complete:
            runtime_terminal_status = str(
                state.get("runtime_terminal_status", "FAILED_TERMINAL")
            )
            runtime_failure_code = str(
                state.get("runtime_failure_code", "UNVERIFIED_EFFECT")
            )

        # ── 最终输出 ──
        final_answer = await self.orchestrator.finalize(
            state=state,
            user_input=user_input,
            user_id=self._memory_namespace,
            best_answer=best_answer,
        )
        # Fact extraction is an optional post-turn projection. It is selected
        # only for explicit personal-fact statements, so it cannot delay chat,
        # research, repository, or ordinary execution requests.
        if (
            str(state.get("intent_memory_action", "") or "") == "remember"
            and str(state.get("runtime_terminal_status", ""))
            not in {"CANCELLED", "TIMED_OUT"}
        ):
            fact_started = time.perf_counter()
            captured_facts: object = {}
            try:
                captured_facts = await asyncio.wait_for(
                    self._memory_view.learn_from_interaction(
                        user_input,
                        source_ref=self._memory_learning_source_ref(),
                        memory_action=str(state.get("intent_memory_action", "") or ""),
                        facts=list(state.get("intent_memory_facts") or []),
                    ),
                    timeout=FACT_EXTRACTION_TIMEOUT,
                )
            except asyncio.TimeoutError:
                logger.warning("回答后的事实抽取超时，不影响当前回答")
            except Exception as exc:
                logger.warning(
                    "回答后的事实抽取失败，不影响当前回答: %s",
                    stable_error_message(exc, fallback="fact learning failed")[:200],
                )
            self._timings["fact_extraction_post"] = round(
                time.perf_counter() - fact_started, 3
            )
            final_answer = final_answer + _fact_capture_suffix(
                str(state.get("intent_memory_action", "") or ""), captured_facts,
            )
        # Long-term memory handoff: the ReMe sidecar decides what from this
        # completed turn is durable.  Fire-and-forget so a missing service
        # can never delay or fail the response path.
        if str(state.get("runtime_terminal_status", "")) not in {
            "CANCELLED",
            "TIMED_OUT",
        }:
            # §〇-style handoff: a bounded "last work / outcome / next /
            # blocker" entry under `handoff.latest` (latest-wins), read
            # back through the same facts channel as other memory.
            handoff = _session_handoff(state, user_input, final_answer)
            if handoff:
                from agent.services.memory_service import workspace_slug

                try:
                    await asyncio.wait_for(
                        self._memory_view.learn_from_interaction(
                            handoff,
                            memory_action="remember",
                            facts=[
                                {
                                    "category": "handoff",
                                    "key": f"latest.{workspace_slug(self._workspace)}",
                                    "memory_type": "fact",
                                    "value": handoff,
                                }
                            ],
                            source_ref=self._memory_learning_source_ref(),
                        ),
                        timeout=FACT_EXTRACTION_TIMEOUT,
                    )
                except asyncio.TimeoutError:
                    logger.warning("交接记忆写入超时，不影响当前回答")
                except Exception as exc:
                    logger.warning(
                        "交接记忆写入失败，不影响当前回答: %s",
                        stable_error_message(exc, fallback="handoff learn failed")[:200],
                    )
            from agent.mcp.reme import reme_auto_memory, reme_enabled

            if reme_enabled(self._session_context.memory_scope):
                reme_task = asyncio.create_task(
                    reme_auto_memory(
                        [
                            {"role": "user", "content": user_input},
                            {"role": "assistant", "content": final_answer},
                        ],
                        session_id=self._session_context.session_id,
                        request_id=(
                            f"run:{self._run_context.run_id}"
                            if self._run_context is not None
                            else ""
                        ),
                        memory_hint=_REME_MEMORY_HINT,
                    )
                )
                reme_task.add_done_callback(_log_reme_task_result)
        # ── v2.1B-1：会话状态更新（ADR-0013；每轮 answer 后）──
        conversation_diagnostic = None
        try:
            conversation_tracker = self._session_context.conversation_tracker
            conversation_tracker.update(
                user_id=self._memory_namespace,
                user_input=user_input,
                assistant_answer=final_answer,
                intent=getattr(self.orchestrator, "last_intent", None),
                runtime_pending=_runtime_has_unfinished_work(state),
            )
        except (AttributeError, ImportError, KeyError, TypeError) as exc:
            from agent.diagnostics import handle_contract_violation

            event = handle_contract_violation(
                boundary="runtime",
                operation="conversation_tracker.update",
                expected="ConversationTracker.update(user_id/user_input/assistant_answer/intent/runtime_pending)",
                error=exc,
                event_bus_instance=(
                    self._run_context.event_bus if self._run_context is not None else None
                ),
                diagnostics=(
                    self._run_context.diagnostics if self._run_context is not None else None
                ),
            )
            conversation_diagnostic = {
                "type": "contract_violation",
                "event_id": event.id,
                "failure": event.failure,
            }
        self._pending_execution_target = _runtime_pending_target(state)
        if runtime_terminal_status:
            state["runtime_terminal_status"] = runtime_terminal_status
        if runtime_failure_code:
            state["runtime_failure_code"] = runtime_failure_code
        if budget_exhausted:
            state["budget_exhausted"] = True
        self.last_run_evidence = _build_run_evidence(
            state, final_answer, transitions, user_input,
        )
        workspace_changes = self._workspace_change_evidence(state)
        if workspace_changes:
            self.last_run_evidence["workspace_changes"] = workspace_changes
        if conversation_diagnostic:
            self.last_run_evidence["diagnostics"] = [conversation_diagnostic]
        self._wall_total_seconds = time.perf_counter() - t0
        self.last_run_evidence["timing"] = self._print_timing_summary()
        return final_answer
