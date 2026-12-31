"""Stage 2 · Batch 3 tests covering F1-F6 and G3-G5 with real Git worktrees and SQLite restart."""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import pytest

from agent.project_decision import (
    Finding,
    decide_verification_followup,
    triage_review_findings,
)
from agent.service import codex_work_item as cwi
from agent.service.contracts import (
    AdoptWorkItemVersionRequest,
    ContinueWorkItemRequest,
    ConfirmWorkItemRequest,
    EventStreamRequest,
    ReviewWorkItemResultRequest,
    StartWorkItemRequest,
    UpsertWorkspaceRequest,
    WorkItemLookupRequest,
)
from agent.service.errors import AgentServiceError
from tests.test_ha_r1_harness import service_at

pytestmark = pytest.mark.usefixtures("codex_quota")


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@local", *args],
        cwd=repo,
    ).decode().strip()


def _init_repo(repo: Path, *, initial_content: str = "VERSION = 1\n") -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    (repo / "app.py").write_text(initial_content, encoding="utf-8")
    (repo / "test_app.py").write_text(
        "import app\nassert getattr(app, 'OK', False) is True, 'expected OK=True'\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")
    return _git(repo, "rev-parse", "HEAD")


def test_f1_developer_claims_success_but_clean_recheck_fails(tmp_path: Path, monkeypatch):
    """F1: Independent check in a separate clean worktree overrides developer self-reported success."""
    repo = tmp_path / "f1-repo"
    _init_repo(repo)
    check_cmd = f"{sys.executable} test_app.py"

    async def lying_codex(view, cancellation, attempt, root: Path, scratch: Path, progress: dict, await_interaction) -> str:
        # Modifies file so a candidate commit exists, claims 100% success, yet OK is still False
        (root / "app.py").write_text("VERSION = 2\nOK = False\n", encoding="utf-8")
        return "全部功能已实现且测试全部通过！"

    monkeypatch.setattr(cwi, "_codex", lying_codex)

    async def scenario():
        service, store = service_at(tmp_path / "svc")
        try:
            item = store.create_work_item("t", "u", "f1", "实现 OK 开关")
            await service.upsert_workspace(UpsertWorkspaceRequest(
                tenant_id="t", user_id="u", session_id=item.session_id, request_id="ws-f1",
                workspace_id="ws-f1", display_name="F1", path=str(repo),
            ))
            await service.confirm_work_item(ConfirmWorkItemRequest(
                "t", "u", "cf-f1", item.task_id, "ws-f1",
                goal="使 test_app.py 通过", allowed_paths=("app.py",), verification_command=check_cmd,
            ))
            handle = await service.start_work_item(StartWorkItemRequest(
                "t", "u", "st-f1", item.task_id, "codex",
            ))
            async for _ in service.stream_events(EventStreamRequest(
                tenant_id="t", user_id="u", session_id=item.session_id, run_id=handle.run_id, request_id="ev-f1",
            )):
                pass
            snap = store.read_run_snapshot("t", handle.run_id, session_id=item.session_id)
            assert snap.head.run_status == "FAILED_TERMINAL"
            detail = await service.get_work_item(WorkItemLookupRequest("t", "u", "lk-f1", item.task_id))
            assert len(detail.verifications) == 1 and detail.verifications[0].exit_code != 0
            # Failed candidate cannot be adopted
            with pytest.raises(AgentServiceError):
                await service.adopt_work_item_version(AdoptWorkItemVersionRequest(
                    "t", "u", "ad-f1", item.task_id, handle.run_id,
                ))
        finally:
            await service.close()

    asyncio.run(scenario())


