"""Stage 2 · Batch 2 tests covering E1, E2, E3, E4, E5, H2, H8 with real Git worktrees."""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import pytest

from agent.service import codex_work_item as cwi
from agent.service.codex_work_item import verify_baseline_check
from agent.service.codex_quota import (
    CodexQuotaSnapshot,
    CodexQuotaWindow,
    check_codex_quota_gate,
    load_codex_quota_snapshot,
)
from agent.service.contracts import (
    ConfirmWorkItemRequest,
    EventStreamRequest,
    StartWorkItemRequest,
    UpsertWorkspaceRequest,
    WorkItemLookupRequest,
)
from agent.service.errors import AgentServiceError, ServiceErrorCode
from tests.test_ha_r1_harness import service_at

pytestmark = pytest.mark.usefixtures("codex_quota")


def _git(repo: Path, *args: str) -> str:
    out = subprocess.check_output(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@local", *args],
        cwd=repo,
    )
    return out.decode().strip()


def _init_checklist_repo(repo: Path) -> str:
    """Create a real Git repo with a buggy travel checklist (forgets checked state on reopen)."""
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    (repo / "checklist.py").write_text(
        """import json, sys
from pathlib import Path

DB = Path("items.json")

def load():
    return json.loads(DB.read_text()) if DB.exists() else {}

def save(data):
    DB.write_text(json.dumps(data, ensure_ascii=False))

def main(argv):
    cmd = argv[1]
    data = load()
    if cmd == "add":
        data[argv[2]] = False
        save(data)
    elif cmd == "check":
        # BUG: forgets to call save(data) so checked state disappears on reopen!
        data[argv[2]] = True
    elif cmd == "status":
        print("checked" if data.get(argv[2]) else "unchecked")

if __name__ == "__main__":
    main(sys.argv)
""",
        encoding="utf-8",
    )
    (repo / "auth.py").write_text("USER = 'owner'\n", encoding="utf-8")
    (repo / "test_checklist.py").write_text(
        """import subprocess, sys, tempfile
from pathlib import Path

with tempfile.TemporaryDirectory() as td:
    script = str(Path("checklist.py").resolve())
    subprocess.run([sys.executable, script, "add", "护照"], cwd=td, check=True)
    subprocess.run([sys.executable, script, "check", "护照"], cwd=td, check=True)
    out = subprocess.check_output([sys.executable, script, "status", "护照"], cwd=td).decode().strip()
    assert out == "checked", f"expected checked after reopen, got {out!r}"
print("CHECKLIST_OK")
""",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "Initial buggy checklist")
    return _git(repo, "rev-parse", "HEAD")


FIXED_CHECKLIST = """import json, sys
from pathlib import Path

DB = Path("items.json")

def load():
    return json.loads(DB.read_text()) if DB.exists() else {}

def save(data):
    DB.write_text(json.dumps(data, ensure_ascii=False))

def main(argv):
    cmd = argv[1]
    data = load()
    if cmd == "add":
        data[argv[2]] = False
        save(data)
    elif cmd == "check":
        data[argv[2]] = True
        save(data)
    elif cmd == "status":
        print("checked" if data.get(argv[2]) else "unchecked")

if __name__ == "__main__":
    main(sys.argv)
"""


