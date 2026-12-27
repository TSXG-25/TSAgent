"""Focused contracts for the native tool-calling AgentLoop."""
import asyncio
from types import SimpleNamespace

import pytest

from agent.cognition.effect_authorization import EffectAuthorization
from agent.cognition.execution_need import RequestedOutcome
from agent.goal import GoalState
from agent.llm import ChatTurn, ToolCall
from agent.loop.runner import AgentLoop
from agent.loop.toolset import build_toolset


def _turn(*tool_calls, content=""):
    return ChatTurn(
        content=content,
        tool_calls=tuple(
            ToolCall(id=f"call-{index}", name=name, arguments=dict(arguments))
            for index, (name, arguments) in enumerate(tool_calls)
        ),
    )


def _scripted(turns):
    """Stub achat returning queued ChatTurns."""
    queue = list(turns)
    calls = []

    async def achat(messages, tools=None, **_kwargs):
        calls.append(list(messages))
        assert queue, "scripted achat exhausted"
        return queue.pop(0)

    return achat, calls


def _orchestrator(tmp_path):
    from agent.event_bus import EventBus
    from agent.executor.contract import executor_factory
    from agent.orchestrator.executor import ExecutionStage
    from agent.services.workspace_service import WorkspaceService

    workspace = WorkspaceService.scoped(
        tmp_path, event_bus=EventBus(), build_index=False,
    )
    orch = SimpleNamespace(
        _timings={},
        run_budget=None,
        run_context=SimpleNamespace(
            writing=None,
            desktop_target=None,
            chat_only=False,
            desktop=None,
            workspace=workspace,
            cancellation_view=None,
            event_bus=EventBus(),
            artifacts=SimpleNamespace(),
            repository_indexer=None,
        ),
    )
    orch._executor = ExecutionStage(orch)
    orch.verify_goal = lambda state, answer: SimpleNamespace(
        missing=list(state.get("_scripted_gaps", [])),
    )
    return orch


def _mutation_state(**extra):
    state = {
        "requested_outcomes": ["USER_VISIBLE_OUTPUT", "FILE_MUTATION"],
        "artifact_required": True,
        "goal_state": GoalState(objective="写个文件", max_rounds=3).to_dict(),
        "inbox": {"next_step": [], "next_turn": []},
        "resolved_request": "写个文件",
    }
    state.update(extra)
    return state


def test_write_file_then_final_answer_records_task_and_inbox(
    monkeypatch, tmp_path,
):
    orch = _orchestrator(tmp_path)
    achat, _calls = _scripted([
        _turn(("write_file", {"path": "output/a.txt", "content": "hello"})),
        _turn(content="已写入 output/a.txt"),
    ])
    monkeypatch.setattr("agent.llm.llm.achat", achat)
    state = _mutation_state()

    answer = asyncio.run(
        AgentLoop(orch).run(state, user_input="写个文件", user_id="u")
    )

    assert answer == "已写入 output/a.txt"
    assert (tmp_path / "output/a.txt").read_text() == "hello"
    assert state["plan"][0]["status"] == "succeeded"
    assert state["plan"][0]["id"] == "loop-1"
    assert state["inbox"]["next_step"][0]["result"]["ok"] is True


def test_unauthorized_tool_is_never_exposed_or_executed(monkeypatch, tmp_path):
    orch = _orchestrator(tmp_path)
    # Empty outcomes → FILE_MUTATION not authorized → mutation tools hidden.
    authorization = EffectAuthorization(
        requested_outcomes=(RequestedOutcome.USER_VISIBLE_OUTPUT,),
        write_scopes=(),
    )
    names = set(build_toolset(authorization))
    assert "write_file" not in names
    assert "read_file" in names
    chat = build_toolset(authorization, chat_only=True)
    assert "read_file" not in chat
    assert not any(tool.side_effects for tool in chat.values())
    assert all(name.startswith(("web_", "browser_")) for name in chat)

    # Even if the model calls it anyway, the effect is denied per call:
    # UNKNOWN_TOOL for a hidden tool, EFFECT_SCOPE_VIOLATION for an
    # in-catalog but out-of-scope action.  No side effect happens either way.
    state = {
        "requested_outcomes": ["USER_VISIBLE_OUTPUT"],
        "goal_state": GoalState(objective="聊聊", max_rounds=1).to_dict(),
        "inbox": {"next_step": [], "next_turn": []},
    }
    seen_tool_errors = []

    turns = iter([
        _turn(("write_file", {"path": "output/x.txt", "content": "x"})),
        _turn(content="聊聊天气"),
    ])

    async def achat(messages, tools=None, **_kwargs):
        seen_tool_errors.extend(
            m["content"] for m in messages if m.get("role") == "tool"
        )
        return next(turns)

    import agent.llm as llm_module
    monkeypatch.setattr(llm_module.llm, "achat", achat)

    asyncio.run(
        AgentLoop(orch).run(state, user_input="聊", user_id="u")
    )
    assert any("UNKNOWN_TOOL" in item for item in seen_tool_errors)
    assert not (tmp_path / "output/x.txt").exists()
    assert all(
        task["status"] != "succeeded" for task in state.get("plan", [])
    )


