"""Stage 3 · Batch 3 tests covering G2, G6-G8, H5-H7, I3-I8."""
from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

import pytest

from agent import flash_budget
from agent.duty import (
    ForegroundActivityGuard,
    OvernightFolderIndexer,
    SingleHostScheduleLease,
    check_repo_changes_before_brief,
)
from agent.service.contracts import WorkItemLookupRequest
from agent.service.errors import AgentServiceError
from agent.service.service import AgentService
from tests.test_ha_r1_harness import service_at


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@local", *args],
        cwd=repo,
    ).decode().strip()


def test_g2_g6_g7_g8_version_diff_partial_delivery_workbench_routing_and_publish_gate(tmp_path: Path):
    """G2: Side-by-side diff; G6: Partial delivery; G7: Workbench routing with project/version/path; G8: Publish gate."""
    repo = tmp_path / "g2-repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    (repo / "app.py").write_text("X = 1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "v1")
    v1 = _git(repo, "rev-parse", "HEAD")
    (repo / "app.py").write_text("X = 2\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "v2")
    v2 = _git(repo, "rev-parse", "HEAD")

    async def scenario():
        service, _ = service_at(tmp_path / "svc")
        try:
            diff = await service.compare_candidate_versions(repo_path=repo, base_commit=v1, candidate_commit=v2)
            assert diff["base_commit"] == v1 and diff["candidate_commit"] == v2
            assert diff["changed_files"] == [{"status": "M", "path": "app.py"}]
            assert "+X = 2" in diff["diff_preview"]
        finally:
            await service.close()

    asyncio.run(scenario())

    # G6
    part = AgentService.deliver_partial_result(
        completed_parts=["核心清单读写"], remaining_parts=["多端云同步"], blocker_reason="当前断网",
    )
    assert part["status"] == "partial" and part["resumable_individually"] is True

    # G7: Same filename across two projects resolves cleanly to distinct routes & planets
    r_code_a = AgentService.route_artifact_to_workbench(project_id="proj-a", version="v2", path="index.py")
    r_code_b = AgentService.route_artifact_to_workbench(project_id="proj-b", version="v1", path="index.py")
    r_doc = AgentService.route_artifact_to_workbench(project_id="proj-a", version="v2", path="report.md")
    r_media = AgentService.route_artifact_to_workbench(project_id="proj-a", version="v2", path="preview.png")
    assert r_code_a["planet"] == "mars" and r_doc["planet"] == "venus" and r_media["planet"] == "neptune"
    assert r_code_a["route"] != r_code_b["route"]

    # G8
    unconfirmed = AgentService.build_publish_checklist(
        targets=["GitHub Release"], audience=["团队成员"], artifacts=["checklist.py"], confirmed=False,
    )
    assert unconfirmed["external_side_effect_executed"] is False


def test_h5_h6_h7_per_project_ledger_reviewer_roi_and_offline_split(tmp_path: Path):
    """H5: Isolated per-project ledger; H6: Flag zero-value reviewer; H7: Local runs offline, cloud resumes online."""
    alloc = flash_budget.Allocation(month=flash_budget.month_now(), limit=100_000_000, ledger=tmp_path / "ledger.sqlite")
    flash_budget.record_work_item_cost("task-A", model_micro_cny=20_000, search_credits=4, codex_calls=1, elapsed_ms=1500, allocation=alloc)
    flash_budget.record_work_item_cost("task-B", model_micro_cny=5_000, search_credits=1, codex_calls=0, elapsed_ms=400, allocation=alloc)
    sum_a = flash_budget.work_item_cost_summary("task-A", allocation=alloc)
    sum_b = flash_budget.work_item_cost_summary("task-B", allocation=alloc)
    assert sum_a["model_micro_cny"] == 20_000 and sum_a["search_credits"] == 4
    assert sum_b["model_micro_cny"] == 5_000 and sum_b["search_credits"] == 1

    # H6: 3 consecutive paraphrase-only reviews trigger recommend_prune=True
    roi = flash_budget.evaluate_reviewer_roi([
        {"new_findings_count": 0, "cost_micro_cny": 1000, "elapsed_ms": 2000},
        {"new_findings_count": 0, "cost_micro_cny": 1000, "elapsed_ms": 2000},
        {"new_findings_count": 0, "cost_micro_cny": 1000, "elapsed_ms": 2000},
    ])
    assert roi["recommend_prune"] is True and roi["total_cost_micro_cny"] == 3000

    # H7: Offline executes local steps only; reconnect runs ONLY deferred cloud step
    steps = [
        {"step_id": "local-scan", "requires_network": False},
        {"step_id": "cloud-review", "requires_network": True},
    ]
    offline = flash_budget.plan_offline_execution(steps, online=False)
    assert offline["run_now"] == ["local-scan"] and offline["blocked_offline"] == ["cloud-review"]
    online = flash_budget.plan_offline_execution(steps, online=True, completed_step_ids={"local-scan"})
    assert online["run_now"] == ["cloud-review"] and online["skipped_done"] == ["local-scan"]


def test_i3_i4_i5_i6_i7_i8_duty_guards_mobile_capture_and_backup_restore(tmp_path: Path):
    """I3-I8: Git change check, overnight folder dedup, foreground yield, single-host lease, mobile capture-only, backup/restore."""
    # I3: Unchanged repo skips LLM call; new commit triggers LLM
    repo = tmp_path / "i3-repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    (repo / "f.txt").write_text("v1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "v1")
    c1 = _git(repo, "rev-parse", "HEAD")
    r_same = check_repo_changes_before_brief(repo, last_commit=c1, last_test_ok=True, current_test_ok=True)
    assert r_same["should_call_llm"] is False
    (repo / "f.txt").write_text("v2\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "v2")
    r_diff = check_repo_changes_before_brief(repo, last_commit=c1, last_test_ok=True, current_test_ok=True)
    assert r_diff["should_call_llm"] is True and r_diff["changed_files"] == ["f.txt"]

    # I4: Night 1 indexes new files; night 2 skips unchanged files
    docs_dir = tmp_path / "inbox-docs"
    docs_dir.mkdir()
    (docs_dir / "paper1.md").write_text("hello", encoding="utf-8")
    indexer = OvernightFolderIndexer(tmp_path / "night-state.json")
    assert [p.name for p in indexer.scan_new_or_changed(docs_dir)] == ["paper1.md"]
    assert indexer.scan_new_or_changed(docs_dir) == []

    # I5: Foreground work pauses background inference
    guard = ForegroundActivityGuard()
    assert guard.allow_background_inference() is True
    guard.begin_foreground("user-coding")
    assert guard.allow_background_inference() is False
    guard.end_foreground("user-coding")
    assert guard.allow_background_inference() is True

    # I6: Two online machines race for same schedule slot -> strictly ONE acquires
    lease = SingleHostScheduleLease(tmp_path / "leases.sqlite")
    a = lease.try_acquire("daily-brief", "2026-12-24T08:00", "mac-mini")
    b = lease.try_acquire("daily-brief", "2026-12-24T08:00", "macbook-pro")
    assert a.acquired is True and b.acquired is False and b.owner_host == "mac-mini"

    # I7 + I8: Mobile capture-only intake + full backup/restore migration drill
    alloc = flash_budget.Allocation(month=flash_budget.month_now(), limit=100_000_000, ledger=tmp_path / "src-ledger.sqlite")

    async def scenario():
        svc1, _ = service_at(tmp_path / "host-a")
        try:
            captured = await svc1.mobile_capture_idea(
                tenant_id="t", user_id="u", request_id="mob-1", text="手机记下：周末做露营清单",
            )
            flash_budget.record_work_item_cost(captured.task_id, model_micro_cny=1234, allocation=alloc)
            for forbidden in ("dispatch", "read_project", "approve"):
                with pytest.raises(AgentServiceError, match="手机端仅允许记想法"):
                    await svc1.mobile_capture_idea(
                        tenant_id="t", user_id="u", request_id=f"mob-{forbidden}",
                        text="attempt", requested_action=forbidden,
                    )
            archive = tmp_path / "migration.zip"
            await svc1.export_state_backup(backup_zip=archive, budget_ledger_path=alloc.ledger)
        finally:
            await svc1.close()

        # Restore onto brand-new host directory and verify old item + cost survived!
        restored = AgentService.restore_state_backup(tmp_path / "migration.zip", tmp_path / "host-b")
        svc2, _ = service_at(tmp_path / "host-b-check")
        await svc2.close()
        from agent.service import create_default_agent_service
        ws_b = tmp_path / "host-b-ws"
        ws_b.mkdir()
        svc_restored = create_default_agent_service(restored["runtime_db"], workspace_root=ws_b)
        try:
            detail = await svc_restored.get_work_item(WorkItemLookupRequest("t", "u", "lk-res", captured.task_id))
            assert detail.item.original_text == "手机记下：周末做露营清单"
            restored_alloc = flash_budget.Allocation(
                month=flash_budget.month_now(), limit=100_000_000, ledger=restored["budget_ledger"],
            )
            assert flash_budget.work_item_cost_summary(captured.task_id, allocation=restored_alloc)["model_micro_cny"] == 1234
        finally:
            await svc_restored.close()

    asyncio.run(scenario())