def test_e1_e2_e3_baseline_fails_then_isolated_worktree_fixes_same_check(tmp_path: Path, monkeypatch):
    """E1 + E2 + E3: The original stays untouched until the verified candidate is applied."""
    repo = tmp_path / "travel-repo"
    base_commit = _init_checklist_repo(repo)
    orig_content = (repo / "checklist.py").read_text(encoding="utf-8")
    check_cmd = f"{sys.executable} test_checklist.py"

    # E2: Pre-dispatch baseline check reproduces the failure using the exact same command
    baseline = asyncio.run(verify_baseline_check(repo, base_commit, check_cmd))
    assert baseline.reproduced_failure is True and baseline.exit_code != 0
    assert baseline.command == check_cmd

    async def fake_codex(view, cancellation, attempt, root: Path, scratch: Path, progress: dict, await_interaction) -> str:
        # E3: Verify edits happen inside detached worktree, NOT the original repo
        assert root.resolve() != repo.resolve()
        (root / "checklist.py").write_text(FIXED_CHECKLIST, encoding="utf-8")
        return "已修复 checklist.py 勾选后未保存的问题。"

    monkeypatch.setattr(cwi, "_codex", fake_codex)
    apply = cwi.apply_candidate

    async def check_before_apply(root, commit):
        assert _git(repo, "rev-parse", "HEAD") == base_commit
        assert (repo / "checklist.py").read_text(encoding="utf-8") == orig_content
        assert _git(repo, "status", "--porcelain") == ""
        await apply(root, commit)

    monkeypatch.setattr(cwi, "apply_candidate", check_before_apply)

    async def scenario():
        service, store = service_at(tmp_path / "svc")
        try:
            item = store.create_work_item("t", "u", "trip-1", "做个旅行清单，勾选护照重启后还在")
            await service.upsert_workspace(UpsertWorkspaceRequest(
                tenant_id="t", user_id="u", session_id=item.session_id, request_id="ws-1",
                workspace_id="ws-trip", display_name="Travel Checklist", path=str(repo),
            ))
            await service.confirm_work_item(ConfirmWorkItemRequest(
                "t", "u", "cf-1", item.task_id, "ws-trip",
                goal="修复旅行清单勾选保存", allowed_paths=("checklist.py",),
                verification_command=check_cmd,
            ))
            handle = await service.start_work_item(StartWorkItemRequest(
                "t", "u", "st-1", item.task_id, "codex",
            ))
            async for _ in service.stream_events(EventStreamRequest(
                tenant_id="t", user_id="u", session_id=item.session_id, run_id=handle.run_id, request_id="ev-1",
            )):
                pass
            snap = store.read_run_snapshot("t", handle.run_id, session_id=item.session_id)
            assert snap.head.run_status == "COMPLETED"
            detail = await service.get_work_item(WorkItemLookupRequest("t", "u", "lk-1", item.task_id))
            assert len(detail.verifications) == 1
            receipt = detail.verifications[0]
            assert receipt.exit_code == 0 and receipt.command == baseline.command
            assert _git(repo, "rev-parse", "HEAD") == receipt.candidate_commit
            assert (repo / "checklist.py").read_text(encoding="utf-8") == FIXED_CHECKLIST
            assert _git(repo, "status", "--porcelain") == ""
        finally:
            await service.close()

    asyncio.run(scenario())


def test_e4_highlights_verification_file_edits_and_lists_change_entries(tmp_path: Path, monkeypatch):
    """E4: Change evidence lists every changed file's purpose/impact and highlights test/verification edits."""
    repo = tmp_path / "e4-repo"
    _init_checklist_repo(repo)
    check_cmd = f"{sys.executable} test_checklist.py"

    async def fake_codex(view, cancellation, attempt, root: Path, scratch: Path, progress: dict, await_interaction) -> str:
        (root / "checklist.py").write_text(FIXED_CHECKLIST, encoding="utf-8")
        (root / "test_checklist.py").write_text(
            (root / "test_checklist.py").read_text(encoding="utf-8") + "\n# extra check\n",
            encoding="utf-8",
        )
        return "更新了清单和检查脚本。"

    monkeypatch.setattr(cwi, "_codex", fake_codex)

    async def scenario():
        service, store = service_at(tmp_path / "svc")
        try:
            item = store.create_work_item("t", "u", "e4-1", "改清单并加测试")
            await service.upsert_workspace(UpsertWorkspaceRequest(
                tenant_id="t", user_id="u", session_id=item.session_id, request_id="ws-e4",
                workspace_id="ws-e4", display_name="E4", path=str(repo),
            ))
            await service.confirm_work_item(ConfirmWorkItemRequest(
                "t", "u", "cf-e4", item.task_id, "ws-e4",
                goal="修复保存", allowed_paths=("checklist.py", "test_checklist.py"),
                verification_command=check_cmd,
            ))
            handle = await service.start_work_item(StartWorkItemRequest(
                "t", "u", "st-e4", item.task_id, "codex",
            ))
            async for _ in service.stream_events(EventStreamRequest(
                tenant_id="t", user_id="u", session_id=item.session_id, run_id=handle.run_id, request_id="ev-e4",
            )):
                pass
            snap = store.read_run_snapshot("t", handle.run_id, session_id=item.session_id)
            assert snap.head.run_status == "COMPLETED"
            assert "涉及 1 个测试或验收相关文件" in snap.output.text
            payload = json.loads(snap.terminal_event.payload_json)
            changes = payload["continuation"]["workspace_changes"]
            assert changes["verification_highlighted"] is True
            by_path = {e["path"]: e for e in changes["file_entries"]}
            assert by_path["test_checklist.py"]["affects_verification"] is True
            assert by_path["checklist.py"]["affects_verification"] is False
        finally:
            await service.close()

    asyncio.run(scenario())