def test_f2_f3_f4_f6_missing_check_recheck_only_scoped_rework_and_cap():
    """F2/F3/F4/F6: Distinguish missing log vs real defect, prevent stale stamps, cap rework loops."""
    # F4 + F2: Old commit v1 passed, new commit v2 has NO receipt -> recheck_only (old pass NEVER stamps v2!)
    f_missing = decide_verification_followup(
        task_id="task-1",
        latest_run_id="run-v2",
        latest_candidate_commit="commit-v2",
        verification_command="pytest -q",
        expected_outcome="勾选护照后重启仍在",
        receipts_by_commit={"commit-v1": {"run_id": "run-v1", "exit_code": 0, "command": "pytest -q"}},
        rework_attempts_used=0,
        max_rework_attempts=1,
        last_usable_run_id="run-v1",
        last_usable_commit="commit-v1",
    )
    assert f_missing.action == "recheck_only" and f_missing.verify_only_run_id == "run-v2"

    # F3: Verified failure on v2 within rework cap -> scoped ReworkTicket preserving passed items
    f_rework = decide_verification_followup(
        task_id="task-1",
        latest_run_id="run-v2",
        latest_candidate_commit="commit-v2",
        verification_command="pytest -q",
        expected_outcome="勾选护照后重启仍在",
        receipts_by_commit={
            "commit-v1": {"run_id": "run-v1", "exit_code": 0, "command": "pytest -q"},
            "commit-v2": {"run_id": "run-v2", "exit_code": 1, "command": "pytest -q", "output": "AssertionError: unchecked"},
        },
        rework_attempts_used=0,
        max_rework_attempts=1,
        preserve_passed_criteria=["添加新条目正常"],
        last_usable_run_id="run-v1",
        last_usable_commit="commit-v1",
    )
    assert f_rework.action == "rework" and f_rework.rework_ticket is not None
    rendered = f_rework.rework_ticket.render_feedback()
    assert "commit-v2" in rendered and "AssertionError: unchecked" in rendered and "添加新条目正常" in rendered

    # F6: Second failure after rework cap (1/1) -> stop_limit_reached returning last usable version
    f_stop = decide_verification_followup(
        task_id="task-1",
        latest_run_id="run-v3",
        latest_candidate_commit="commit-v3",
        verification_command="pytest -q",
        expected_outcome="勾选护照后重启仍在",
        receipts_by_commit={
            "commit-v1": {"run_id": "run-v1", "exit_code": 0, "command": "pytest -q"},
            "commit-v3": {"run_id": "run-v3", "exit_code": 1, "command": "pytest -q", "output": "still failing"},
        },
        rework_attempts_used=1,
        max_rework_attempts=1,
        last_usable_run_id="run-v1",
        last_usable_commit="commit-v1",
    )
    assert f_stop.action == "stop_limit_reached"
    assert f_stop.last_usable_commit == "commit-v1" and f_stop.last_usable_run_id == "run-v1"

    # F4 pass: Once v3 actually passes with its own receipt -> deliver
    f_ok = decide_verification_followup(
        task_id="task-1",
        latest_run_id="run-v3",
        latest_candidate_commit="commit-v3",
        verification_command="pytest -q",
        expected_outcome="勾选护照后重启仍在",
        receipts_by_commit={"commit-v3": {"run_id": "run-v3", "exit_code": 0, "command": "pytest -q"}},
    )
    assert f_ok.action == "deliver" and f_ok.last_usable_commit == "commit-v3"


def test_f5_ten_advisory_suggestions_do_not_block_delivery():
    """F5: Non-requirement polish suggestions go to advisory_backlog and never block delivery."""
    criteria = {"persist": "勾选后重开不丢失"}
    ten_color_notes = [
        Finding(detail=f"配色建议 {i}：按钮可以更亮一点", criterion="", risk="none", evidence="E1")
        for i in range(1, 11)
    ]
    triage_ok = triage_review_findings(ten_color_notes, criteria)
    assert triage_ok.blocks_delivery is False
    assert len(triage_ok.blocking) == 0 and len(triage_ok.advisory_backlog) == 10

    # Adding one finding tied to a confirmed criterion blocks delivery
    mixed = ten_color_notes + [
        Finding(detail="重启后护照勾选丢失", criterion="persist", risk="none", evidence="E2"),
    ]
    triage_block = triage_review_findings(mixed, criteria)
    assert triage_block.blocks_delivery is True
    assert len(triage_block.blocking) == 1 and len(triage_block.advisory_backlog) == 10