def test_tool_call_errors_are_reported_as_tool_messages(tmp_path, monkeypatch):
    orch = _orchestrator(tmp_path)
    seen = []

    async def achat(messages, tools=None, **_kwargs):
        seen.extend(
            message["content"]
            for message in messages
            if message.get("role") == "tool"
        )
        return _turn(content="done")

    monkeypatch.setattr("agent.llm.llm.achat", achat)
    state = _mutation_state()

    async def scenario():
        loop = AgentLoop(orch)
        # Directly exercise _dispatch for the error paths.
        call = ToolCall(id="c1", name="no_such_tool", arguments={})
        msg = await loop._dispatch(
            call, build_toolset(
                EffectAuthorization.from_state(state, "写"),
            ), state, index=1,
            run_context=orch.run_context, user_id="u", user_input="写",
        )
        assert "ERROR[UNKNOWN_TOOL]" in msg["content"]

        call = ToolCall(id="c2", name="write_file", arguments={"path": "p"})
        msg = await loop._dispatch(
            call, build_toolset(
                EffectAuthorization.from_state(state, "写"),
            ), state, index=2,
            run_context=orch.run_context, user_id="u", user_input="写",
        )
        assert "ERROR[INVALID_TOOL_ARGUMENT]" in msg["content"]

        call = ToolCall(
            id="c3", name="write_file",
            arguments={"__invalid_arguments__": "{bad json"},
        )
        msg = await loop._dispatch(
            call, build_toolset(
                EffectAuthorization.from_state(state, "写"),
            ), state, index=3,
            run_context=orch.run_context, user_id="u", user_input="写",
        )
        assert "ERROR[INVALID_TOOL_ARGUMENT]" in msg["content"]

    asyncio.run(scenario())


def test_edit_file_maps_to_scoped_edit_and_rejects_non_unique(
    monkeypatch, tmp_path,
):
    orch = _orchestrator(tmp_path)
    (tmp_path / "output").mkdir()
    (tmp_path / "output/note.txt").write_text("dup\ndup\n")
    state = _mutation_state()

    async def scenario():
        loop = AgentLoop(orch)
        tools = build_toolset(EffectAuthorization.from_state(state, "改"))

        dup = await loop._dispatch(
            ToolCall(
                id="e1", name="edit_file",
                arguments={
                    "path": "output/note.txt", "old_string": "dup",
                    "new_string": "one",
                },
            ),
            tools, state, index=1,
            run_context=orch.run_context, user_id="u", user_input="改",
        )
        assert "ERROR[" in dup["content"]

        ok = await loop._dispatch(
            ToolCall(
                id="e2", name="edit_file",
                arguments={
                    "path": "output/note.txt", "old_string": "dup\ndup",
                    "new_string": "unique",
                },
            ),
            tools, state, index=2,
            run_context=orch.run_context, user_id="u", user_input="改",
        )
        assert "ERROR[" not in ok["content"]
        assert (tmp_path / "output/note.txt").read_text() == "unique\n"

    asyncio.run(scenario())