def test_e5_out_of_scope_edit_rejected_and_names_file(tmp_path: Path, monkeypatch):
    """E5: Out-of-scope edits fail with WORK_ITEM_SCOPE_VIOLATION naming the file and cannot be adopted."""
    repo = tmp_path / "e5-repo"
    _init_checklist_repo(repo)
    check_cmd = f"{sys.executable} test_checklist.py"

    async def rogue_codex(view, cancellation, attempt, root: Path, scratch: Path, progress: dict, await_interaction) -> str:
        (root / "checklist.py").write_text(FIXED_CHECKLIST, encoding="utf-8")
        (root / "auth.py").write_text("USER = 'hacked'\n", encoding="utf-8")
        return "顺便改了 auth.py"

    monkeypatch.setattr(cwi, "_codex", rogue_codex)

    async def scenario():
        service, store = service_at(tmp_path / "svc")
        try:
            item = store.create_work_item("t", "u", "e5-1", "只改清单不碰账号")
            await service.upsert_workspace(UpsertWorkspaceRequest(
                tenant_id="t", user_id="u", session_id=item.session_id, request_id="ws-e5",
                workspace_id="ws-e5", display_name="E5", path=str(repo),
            ))
            await service.confirm_work_item(ConfirmWorkItemRequest(
                "t", "u", "cf-e5", item.task_id, "ws-e5",
                goal="只改 checklist.py", allowed_paths=("checklist.py",),
                verification_command=check_cmd,
            ))
            handle = await service.start_work_item(StartWorkItemRequest(
                "t", "u", "st-e5", item.task_id, "codex",
            ))
            async for _ in service.stream_events(EventStreamRequest(
                tenant_id="t", user_id="u", session_id=item.session_id, run_id=handle.run_id, request_id="ev-e5",
            )):
                pass
            snap = store.read_run_snapshot("t", handle.run_id, session_id=item.session_id)
            assert snap.head.run_status == "FAILED_TERMINAL"
            payload = json.loads(snap.terminal_event.payload_json)
            assert payload["failure_code"] == "WORK_ITEM_SCOPE_VIOLATION"
            assert "auth.py" in payload["failure_detail"]
            detail = await service.get_work_item(WorkItemLookupRequest("t", "u", "lk-e5", item.task_id))
            assert not detail.verifications  # cannot be adopted
        finally:
            await service.close()

    asyncio.run(scenario())


