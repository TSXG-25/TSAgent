"""Stage 3 · Batch 4 tests covering J2, J3, J4, J5, J7, J8."""
from __future__ import annotations

from pathlib import Path
import pytest

from agent.memory import long_term


def test_j2_j3_j4_j5_memorable_moments_project_scope_history_and_forget(tmp_path: Path, monkeypatch):
    """J2: 10 small-talk turns -> 0 memories; J3: project dark-mode stays scoped; J4: ephemeral keeps long-term & same-scope archives history; J5: deletion stops retrieval."""
    monkeypatch.setattr(long_term, "FACTS_DB_PATH", tmp_path / "facts.db")
    long_term._init_facts_db()

    # J2: Ten small-talk messages produce ZERO new memories
    for idx in range(10):
        res = long_term.record_memorable_moment(
            "t:u", moment="small_talk", category="preference", key=f"chat_{idx}",
            value="今天天气不错", provenance="user_stated", source_ref=f"msg-{idx}",
        )
        assert res is None
    assert long_term.list_fact_records("t:u") == []

    # Real explicit feedback writes cleanly
    long_term.record_memorable_moment(
        "t:u", moment="explicit_feedback", category="style", key="theme",
        value="浅色简洁", provenance="user_stated", source_ref="fb-1", scope="user",
    )

    # J3: Project-scoped habit ("这个页面用深色") stays inside proj-a, never pollutes proj-b!
    long_term.record_memorable_moment(
        "t:u", moment="adopt", category="style", key="theme",
        value="深色", provenance="user_stated", source_ref="proj-a-v1", scope=long_term.project_scope("proj-a"),
    )
    assert long_term.get_scoped_preferences("t:u", project_id="proj-a")["style.theme"] == "深色"
    assert long_term.get_scoped_preferences("t:u", project_id="proj-b")["style.theme"] == "浅色简洁"

    # J4: Temporary ephemeral instruction does NOT overwrite long-term setting
    eph = long_term.update_scoped_preference(
        "t:u", category="style", key="theme", value="高对比纯黑",
        scope="ephemeral", provenance="user_stated", source_ref="once-1",
    )
    assert eph["ephemeral"] is True
    assert long_term.get_scoped_preferences("t:u")["style.theme"] == "浅色简洁"

    # Same-scope replacement archives previous value in history
    long_term.update_scoped_preference(
        "t:u", category="style", key="theme", value="暖白极简",
        scope="user", provenance="user_stated", source_ref="fb-2",
    )
    assert long_term.get_scoped_preferences("t:u")["style.theme"] == "暖白极简"
    hist = long_term.get_fact_history("t:u", scope="user", category="style", key="theme")
    assert len(hist) == 1 and hist[0]["value"] == "浅色简洁"

    # J5: Deletion clears both active preference and history; next lookup returns nothing
    assert long_term.forget_fact_completely("t:u", "style", "theme", scope="user") is True
    assert "style.theme" not in long_term.get_scoped_preferences("t:u")
    assert long_term.get_fact_history("t:u", scope="user", category="style", key="theme") == []


def test_j7_and_j8_blackhole_isolation_and_failure_lessons(tmp_path: Path, monkeypatch):
    """J7: Blackhole stays local-Qwen only and invisible to external/daily briefs; J8: Failure lessons recall and track usage."""
    monkeypatch.setattr(long_term, "FACTS_DB_PATH", tmp_path / "facts-j78.db")
    long_term._init_facts_db()

    # J7: Enforce local-only model & surface boundaries
    long_term.enforce_blackhole_isolation(provider_mode="llama_cpp", target_surface="blackhole")
    long_term.enforce_blackhole_isolation(provider_mode="ollama", target_surface="blackhole")
    with pytest.raises(PermissionError, match="仅允许本地千问"):
        long_term.enforce_blackhole_isolation(provider_mode="deepseek", target_surface="blackhole")
    for surface in ("cloud", "daily_brief", "external_workbench"):
        with pytest.raises(PermissionError, match="禁止进入"):
            long_term.enforce_blackhole_isolation(provider_mode="ollama", target_surface=surface)

    # Store private Blackhole note in isolated namespace; normal preference query must NOT see it!
    long_term.record_provenanced_fact(
        "blackhole:t:u", "diary", "mood", "私人日记绝不外泄",
        provenance="user_stated", source_ref="bh-1", scope=long_term.BLACKHOLE_SCOPE,
    )
    public_prefs = long_term.get_scoped_preferences("t:u", project_id="proj-a", include_blackhole=False)
    assert all("私人日记" not in v for v in public_prefs.values())
    bh_prefs = long_term.get_scoped_preferences("t:u", include_blackhole=True)
    assert bh_prefs["diary.mood"] == "私人日记绝不外泄"

    # J8: Record a real failure + fix, recall on similar task, and track whether it was applied
    lid = long_term.record_failure_lesson(
        "t:u",
        error_signature="ConnectError: trust_env=False bypassed system proxy",
        fix_summary="Set trust_env=True on cloud httpx.AsyncClient",
        evidence_ref="commit:62b7c2cb",
    )
    recalled = long_term.recall_failure_lessons("t:u", "ConnectError")
    assert len(recalled) == 1 and recalled[0]["evidence_ref"] == "commit:62b7c2cb"
    long_term.mark_lesson_applied(lid, run_id="run-next-1", applied=True)
    updated = long_term.recall_failure_lessons("t:u", "ConnectError")[0]
    assert updated["times_applied"] == 1 and updated["last_outcome"] == "applied" and updated["last_applied_run_id"] == "run-next-1"