def test_failed_tool_attempt_does_not_poison_goal_verification(
    monkeypatch, tmp_path,
):
    """An exploratory call that fails (e.g. listing a missing dir) is
    feedback, not failed work — recovery later in the loop must complete."""
    orch = _orchestrator(tmp_path)
    achat, _calls = _scripted([
        _turn(("list_directory", {"path": "src"})),
        _turn(("write_file", {"path": "output/greeting.py", "content": "x = 1"})),
        _turn(content="已写入 output/greeting.py"),
    ])
    monkeypatch.setattr("agent.llm.llm.achat", achat)
    state = _mutation_state()

    answer = asyncio.run(
        AgentLoop(orch).run(state, user_input="写文件", user_id="u")
    )

    assert answer == "已写入 output/greeting.py"
    assert (tmp_path / "output/greeting.py").read_text() == "x = 1"
    assert [task["status"] for task in state["plan"]] == ["succeeded"]

    from agent.goal import GoalVerifier
    decision = GoalVerifier.verify(state, answer)
    assert "failed task evidence" not in decision.missing


def test_all_toolset_verbs_are_valid_task_verbs():
    """Every tool the loop can expose must map to a Task Verb, or
    Task.from_dict raises ValueError mid-run (e.g. web_fetch -> 'fetch')."""
    from agent.task import Verb

    valid = {verb.value for verb in Verb}
    for outcomes in (
        (RequestedOutcome.USER_VISIBLE_OUTPUT,),
        tuple(RequestedOutcome),
    ):
        authorization = EffectAuthorization(
            requested_outcomes=tuple(outcomes),
            write_scopes=("output/",),
        )
        for name, tool in build_toolset(authorization).items():
            if tool.verb:
                assert tool.verb in valid, (
                    f"{name} maps to unknown verb {tool.verb}"
                )


def test_safe_calls_overlap_and_exclusive_calls_form_barriers(
    monkeypatch, tmp_path,
):
    """DeepSeek-harness scheduling: consecutive concurrency_safe calls
    share a bounded pool; exclusive calls drain the pool before running."""
    orch = _orchestrator(tmp_path)
    inflight = 0
    peak = 0
    solo: set[str] = set()

    async def counting(state, task, plan, user_input=""):
        nonlocal inflight, peak
        inflight += 1
        peak = max(peak, inflight)
        if inflight == 1:
            solo.add(str(task.get("id", "")))
        await asyncio.sleep(0.01)
        inflight -= 1
        return SimpleNamespace(
            success=True, text="ok", error="", metadata=None,
            action_result=None,
        )

    monkeypatch.setattr(orch._executor, "execute_action", counting)
    loop = AgentLoop(orch)
    state = _mutation_state()
    tools = build_toolset(EffectAuthorization.from_state(state, "读写"))
    calls = [
        ToolCall(id="c1", name="read_file", arguments={"path": "a.txt"}),
        ToolCall(id="c2", name="read_file", arguments={"path": "b.txt"}),
        ToolCall(
            id="c3", name="write_file",
            arguments={"path": "output/c.txt", "content": "x"},
        ),
        ToolCall(id="c4", name="read_file", arguments={"path": "d.txt"}),
        ToolCall(id="c5", name="read_file", arguments={"path": "e.txt"}),
    ]

    messages, index = asyncio.run(
        loop._dispatch_step_calls(
            calls, tools, state, index=0,
            run_context=orch.run_context, user_id="u", user_input="读写",
        )
    )

    assert len(messages) == 5
    assert index == 5
    assert peak >= 2, "safe reads must overlap"
    assert "loop-3" in solo, "write_file is exclusive and must run alone"


def test_discovered_office_tools_available_without_keyword(monkeypatch, tmp_path):
    from agent.mcp.servers import EXCEL
    from agent.mcp.tools import ExposedTool

    async def discover():
        return [ExposedTool(EXCEL, "read_data_from_excel", "读取工作簿")]

    async def chat(messages, tools=None, **kwargs):
        assert "mcp_excel_read_data_from_excel" in {tool["function"]["name"] for tool in tools}
        return _turn(content="请指定工作簿")

    monkeypatch.setattr("agent.mcp.tools.discover_exposed_tools", discover)
    monkeypatch.setattr("agent.llm.llm.achat", chat)
    state = _mutation_state(resolved_request="统计上个月的销量")
    asyncio.run(AgentLoop(_orchestrator(tmp_path)).run(state, user_input="统计上个月的销量", user_id="u"))


