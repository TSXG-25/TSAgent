"""Stage 2 · Batch 4 tests covering I1, I2, J1, J6 (morning brief, alert dedupe, provenance, cross-model identity)."""
from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path

import pytest

from agent.memory import long_term
from agent.service import codex_work_item as cwi
from agent.service.contracts import (
    AdoptWorkItemVersionRequest,
    ConfirmWorkItemRequest,
    EventStreamRequest,
    MorningBriefRequest,
    PublishPersonaRequest,
    SavePersonaDraftRequest,
    StartWorkItemRequest,
    UpsertWorkspaceRequest,
    WorkItemLookupRequest,
)
from tests.test_ha_r1_harness import service_at

pytestmark = pytest.mark.usefixtures("codex_quota")


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@local", *args],
        cwd=repo,
    ).decode().strip()


def _init_repo(repo: Path) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    (repo / "app.py").write_text("OK = False\n", encoding="utf-8")
    (repo / "test_app.py").write_text("import app\nassert app.OK is True, 'still broken'\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")
    return _git(repo, "rev-parse", "HEAD")


def test_j1_provenance_blocks_model_inference_as_fixed_preference(tmp_path: Path, monkeypatch):
    """J1: Model guesses ('你喜欢蓝色') cannot become fixed personal preferences; real sources are tagged."""
    monkeypatch.setattr(long_term, "FACTS_DB_PATH", tmp_path / "facts.db")
    long_term._init_facts_db()

    # Model guess must be rejected from personal preferences
    with pytest.raises(ValueError, match="模型推断不能自动写入"):
        long_term.record_provenanced_fact(
            "t:u", "preference", "favorite_color", "蓝色",
            provenance="model_inference", source_ref="chat-guess-1", scope="user",
        )
    assert long_term.list_fact_records("t:u") == []

    # User-stated, verified_run, and document facts persist with exact provenance
    long_term.record_provenanced_fact(
        "t:u", "preference", "report_style", "简明要点",
        provenance="user_stated", source_ref="omni-msg-1", scope="user",
    )
    long_term.record_provenanced_fact(
        "t:u", "observation", "sqlite_speed", "1.5ms",
        provenance="verified_run", source_ref="run-bench-1", scope="project:tsagent",
    )
    long_term.record_provenanced_fact(
        "t:u", "reference", "license", "MIT",
        provenance="document", source_ref="https://github.com/org/repo", scope="project:tsagent",
    )

    records = {(r["category"], r["key"]): r for r in long_term.list_fact_records("t:u")}
    assert records[("preference", "report_style")]["source_kind"] == "user_stated"
    assert records[("observation", "sqlite_speed")]["source_kind"] == "verified_run"
    assert records[("reference", "license")]["source_kind"] == "document"


def test_i1_morning_brief_silent_on_idle_day_and_links_back_when_active(tmp_path: Path, monkeypatch):
    """I1: Idle day produces should_notify=False; active day links completed & approval items back to projects."""
    repo = tmp_path / "i1-repo"
    _init_repo(repo)
    check_cmd = f"{sys.executable} test_app.py"

    async def fix_codex(view, cancellation, attempt, root: Path, scratch: Path, progress: dict, await_interaction) -> str:
        (root / "app.py").write_text("OK = True\n", encoding="utf-8")
        return "done"

    monkeypatch.setattr(cwi, "_codex", fix_codex)

    async def scenario():
        service, store = service_at(tmp_path / "svc")
        try:
            # 1) Completely idle day -> do NOT disturb
            idle = await service.get_morning_brief(MorningBriefRequest("t", "u", "mb-idle"))
            assert idle.summary == "" and idle.completed_count == 0 and not idle.pending_decisions

            # 2) One completed item + one item waiting for scope confirmation
            done_item = store.create_work_item("t", "u", "i1-done", "完成旅行清单")
            await service.upsert_workspace(UpsertWorkspaceRequest(
                tenant_id="t", user_id="u", session_id=done_item.session_id, request_id="ws-i1",
                workspace_id="ws-i1", display_name="I1", path=str(repo),
            ))
            await service.confirm_work_item(ConfirmWorkItemRequest(
                "t", "u", "cf-i1", done_item.task_id, "ws-i1",
                goal="旅行清单通过检查", allowed_paths=("app.py",), verification_command=check_cmd,
            ))
            h = await service.start_work_item(StartWorkItemRequest("t", "u", "st-i1", done_item.task_id, "codex"))
            async for _ in service.stream_events(EventStreamRequest(
                tenant_id="t", user_id="u", session_id=done_item.session_id, run_id=h.run_id, request_id="ev-i1",
            )):
                pass

            pending_item = store.create_work_item("t", "u", "i1-pend", "待确认范围的露营清单")
            await service.request_work_item_scope(WorkItemLookupRequest("t", "u", "rq-i1", pending_item.task_id))

            brief = await service.get_morning_brief(MorningBriefRequest("t", "u", "mb-1"))
            assert brief.completed_count == 1
            assert any(r["task_id"] == pending_item.task_id and r["link"] == f"#/w/sun?item={pending_item.task_id}" for r in brief.pending_decisions)
            assert f"#/w/sun?item={pending_item.task_id}" in brief.summary
        finally:
            await service.close()

    asyncio.run(scenario())


