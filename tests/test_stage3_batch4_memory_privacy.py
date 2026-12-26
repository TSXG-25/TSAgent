"""Stage 3 · Batch 4 memory privacy tests — J1/J5/J7/J8 wired through live paths."""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent.memory import long_term
from agent.memory.learning import MemoryLearningDecision, MemoryPolicyProjection
from agent.memory.persistence import MemoryPersistenceBoundary


def _decision(*, provenance: str, scope: str = "user", category: str = "style", key: str = "theme",
              value: str = "浅色简洁", action: str = "UPDATE") -> MemoryLearningDecision:
    return MemoryLearningDecision(
        action=action,
        memory_type="preference",
        scope=scope,
        canonical_key=f"{category}.{key}",
        value=value,
        provenance={"evidence_id": "ev-test-1", "source_kind": provenance, "source_ref": "test-ref"},
        reason_code="EXPLICIT_USER_REQUEST",
    )


def test_j1_provenance_gate_blocks_model_inference_on_live_persistence_path(tmp_path: Path, monkeypatch):
    """J1 live: model_inference writes to personal preference are refused with INFERENCE_NOT_PROMOTED;
    user_stated writes commit through the same boundary."""
    monkeypatch.setattr(long_term, "FACTS_DB_PATH", tmp_path / "facts.db")
    long_term._init_facts_db()
    policy = MemoryPolicyProjection(scope="user", namespace="t:u")

    blocked = MemoryPersistenceBoundary.commit(_decision(provenance="model_inference"), policy)
    assert blocked.committed is False
    assert blocked.reason_code == "INFERENCE_NOT_PROMOTED"
    assert long_term.list_fact_records("t:u") == []

    allowed = MemoryPersistenceBoundary.commit(_decision(provenance="user_stated"), policy)
    assert allowed.committed is True and allowed.record_id
    rows = long_term.list_fact_records("t:u")
    assert len(rows) == 1 and rows[0]["source_kind"] == "user_stated" and rows[0]["value"] == "浅色简洁"


def test_j5_service_forget_fact_erases_active_record_and_history(tmp_path: Path, monkeypatch):
    """J5 live: AgentService.forget_fact removes the fact AND its archived history for good."""
    from tests.test_ha_r1_harness import service_at

    monkeypatch.setattr(long_term, "FACTS_DB_PATH", tmp_path / "facts.db")
    long_term._init_facts_db()

    async def scenario():
        service, _store = service_at(tmp_path)
        try:
            # write twice so the first value lands in the history archive
            for value, ref in (("浅色简洁", "fb-1"), ("暖白极简", "fb-2")):
                long_term.record_provenanced_fact(
                    "t:u", "style", "theme", value,
                    provenance="user_stated", source_ref=ref, scope="user",
                )
            assert len(long_term.list_fact_records("t:u")) == 1

            result = await service.forget_fact(SimpleNamespace(
                tenant_id="t", user_id="u", category="style", key="theme", scope="user",
            ))
            assert result.removed is True
            assert long_term.list_fact_records("t:u") == []
            # history archive must be gone too — nothing resurfaces in later generations
            import sqlite3
            with sqlite3.connect(tmp_path / "facts.db") as conn:
                remaining = conn.execute(
                    "SELECT COUNT(*) FROM fact_history WHERE user_id = 't:u' AND category = 'style' AND key = 'theme'",
                ).fetchone()[0]
            assert remaining == 0
        finally:
            await service.close()

    asyncio.run(scenario())


def test_j7_blackhole_egress_scan_blocks_cloud_and_brief_surfaces(tmp_path: Path, monkeypatch):
    """J7 live: payloads carrying blackhole-scoped memory entries are blocked at the cloud egress
    and daily-brief surfaces; clean payloads pass through."""
    from agent.memory.egress import assert_no_blackhole_egress

    clean = {"goal": "写个清单", "facts": [{"scope": "user", "key": "theme", "value": "浅色"}]}
    assert_no_blackhole_egress(clean, provider_mode="deepseek-flash", target_surface="cloud")
    assert_no_blackhole_egress(clean, provider_mode="ollama", target_surface="daily_brief")

    tainted = {"goal": "写个清单", "facts": [{"scope": "blackhole", "key": "mood", "value": "私人日记"}]}
    with pytest.raises(PermissionError):
        assert_no_blackhole_egress(tainted, provider_mode="deepseek-flash", target_surface="cloud")
    with pytest.raises(PermissionError):
        assert_no_blackhole_egress(tainted, provider_mode="ollama", target_surface="daily_brief")
    nested = {"outer": [{"inner": [{"scope": "blackhole", "key": "x", "value": "y"}]}]}
    with pytest.raises(PermissionError):
        assert_no_blackhole_egress(nested, provider_mode="ollama", target_surface="cloud")