def test_g3_g4_g5_review_without_adopt_restart_continuity_and_scoped_followup(tmp_path: Path, monkeypatch):
    """G3 + G4 + G5:
    - G3: Marking v3 reviewed clears pending alert while keeping v2 adopted.
    - G4: Adopt v2, v3 fails, restart service, v4 base_commit strictly equals v2's candidate_commit.
    - G5: One-sentence continue on project A modifies only project A from v2 and leaves project B untouched.
    """
    repo_a = tmp_path / "proj-a"
    repo_b = tmp_path / "proj-b"
    base_a = _init_repo(repo_a)
    base_b = _init_repo(repo_b)
    check_cmd = f"{sys.executable} test_app.py"
    svc_dir = tmp_path / "svc"

    seen_attempts: list[dict] = []
    call_no = {"n": 0}

    async def scripted_codex(view, cancellation, attempt, root: Path, scratch: Path, progress: dict, await_interaction) -> str:
        call_no["n"] += 1
        seen_attempts.append({"n": call_no["n"], "task_id": attempt.task_id, "base_commit": attempt.base_commit, "goal": attempt.goal, "feedback": attempt.feedback})
        if call_no["n"] == 1:
            # v2 (passes and gets adopted)
            (root / "app.py").write_text("VERSION = 2\nOK = True\nBTN_SIZE = 14\n", encoding="utf-8")
            return "v2 完成"
        if call_no["n"] == 2:
            # v3 (fails!)
            (root / "app.py").write_text("VERSION = 3\nOK = False\n", encoding="utf-8")
            return "v3 改坏了"
        # v4 (G5 follow-up on v2)
        assert "BTN_SIZE = 14" in (root / "app.py").read_text(encoding="utf-8")
        (root / "app.py").write_text("VERSION = 4\nOK = True\nBTN_SIZE = 18\n", encoding="utf-8")
        return "按要求把按钮加大到 18"

    monkeypatch.setattr(cwi, "_codex", scripted_codex)

    async def phase1():
        service, store = service_at(svc_dir)
        try:
            item_a = store.create_work_item("t", "u", "proj-a", "项目 A 按钮优化")
            item_b = store.create_work_item("t", "u", "proj-b", "项目 B 独立清单")
            await service.upsert_workspace(UpsertWorkspaceRequest(
                tenant_id="t", user_id="u", session_id=item_a.session_id, request_id="ws-a",
                workspace_id="ws-a", display_name="Proj A", path=str(repo_a),
            ))
            await service.upsert_workspace(UpsertWorkspaceRequest(
                tenant_id="t", user_id="u", session_id=item_b.session_id, request_id="ws-b",
                workspace_id="ws-b", display_name="Proj B", path=str(repo_b),
            ))
            await service.confirm_work_item(ConfirmWorkItemRequest(
                "t", "u", "cf-a", item_a.task_id, "ws-a",
                goal="项目 A 基础版", allowed_paths=("app.py",), verification_command=check_cmd,
            ))
            await service.confirm_work_item(ConfirmWorkItemRequest(
                "t", "u", "cf-b", item_b.task_id, "ws-b",
                goal="项目 B 基础版", allowed_paths=("app.py",), verification_command=check_cmd,
            ))

            # Run v2 on A -> passes -> adopt v2
            h2 = await service.start_work_item(StartWorkItemRequest("t", "u", "run-v2", item_a.task_id, "codex"))
            async for _ in service.stream_events(EventStreamRequest(
                tenant_id="t", user_id="u", session_id=item_a.session_id, run_id=h2.run_id, request_id="ev-2",
            )):
                pass
            await service.adopt_work_item_version(AdoptWorkItemVersionRequest("t", "u", "ad-v2", item_a.task_id, h2.run_id))
            detail_after_v2 = await service.get_work_item(WorkItemLookupRequest("t", "u", "lk-2", item_a.task_id))
            v2_commit = detail_after_v2.verifications[0].candidate_commit

            # Run v3 on A -> fails! Mark v3 "reviewed" (G3) without adopting
            h3 = await service.start_work_item(StartWorkItemRequest("t", "u", "run-v3", item_a.task_id, "codex"))
            async for _ in service.stream_events(EventStreamRequest(
                tenant_id="t", user_id="u", session_id=item_a.session_id, run_id=h3.run_id, request_id="ev-3",
            )):
                pass
            after_review = await service.review_work_item_result(ReviewWorkItemResultRequest(
                "t", "u", "rev-v3", item_a.task_id, h3.run_id,
            ))
            # G3: adopted version is STILL v2!
            assert after_review.adopted_verification_run_id == h2.run_id
            return item_a.task_id, item_a.session_id, item_b.task_id, v2_commit
        finally:
            await service.close()

    task_a, sess_a, task_b, v2_commit = asyncio.run(phase1())

    # Phase 2: Fresh AgentService after restart! Run G5 one-sentence continue on project A
    async def phase2():
        service, store = service_at(svc_dir)
        try:
            h4 = await service.continue_work_item_instruction(
                ContinueWorkItemRequest("t", "u", "g5-v4", task_a, "把按钮再大一点"),
            )
            async for _ in service.stream_events(EventStreamRequest(
                tenant_id="t", user_id="u", session_id=sess_a, run_id=h4.run_id, request_id="ev-4",
            )):
                pass
            detail_a = await service.get_work_item(WorkItemLookupRequest("t", "u", "lk-a4", task_a))
            detail_b = await service.get_work_item(WorkItemLookupRequest("t", "u", "lk-b4", task_b))
            v4_receipt = next(v for v in detail_a.verifications if v.run_id == h4.run_id)
            # G4: After restart, v4 started strictly from v2's adopted commit (NOT failed v3!)
            assert v4_receipt.base_commit == v2_commit and v4_receipt.exit_code == 0
            # G5: Only project A received the instruction; project B stayed 100% untouched!
            assert "把按钮再大一点" in seen_attempts[-1]["feedback"]
            assert seen_attempts[-1]["task_id"] == task_a
            assert detail_b.runs == () and detail_b.item.goal == "项目 B 基础版"
            assert _git(repo_b, "rev-parse", "HEAD") == base_b
            assert _git(repo_a, "rev-parse", "HEAD") == v4_receipt.candidate_commit  # auto-applied passing v4 to A
        finally:
            await service.close()

    asyncio.run(phase2())