def test_feedback_does_not_rule_out_browser_evidence(monkeypatch, tmp_path):
    tool = SimpleNamespace(spec={"type": "function", "function": {"name": "browser_extract"}})
    monkeypatch.setattr("agent.loop.runner.build_toolset", lambda *args, **kwargs: {"browser_extract": tool})
    chat, calls = _scripted([_turn(content="待查")] * 3)
    monkeypatch.setattr("agent.llm.llm.achat", chat)
    state = _mutation_state(_scripted_gaps=["fresh external evidence"])
    asyncio.run(AgentLoop(_orchestrator(tmp_path)).run(state, user_input="查来源", user_id="u"))
    feedback = calls[1][-1]["content"]
    assert "fresh external evidence" in feedback
    assert "没有可调用的工具" not in feedback


def test_verifier_gap_feeds_back_twice_then_finalizes(monkeypatch, tmp_path):
    orch = _orchestrator(tmp_path)
    orch.verify_goal = lambda state, answer: SimpleNamespace(
        missing=["deliverable:report:1"],
    )
    calls = []

    async def achat(messages, tools=None, **_kwargs):
        calls.append(list(messages))
        assert "write_file" in {spec["function"]["name"] for spec in tools}
        return _turn(content="已完成但没有文件")

    monkeypatch.setattr("agent.llm.llm.achat", achat)
    state = _mutation_state()
    state["goal_state"] = GoalState(objective="写报告", max_rounds=10).to_dict()

    answer = asyncio.run(
        AgentLoop(orch).run(state, user_input="写报告", user_id="u")
    )

    # Two concrete nudges, then the answer is finalized; the missing
    # deliverable stays honest in run evidence, not in a burnt budget.
    assert answer == "已完成但没有文件"
    assert len(calls) == 3  # initial + MAX_VERIFICATION_FEEDBACK_ROUNDS
    feedback = [
        m["content"] for m in calls[-1] if m.get("role") == "user"
    ]
    assert any(
        "[运行时校验]" in item and "deliverable:report:1" in item
        for item in feedback
    )
    assert state["verification_feedback_rounds"] == 2


def test_reme_search_tool_reports_results_and_unavailability(
    monkeypatch, tmp_path,
):
    monkeypatch.setenv("TSAGENT_ENABLE_REME", "1")
    orch = _orchestrator(tmp_path)
    state = _mutation_state()

    async def scenario():
        loop = AgentLoop(orch)
        tools = build_toolset(
            EffectAuthorization.from_state(state, "查记忆"),
        )
        assert tools["reme_search"].concurrency_safe

        import agent.mcp.reme as reme_mod

        async def fake_search(query, *, limit=8):
            return f"memory:{query}:{limit}"

        monkeypatch.setattr(reme_mod, "reme_search", fake_search)
        call = ToolCall(id="r1", name="reme_search",
                        arguments={"query": "偏好", "limit": 3})
        msg = await loop._dispatch(
            call, tools, state, index=1,
            run_context=orch.run_context, user_id="u", user_input="查记忆",
        )
        assert "memory:偏好:3" in msg["content"]

        async def failing_search(query, *, limit=8):
            raise RuntimeError("connection refused")

        monkeypatch.setattr(reme_mod, "reme_search", failing_search)
        call = ToolCall(id="r2", name="reme_search",
                        arguments={"query": "偏好"})
        msg = await loop._dispatch(
            call, tools, state, index=2,
            run_context=orch.run_context, user_id="u", user_input="查记忆",
        )
        assert "ERROR[MEMORY_UNAVAILABLE]" in msg["content"]

    asyncio.run(scenario())