def test_i2_three_retries_of_same_failure_collapse_into_single_notification(tmp_path: Path, monkeypatch):
    """I2: Three identical consecutive failure retries produce ONE notification; quiet items produce zero."""
    repo = tmp_path / "i2-repo"
    _init_repo(repo)
    check_cmd = f"{sys.executable} test_app.py"
    attempt_no = {"n": 0}

    async def failing_codex(view, cancellation, attempt, root: Path, scratch: Path, progress: dict, await_interaction) -> str:
        attempt_no["n"] += 1
        (root / "app.py").write_text(f"OK = False\nTRY = {attempt_no['n']}\n", encoding="utf-8")
        return f"try {attempt_no['n']}"

    monkeypatch.setattr(cwi, "_codex", failing_codex)

    async def scenario():
        service, store = service_at(tmp_path / "svc")
        try:
            # Quiet unstarted idea must NOT trigger any notification
            store.create_work_item("t", "u", "i2-quiet", "随便记一条以后再说")
            item = store.create_work_item("t", "u", "i2-fail", "连续失败三次的项目")
            await service.upsert_workspace(UpsertWorkspaceRequest(
                tenant_id="t", user_id="u", session_id=item.session_id, request_id="ws-i2",
                workspace_id="ws-i2", display_name="I2", path=str(repo),
            ))
            await service.confirm_work_item(ConfirmWorkItemRequest(
                "t", "u", "cf-i2", item.task_id, "ws-i2",
                goal="修复 OK", allowed_paths=("app.py",), verification_command=check_cmd,
            ))

            # Retry the same failing check 3 times
            for idx in range(1, 4):
                h = await service.start_work_item(StartWorkItemRequest(
                    "t", "u", f"st-i2-{idx}", item.task_id, "codex",
                ))
                async for _ in service.stream_events(EventStreamRequest(
                    tenant_id="t", user_id="u", session_id=item.session_id, run_id=h.run_id, request_id=f"ev-i2-{idx}",
                )):
                    pass

            alerts = list((await service.get_morning_brief(MorningBriefRequest("t", "u", "mb-i2"))).notifications)
            assert len(alerts) == 1
            assert alerts[0]["kind"] == "failed"
            assert alerts[0]["task_id"] == item.task_id
            assert alerts[0]["retry_count"] == 3
        finally:
            await service.close()

    asyncio.run(scenario())