def test_j8_recall_requires_matching_item_and_command(tmp_path: Path, monkeypatch):
    """J8: only the same item and verification command can retrieve a repair."""
    monkeypatch.setattr(long_term, "FACTS_DB_PATH", tmp_path / "facts-j8.db")
    long_term._init_facts_db()

    lid = long_term.record_failure_lesson(
        "t:u", task_id="task-1",
        error_signature="python tests/verify.py :: exit 1 :: AssertionError: expected total 42",
        fix_summary="只修复合计口径，保持已通过的交互",
        evidence_ref="run-1:deadbeef",
    )
    recalled = long_term.recall_failure_lessons("t:u", "python tests/verify.py", task_id="task-1")
    assert len(recalled) == 1 and recalled[0]["lesson_id"] == lid
    assert not long_term.recall_failure_lessons("t:u", "pytest unrelated", task_id="task-1")
    assert not long_term.recall_failure_lessons("t:u", "python tests/verify.py", task_id="task-2")


def test_j7_blackhole_invisible_to_default_queries_at_source(tmp_path: Path, monkeypatch):
    """Patch-2 live: a blackhole-scoped fact never surfaces through default (scope=None) reads —
    get_facts / get_facts_text / list_fact_records / AgentService.list_facts all exclude it at the
    query source. Only the internal store accepts explicit private reads."""
    from tests.test_ha_r1_harness import service_at

    monkeypatch.setattr(long_term, "FACTS_DB_PATH", tmp_path / "facts.db")
    long_term._init_facts_db()
    long_term.record_provenanced_fact(
        "t:u", "diary", "mood", "黑洞私密内容",
        provenance="user_stated", source_ref="bh-test", scope=long_term.BLACKHOLE_SCOPE,
    )
    long_term.record_provenanced_fact(
        "t:u", "style", "theme", "浅色简洁",
        provenance="user_stated", source_ref="normal-test", scope="user",
    )

    facts = long_term.get_facts("t:u")
    assert "diary" not in facts and facts["style"]["theme"] == "浅色简洁"
    text = long_term.get_facts_text("t:u")
    assert "黑洞私密内容" not in text and "浅色简洁" in text
    rows = long_term.list_fact_records("t:u")
    assert [r["key"] for r in rows] == ["theme"]
    assert long_term.get_fact("t:u", "diary", "mood") is None

    explicit = long_term.list_fact_records("t:u", scope=long_term.BLACKHOLE_SCOPE)
    assert [r["key"] for r in explicit] == ["mood"]
    assert long_term.get_fact("t:u", "diary", "mood", scope=long_term.BLACKHOLE_SCOPE) == "黑洞私密内容"

    async def rpc_check():
        service, store = service_at(tmp_path)
        try:
            rows_rpc = await service.list_facts(SimpleNamespace(tenant_id="t", user_id="u", scope="", limit=100))
            assert all(r.key != "mood" for r in rows_rpc)
            assert any(r.key == "theme" for r in rows_rpc)
            from agent.service.errors import AgentServiceError
            private = SimpleNamespace(tenant_id="t", user_id="u", scope="blackhole",
                                      category="diary", key="mood", limit=100)
            for action in (service.list_facts, service.forget_fact):
                with pytest.raises(AgentServiceError, match="黑洞"):
                    await action(private)
            private.scope = ""
            assert not (await service.forget_fact(private)).removed
            assert long_term.get_fact("t:u", "diary", "mood", scope="blackhole") == "黑洞私密内容"
        finally:
            store.close()

    asyncio.run(rpc_check())