def test_h2_codex_quota_gate_checks_windows_inflight_and_unreadable(tmp_path: Path, monkeypatch):
    """H2: Missing/unreadable or insufficient Codex quota blocks dispatch with sampling timestamp."""
    snap_ok = CodexQuotaSnapshot(
        sampled_at="2026-12-24T01:00:00Z",
        windows=(CodexQuotaWindow("5h", 72.0), CodexQuotaWindow("7d", 68.0)),
    )
    assert check_codex_quota_gate(snap_ok, inflight_runs=1, min_remaining_pct=50.0).allowed is True

    snap_low = CodexQuotaSnapshot(
        sampled_at="2026-12-24T01:05:00Z",
        windows=(CodexQuotaWindow("5h", 52.0), CodexQuotaWindow("7d", 80.0)),
    )
    blocked = check_codex_quota_gate(snap_low, inflight_runs=1, min_remaining_pct=50.0, per_inflight_pct=5.0)
    assert blocked.allowed is False
    assert "2026-12-24T01:05:00Z" in blocked.reason

    unreadable = check_codex_quota_gate(None, read_error="file missing")
    assert unreadable.allowed is False and "采样时间" in unreadable.reason

    # Service-level H2 gate blocks start_work_item before touching Codex
    repo = tmp_path / "h2-repo"
    _init_checklist_repo(repo)
    quota_file = tmp_path / "codex-quota.json"
    quota_file.write_text(json.dumps({
        "sampled_at": "2026-12-24T01:10:00Z",
        "windows": [{"name": "5h", "remaining_pct": 35.0}, {"name": "7d", "remaining_pct": 60.0}],
    }), encoding="utf-8")
    assert load_codex_quota_snapshot(quota_file).sampled_at == "2026-12-24T01:10:00Z"
    monkeypatch.setenv("TSAGENT_CODEX_QUOTA_FILE", str(quota_file))

    async def scenario():
        service, store = service_at(tmp_path / "svc")
        try:
            item = store.create_work_item("t", "u", "h2-1", "额度门禁测试")
            await service.upsert_workspace(UpsertWorkspaceRequest(
                tenant_id="t", user_id="u", session_id=item.session_id, request_id="ws-h2",
                workspace_id="ws-h2", display_name="H2", path=str(repo),
            ))
            await service.confirm_work_item(ConfirmWorkItemRequest(
                "t", "u", "cf-h2", item.task_id, "ws-h2",
                goal="修复保存", allowed_paths=("checklist.py",),
                verification_command=f"{sys.executable} test_checklist.py",
            ))
            with pytest.raises(AgentServiceError) as exc_info:
                await service.start_work_item(StartWorkItemRequest(
                    "t", "u", "st-h2", item.task_id, "codex",
                ))
            assert exc_info.value.code is ServiceErrorCode.PROVIDER_UNAVAILABLE
            assert "2026-12-24T01:10:00Z" in exc_info.value.message
        finally:
            await service.close()

    asyncio.run(scenario())


def test_h8_stop_work_item_preserves_outputs_and_blocks_late_auto_followup(tmp_path: Path, monkeypatch):
    """H8: Stopping a work item preserves prior receipts and blocks late auto-followups from launching."""
    repo = tmp_path / "h8-repo"
    _init_checklist_repo(repo)
    check_cmd = f"{sys.executable} test_checklist.py"

    async def fake_codex(view, cancellation, attempt, root: Path, scratch: Path, progress: dict, await_interaction) -> str:
        (root / "checklist.py").write_text(FIXED_CHECKLIST, encoding="utf-8")
        return "完成第 1 版"

    monkeypatch.setattr(cwi, "_codex", fake_codex)

    async def scenario():
        service, store = service_at(tmp_path / "svc")
        try:
            item = store.create_work_item("t", "u", "h8-1", "停止生效测试")
            await service.upsert_workspace(UpsertWorkspaceRequest(
                tenant_id="t", user_id="u", session_id=item.session_id, request_id="ws-h8",
                workspace_id="ws-h8", display_name="H8", path=str(repo),
            ))
            await service.confirm_work_item(ConfirmWorkItemRequest(
                "t", "u", "cf-h8", item.task_id, "ws-h8",
                goal="完成清单", allowed_paths=("checklist.py",),
                verification_command=check_cmd, aelia_managed=True,
            ))
            # Produce a real verified output first
            handle = await service.start_work_item(StartWorkItemRequest(
                "t", "u", "st-h8-1", item.task_id, "codex",
            ))
            async for _ in service.stream_events(EventStreamRequest(
                tenant_id="t", user_id="u", session_id=item.session_id, run_id=handle.run_id, request_id="ev-h8-1",
            )):
                pass

            # User clicks Stop
            stop_info = await service.stop_work_item(WorkItemLookupRequest("t", "u", "stop-1", item.task_id))
            assert stop_info.stopped and stop_info.task_id == item.task_id

            # Late/waiting reply arrives and tries to auto-start next step -> strictly blocked!
            with pytest.raises(AgentServiceError, match="已停止"):
                await service.start_work_item(
                    StartWorkItemRequest("t", "u", "late-1", item.task_id, "aelia"),
                    auto_followup=True,
                )

            # Already-produced verification receipt is still intact
            detail = await service.get_work_item(WorkItemLookupRequest("t", "u", "lk-h8", item.task_id))
            assert len(detail.verifications) == 1 and detail.verifications[0].exit_code == 0
        finally:
            await service.close()

    asyncio.run(scenario())