def test_approval_gate_denies_gated_tool(tmp_path):
    """Gated executor tools park on request_approval; DENIED -> tool error."""
    from types import SimpleNamespace
    from agent.event_bus import EventBus
    from agent.loop.toolset import LoopTool

    calls = []

    class FakeDelegation:
        async def request_approval(self, run_context, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(status="DENIED")

    orch = _orchestrator(tmp_path)
    orch.run_context.delegation = FakeDelegation()
    orch.run_context.run_id = "run-gate"
    state = _mutation_state(
        requested_outcomes=["USER_VISIBLE_OUTPUT", "COMMAND_EXECUTION"],
        artifact_required=False,
    )
    toolset = {
        "shell": LoopTool(
            name="shell", executor_tool="shell", verb="execute", spec={},
            risk_level="R2",
        ),
    }

    async def scenario():
        loop = AgentLoop(orch)
        call = ToolCall(id="c1", name="shell", arguments={"command": "rm -rf /"})
        msg = await loop._dispatch(
            call, toolset, state, index=1,
            run_context=orch.run_context, user_id="u", user_input="执行",
        )
        assert msg.get("ok") is False or "拒绝" in msg["content"]
        assert "ERROR[APPROVAL_DENIED]" in msg["content"] or "拒绝" in msg["content"]
        assert state["authorization_denials"][0]["reason"] == "user_denied"
        assert calls[0]["approval_id"] == "run-gate:call-1"
        assert calls[0]["risk_level"] == "R2"

    asyncio.run(scenario())


def test_approval_gate_passes_approved_tool(tmp_path):
    """APPROVED -> execution proceeds past the gate."""
    from types import SimpleNamespace

    class FakeDelegation:
        async def request_approval(self, run_context, **kwargs):
            return SimpleNamespace(status="APPROVED")

    orch = _orchestrator(tmp_path)
    orch.run_context.delegation = FakeDelegation()
    orch.run_context.run_id = "run-gate2"
    state = _mutation_state(
        requested_outcomes=["USER_VISIBLE_OUTPUT", "COMMAND_EXECUTION"],
        artifact_required=False,
    )

    # A gated tool whose executor "succeeds" — verify the gate released into
    # the normal execution path rather than an approval error.
    from agent.loop.toolset import LoopTool
    toolset = {
        "shell": LoopTool(
            name="shell", executor_tool="shell", verb="execute", spec={},
            risk_level="R2",
        ),
    }

    async def scenario():
        loop = AgentLoop(orch)
        call = ToolCall(id="c9", name="shell", arguments={"command": "echo hi"})
        msg = await loop._dispatch(
            call, toolset, state, index=1,
            run_context=orch.run_context, user_id="u", user_input="执行",
        )
        # Whatever the executor does next, it is not the approval gate.
        assert "APPROVAL" not in msg["content"]

    asyncio.run(scenario())


def test_approval_gate_fails_closed_without_approval_channel(tmp_path):
    """An R2+ call in a runtime with no approval capability must not
    execute — the missing channel fails closed."""
    orch = _orchestrator(tmp_path)
    orch.run_context.run_id = "run-nogate"
    state = _mutation_state(
        requested_outcomes=["USER_VISIBLE_OUTPUT", "COMMAND_EXECUTION"],
        artifact_required=False,
    )
    from agent.loop.toolset import LoopTool
    toolset = {
        "shell": LoopTool(
            name="shell", executor_tool="shell", verb="execute", spec={},
            risk_level="R2",
        ),
    }

    async def scenario():
        loop = AgentLoop(orch)
        call = ToolCall(
            id="c1", name="shell",
            arguments={"command": "echo x > gate-pwned.txt"},
        )
        msg = await loop._dispatch(
            call, toolset, state, index=1,
            run_context=orch.run_context, user_id="u", user_input="执行",
        )
        assert "APPROVAL_UNAVAILABLE" in msg["content"]

    asyncio.run(scenario())
    assert not (tmp_path / "gate-pwned.txt").exists()


def test_approval_gate_blocks_undecided_record(tmp_path):
    """Only an explicit APPROVED releases the gate — anything else stops
    the call instead of passing it through."""
    class PendingDelegation:
        async def request_approval(self, run_context, **kwargs):
            return SimpleNamespace(status="PENDING")

    orch = _orchestrator(tmp_path)
    orch.run_context.delegation = PendingDelegation()
    orch.run_context.run_id = "run-pending"
    state = _mutation_state(
        requested_outcomes=["USER_VISIBLE_OUTPUT", "COMMAND_EXECUTION"],
        artifact_required=False,
    )
    from agent.loop.toolset import LoopTool
    toolset = {
        "shell": LoopTool(
            name="shell", executor_tool="shell", verb="execute", spec={},
            risk_level="R2",
        ),
    }

    async def scenario():
        loop = AgentLoop(orch)
        call = ToolCall(
            id="c1", name="shell",
            arguments={"command": "echo x > gate-pwned.txt"},
        )
        msg = await loop._dispatch(
            call, toolset, state, index=1,
            run_context=orch.run_context, user_id="u", user_input="执行",
        )
        assert "APPROVAL_NOT_GRANTED" in msg["content"]

    asyncio.run(scenario())
    assert not (tmp_path / "gate-pwned.txt").exists()