def test_j6_cross_model_identity_preserves_persona_preferences_and_adopted_version(tmp_path: Path, monkeypatch):
    """J6: Switching coordinator model keeps persona, preferences, work-item goal, and adopted version identical."""
    monkeypatch.setattr(long_term, "FACTS_DB_PATH", tmp_path / "facts-j6.db")
    long_term._init_facts_db()

    repo = tmp_path / "j6-repo"
    _init_repo(repo)
    check_cmd = f"{sys.executable} test_app.py"
    svc_dir = tmp_path / "svc"

    async def fix_codex(view, cancellation, attempt, root: Path, scratch: Path, progress: dict, await_interaction) -> str:
        (root / "app.py").write_text("OK = True\n", encoding="utf-8")
        return "fixed"

    monkeypatch.setattr(cwi, "_codex", fix_codex)

    async def setup_state():
        service, store = service_at(svc_dir)
        try:
            # Save & publish persona (addressing & style)
            await service.save_persona_draft(SavePersonaDraftRequest(
                tenant_id="t", user_id="u", session_id="earth-1", request_id="pd-1",
                core={"name": "霄（Aelia）", "address": "船长", "personality": "直接、简洁、重证据"},
                expression={"tone": "直接克制", "verbosity": "concise", "emoji": "never", "proactivity": "reactive", "avoidances": ""},
            ))
            await service.publish_persona(PublishPersonaRequest(
                tenant_id="t", user_id="u", session_id="earth-1", request_id="pp-1", note="正式人格",
            ))
            # Save user-stated preference
            long_term.record_provenanced_fact(
                "t:u", "preference", "delivery_format", "先给结论再给证据",
                provenance="user_stated", source_ref="omni-pref-1", scope="user",
            )
            # Create & adopt v2 on a real work item
            item = store.create_work_item("t", "u", "j6-item", "跨模型连续性测试项目")
            await service.upsert_workspace(UpsertWorkspaceRequest(
                tenant_id="t", user_id="u", session_id=item.session_id, request_id="ws-j6",
                workspace_id="ws-j6", display_name="J6", path=str(repo),
            ))
            await service.confirm_work_item(ConfirmWorkItemRequest(
                "t", "u", "cf-j6", item.task_id, "ws-j6",
                goal="保持简洁可靠", allowed_paths=("app.py",), verification_command=check_cmd,
            ))
            h = await service.start_work_item(StartWorkItemRequest("t", "u", "st-j6", item.task_id, "codex"))
            async for _ in service.stream_events(EventStreamRequest(
                tenant_id="t", user_id="u", session_id=item.session_id, run_id=h.run_id, request_id="ev-j6",
            )):
                pass
            await service.adopt_work_item_version(AdoptWorkItemVersionRequest("t", "u", "ad-j6", item.task_id, h.run_id))
            detail = await service.get_work_item(WorkItemLookupRequest("t", "u", "lk-j6", item.task_id))
            return item.task_id, detail.verifications[0].candidate_commit
        finally:
            await service.close()

    task_id, adopted_commit = asyncio.run(setup_state())

    # After service restart, query cross-model identity across three different coordinator models
    async def verify_across_models():
        service, _ = service_at(svc_dir)
        try:
            ctx_flash = await service.build_cross_model_identity_context(
                tenant_id="t", user_id="u", task_id=task_id, coordinator_model="deepseek-flash",
            )
            ctx_kimi = await service.build_cross_model_identity_context(
                tenant_id="t", user_id="u", task_id=task_id, coordinator_model="kimi-k3",
            )
            ctx_qwen = await service.build_cross_model_identity_context(
                tenant_id="t", user_id="u", task_id=task_id, coordinator_model="sc117-qwen4-35b",
            )
            for ctx in (ctx_flash, ctx_kimi, ctx_qwen):
                assert ctx["persona_core"]["address"] == "船长"
                assert ctx["work_item"]["goal"] == "保持简洁可靠"
                assert ctx["work_item"]["base_commit"] == adopted_commit
                assert any(f["key"] == "delivery_format" and f["value"] == "先给结论再给证据" for f in ctx["trusted_facts"])
            assert ctx_flash["persona_core"] == ctx_kimi["persona_core"] == ctx_qwen["persona_core"]
            assert ctx_flash["persona_expression"] == ctx_kimi["persona_expression"] == ctx_qwen["persona_expression"]
            assert ctx_flash["work_item"] == ctx_kimi["work_item"] == ctx_qwen["work_item"]
        finally:
            await service.close()

    asyncio.run(verify_across_models())