async def test_stop_during_dispatch_and_missing_quota(tmp_path, monkeypatch, codex_quota):
    repo = tmp_path / "project"
    _init_checklist_repo(repo)
    service, store = service_at(tmp_path / "service")
    try:
        item = store.create_work_item("t", "u", "idea", "做一个清单")
        await service.upsert_workspace(UpsertWorkspaceRequest(
            "t", "u", item.session_id, "ws", workspace_id="ws", display_name="Test", path=str(repo)))
        await service.confirm_work_item(ConfirmWorkItemRequest(
            "t", "u", "cf", item.task_id, "ws", goal="清单", allowed_paths=("checklist.py",),
            verification_command="python test_checklist.py", aelia_managed=True))
        entered, release = asyncio.Event(), asyncio.Event()
        async def load_identity(**kwargs):
            entered.set()
            await release.wait()
            return {}
        async def fake_worker(*args):
            pass
        monkeypatch.setattr(service, "_run_work_item", fake_worker)
        monkeypatch.setattr(service, "build_cross_model_identity_context", load_identity)
        pending = asyncio.create_task(service.start_work_item(
            StartWorkItemRequest("t", "u", "auto", item.task_id, "aelia"), auto_followup=True))
        await asyncio.wait_for(entered.wait(), 3)
        await service.stop_work_item(WorkItemLookupRequest("t", "u", "stop", item.task_id))
        release.set()
        with pytest.raises(AgentServiceError, match="已停止"):
            await pending
        monkeypatch.delenv("TSAGENT_CODEX_QUOTA_FILE")
        from agent.service import codex_quota as account
        async def unavailable():
            raise OSError("offline")
        monkeypatch.setattr(account, "read_limits", unavailable)
        with pytest.raises(AgentServiceError, match="额度"):
            await service.start_work_item(StartWorkItemRequest("t", "u", "manual", item.task_id, "aelia"))
        assert service._is_work_item_stopped("t", item.task_id)
        assert not store.list_work_item_runs("t", item.task_id)

        async def almost_exhausted():
            return CodexQuotaSnapshot("now", (CodexQuotaWindow("weekly", 52),))

        monkeypatch.setattr(account, "read_limits", almost_exhausted)
        await service.start_work_item(StartWorkItemRequest("t", "u", "resume", item.task_id, "aelia"))
        assert not service._is_work_item_stopped("t", item.task_id)
        assert store.count_active_coding_runs() == 1
        second = store.create_work_item("t", "u", "idea2", "另一份清单")
        await service.confirm_work_item(ConfirmWorkItemRequest(
            "t", "u", "cf2", second.task_id, "ws", goal="清单二", allowed_paths=("checklist.py",),
            verification_command="python test_checklist.py", aelia_managed=True))
        with pytest.raises(AgentServiceError, match="在途 1 项"):
            await service.start_work_item(StartWorkItemRequest("t", "u", "second", second.task_id, "aelia"))
        assert not store.list_work_item_runs("t", second.task_id)
    finally:
        await service.close()
