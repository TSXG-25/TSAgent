"""H4b EffectAuthorization: intent-declared outcomes and write scopes."""

from agent.cognition.effect_authorization import EffectAuthorization
from agent.cognition.execution_need import RequestedOutcome


def _state(**values):
    base = dict(
        original_request="",
        resolved_request="",
        requested_outcomes=(),
        artifact_required=False,
        intent_write_targets=(),
        goal_state={},
    )
    base.update(values)
    return base


def test_analysis_request_does_not_authorize_source_mutation() -> None:
    authorization = EffectAuthorization.from_state(
        _state(requested_outcomes=["FILE_READ"]), "分析 agent/runtime.py"
    )

    assert authorization.allows_file_mutation is False
    assert authorization.validate_task({
        "verb": "write", "target": "agent/runtime.py", "target_type": "file",
    }) is not None


def test_explicit_output_target_is_authorized() -> None:
    authorization = EffectAuthorization.from_state(
        _state(
            requested_outcomes=["FILE_READ", "FILE_MUTATION"],
            intent_write_targets=["output/agent_roles_summary.md"],
        ),
        "分析两个文件并写总结到 output/agent_roles_summary.md",
    )

    assert authorization.allows_file_mutation is True
    assert authorization.allows_path("output/agent_roles_summary.md") is True
    assert authorization.allows_path("input/a.py") is False


def test_explicit_execution_requires_an_execution_plan() -> None:
    authorization = EffectAuthorization.from_state(
        _state(requested_outcomes=["COMMAND_EXECUTION"]),
        "执行 date 命令，原样贴输出",
    )
    llm_only_plan = type("Plan", (), {"executor": "llm", "steps": []})()

    assert authorization.validate_plan(llm_only_plan) is not None


def test_execution_plan_with_command_step_is_allowed() -> None:
    authorization = EffectAuthorization.from_state(
        _state(requested_outcomes=["COMMAND_EXECUTION"]),
        "执行 date 命令，原样贴输出",
    )
    step = type("Step", (), {"tool": "shell"})()
    tool_plan = type("Plan", (), {"executor": "tool", "steps": [step]})()

    assert authorization.validate_plan(tool_plan) is None


def test_file_mutation_implied_command_execution_is_permissive() -> None:
    authorization = EffectAuthorization.from_state(
        _state(requested_outcomes=["FILE_READ", "FILE_MUTATION"]),
        "写一个冒泡排序",
    )

    # Granted at the tool surface but never declared — validate_plan must
    # not demand a shell step the user never asked for.
    assert authorization.command_execution_allowed is True
    assert authorization.requires_execution is True
    assert RequestedOutcome.COMMAND_EXECUTION not in authorization.requested_outcomes
    assert authorization.validate_tool_action("shell", {}) is None


def test_prohibited_execution_overrides_the_file_mutation_grant() -> None:
    authorization = EffectAuthorization.from_state(
        _state(
            requested_outcomes=["FILE_MUTATION"],
            goal_state={"prohibited_effects": ["COMMAND_EXECUTION"]},
        ),
        "写一个冒泡排序",
    )

    assert authorization.command_execution_allowed is False
    assert authorization.validate_tool_action("shell", {}) is not None


def test_remote_interaction_requires_a_browser_plan_step() -> None:
    """Declared REMOTE_INTERACTION must be backed by a real browser step —
    a chat-only or file-only plan is an honest EXECUTION_REQUIRED miss."""
    authorization = EffectAuthorization.from_state(
        _state(requested_outcomes=["REMOTE_INTERACTION"]),
        "点击页面上的按钮",
    )
    click_step = type("Step", (), {"tool": "browser.click"})()
    write_step = type("Step", (), {"tool": "filesystem.write"})()

    assert authorization.validate_plan_set([
        type("Plan", (), {"executor": "tool", "steps": [click_step]})(),
    ]) is None
    assert authorization.validate_plan_set([
        type("Plan", (), {"executor": "tool", "steps": [write_step]})(),
    ]) is not None
    assert authorization.validate_plan_set([
        type("Plan", (), {"executor": "llm", "steps": []})(),
    ]) is not None