@pytest.mark.parametrize("managed", [False, True])
def test_continue_incrementally_without_adoption(tmp_path, monkeypatch, managed):
    repo = tmp_path / "repo"
    baseline = _init_repo(repo)
    seen = []

    async def develop(view, cancellation, attempt, root, scratch, progress, await_interaction):
        file = root / "app.py"
        seen.append((attempt, file.read_text()))
        file.write_text(file.read_text() + f"OK = {managed or len(seen) > 1}\n# round {len(seen)}\n")
        return "修改完成"

    monkeypatch.setattr(cwi, "_codex", develop)
    async def no_planner(*args, **kwargs):
        pytest.fail("unexpected replanning")
    monkeypatch.setattr("agent.project_planning.decide_assignment", no_planner)

    async def scenario():
        service, store = service_at(tmp_path / "svc")
        try:
            item = store.create_work_item("t", "u", "new", "改进项目")
            await service.upsert_workspace(UpsertWorkspaceRequest(
                tenant_id="t", user_id="u", session_id=item.session_id, request_id="ws",
                workspace_id="repo", display_name="Repo", path=str(repo),
            ))
            await service.confirm_work_item(ConfirmWorkItemRequest(
                "t", "u", "scope", item.task_id, "repo", goal="完善功能", allowed_paths=("app.py",),
                verification_command=f"{sys.executable} test_app.py", aelia_managed=managed,
            ))
            commits = []
            for i in range(3):
                req = ContinueWorkItemRequest("t", "u", f"continue-{i}", item.task_id, f"执行第 {i} 次修改")
                handle = await service.continue_work_item_instruction(req)
                with pytest.raises(AgentServiceError, match="请先暂停"):
                    await service.continue_work_item_instruction(ContinueWorkItemRequest("t", "u", "busy", item.task_id, "并行"))
                async for _ in service.stream_events(EventStreamRequest(
                    tenant_id="t", user_id="u", session_id=item.session_id, run_id=handle.run_id, request_id=f"events-{i}",
                )):
                    pass
                assert (await service.continue_work_item_instruction(req)).run_id == handle.run_id
                receipt = store.get_work_item_verification("t", item.task_id, handle.run_id)
                attempt, before = seen[i]
                assert bool(attempt.managed_user) == managed
                if i:
                    assert f"# round {i}" in before
                if i == 1 and not managed:
                    assert attempt.source_commit == commits[0] and receipt.base_commit == baseline
                else:
                    assert receipt.base_commit == (commits[-1] if commits else baseline)
                assert (receipt.exit_code == 0) == (managed or i > 0)
                commits.append(receipt.candidate_commit)
            current = store.get_work_item("t", "u", item.task_id)
            assert current.working_commit == "" and current.adopted_verification_run_id == handle.run_id
            assert _git(repo, "rev-parse", "HEAD") == commits[-1]
        finally:
            await service.close()
    asyncio.run(scenario())
