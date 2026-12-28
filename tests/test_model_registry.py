"""Model registry and Run routing, using SQLite and offline provider replies."""

import asyncio
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import agent.llm as llm_module
import tests.test_ha_r1_harness as harness
from agent.cognition.intent_engine import IntentEngine
from agent.runtime_store.sqlite import SqliteRuntimeStore
from agent.service.contracts import (
    DeleteModelEntryRequest,
    GetSettingsRequest,
    ListModelEntriesRequest,
    SetDefaultModelRequest,
    TrialPersonaRequest,
    UpdateSettingsRequest,
    UpsertModelEntryRequest,
)
from agent.service.errors import AgentServiceError, ServiceErrorCode


SCOPE = ("ha-tenant", "ha-user")


def _request(contract, **overrides):
    return contract.from_dict({
        "tenant_id": SCOPE[0],
        "user_id": SCOPE[1],
        "session_id": "ha-session",
        "request_id": "req-model",
        **overrides,
    })


class TestRegistry:
    def test_first_entry_becomes_default_and_rename_keeps_it(self, tmp_path):
        store = SqliteRuntimeStore.open(tmp_path / "runtime.sqlite")
        try:
            first = store.upsert_model_entry(*SCOPE, "m-a", "A", "ollama", "qwen3:8b")
            second = store.upsert_model_entry(*SCOPE, "m-b", "B", "deepseek", "deepseek-chat")
            renamed = store.upsert_model_entry(*SCOPE, "m-a", "Renamed", "ollama", "qwen3:8b")
            assert first.is_default and not second.is_default
            assert renamed.is_default
            assert renamed.display_name == "Renamed"
            assert renamed.model_id == first.model_id
        finally:
            store.close()

    def test_invalid_provider_rejected(self):
        with pytest.raises(ValueError, match="unknown provider"):
            _request(UpsertModelEntryRequest, display_name="X", provider="openai", model_id="gpt-4")

    def test_existing_entries_without_an_owner_are_kept_unassigned(self, tmp_path):
        path = tmp_path / "runtime.sqlite"
        store = SqliteRuntimeStore.open(path)
        generation = store.store_generation
        store.close()

        connection = sqlite3.connect(path)
        try:
            connection.execute("ALTER TABLE model_entries DROP COLUMN user_id")
            connection.execute(
                "INSERT INTO model_entries VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (SCOPE[0], "shared", "Shared", "ollama", "qwen3:8b", 1, "2026-12-03T00:00:00Z", generation),
            )
            connection.commit()
            store = SqliteRuntimeStore.open(path)
            try:
                assert not store.list_model_entries(*SCOPE)
                assert store.get_default_model_entry(*SCOPE) is None
                assert connection.execute(
                    "SELECT user_id, model_id FROM model_entries WHERE entry_id = 'shared'"
                ).fetchone() == ("", "qwen3:8b")
            finally:
                store.close()
        finally:
            connection.close()

    def test_same_tenant_users_own_separate_entries(self, tmp_path):
        async def scenario():
            service, _ = harness.service_at(tmp_path)
            try:
                own = await service.upsert_model_entry(_request(
                    UpsertModelEntryRequest, entry_id="m-alice", display_name="A",
                    provider="ollama", model_id="qwen-a",
                ))
                bob = {"user_id": "bob", "session_id": "bob-session"}
                foreign = await service.upsert_model_entry(_request(
                    UpsertModelEntryRequest, **bob, entry_id="m-bob", display_name="B",
                    provider="ollama", model_id="qwen-b",
                ))
                assert own.is_default and foreign.is_default
                assert await service.list_model_entries(_request(ListModelEntriesRequest)) == [own]
                assert await service.list_model_entries(_request(ListModelEntriesRequest, **bob)) == [foreign]

                with pytest.raises(AgentServiceError) as caught:
                    await service.upsert_model_entry(_request(
                        UpsertModelEntryRequest, **bob, entry_id=own.entry_id,
                        display_name="Other name", provider="ollama", model_id="qwen-b",
                    ))
                assert caught.value.code is ServiceErrorCode.IDENTITY_MISMATCH
                for call, request_type in (
                    (service.set_default_model, SetDefaultModelRequest),
                    (service.delete_model_entry, DeleteModelEntryRequest),
                ):
                    with pytest.raises(AgentServiceError) as caught:
                        await call(_request(request_type, **bob, entry_id=own.entry_id))
                    assert caught.value.code is ServiceErrorCode.IDENTITY_MISMATCH
                assert await service.list_model_entries(_request(ListModelEntriesRequest)) == [own]
                assert await service.list_model_entries(_request(ListModelEntriesRequest, **bob)) == [foreign]
            finally:
                await service.close()

        asyncio.run(scenario())


def _stub_ollama(monkeypatch, before_intent=None):
    """Keep the real router and stub only Ollama transport replies."""
    router = llm_module.application_llm
    monkeypatch.setattr(router, "_provider_mode", "ollama")
    monkeypatch.setattr(router, "_ollama_model", "base-ollama")
    monkeypatch.setattr(router, "_ollama", None)
    engine = IntentEngine()
    engine.set_llm(router)
    monkeypatch.setattr("agent.orchestrator.planner.intent_engine", engine)
    monkeypatch.setattr("agent.answer_generator.llm", router)

    class StubOllama:
        def __init__(self, *, model, base_url, timeout):
            self.model = model
            self.base_url = base_url
            self.timeout = timeout

        async def ainvoke(self, messages, **kwargs):
            if "目标语义理解引擎" in messages[0].content:
                payload = messages[-1].content.split("\n", 1)[1].split("\n[当前时间:", 1)[0]
                text = json.loads(payload)["current_request"]
                if before_intent is not None:
                    await before_intent(text, self.model)
                content = json.dumps(harness.intent(text, domain="闲聊", action="chat"), ensure_ascii=False)
            else:
                content = f"reply from {self.model}"
            return SimpleNamespace(content=content)

    monkeypatch.setattr(llm_module, "_OllamaHTTPProvider", StubOllama)


def test_default_switch_changes_the_next_run_and_survives_restart(tmp_path, monkeypatch):
    async def scenario():
        first_text = "聊聊今天的心情"
        arrived = asyncio.Event()
        release = asyncio.Event()

        async def before_intent(text, model):
            if text == first_text:
                assert model == "qwen-a"
                arrived.set()
                await release.wait()

        _stub_ollama(monkeypatch, before_intent)
        service, _ = harness.service_at(tmp_path)
        try:
            first = await service.upsert_model_entry(_request(
                UpsertModelEntryRequest, display_name="A", provider="ollama", model_id="qwen-a",
            ))
            second = await service.upsert_model_entry(_request(
                UpsertModelEntryRequest, display_name="B", provider="ollama", model_id="qwen-b",
            ))
            task = asyncio.create_task(harness.run_turn(service, first_text, 1))
            try:
                await asyncio.wait_for(arrived.wait(), timeout=5)
                chosen = await service.set_default_model(_request(SetDefaultModelRequest, entry_id=second.entry_id))
                assert chosen.is_default
                active = await service.get_settings(_request(GetSettingsRequest))
                assert (active.active_provider, active.active_model) == ("ollama", "qwen-b")
                next_run, _ = await harness.run_turn(service, "聊聊明天的计划", 2, session="another-session")
                assert next_run.status.value == "COMPLETED", next_run
                assert next_run.output.text == "reply from qwen-b"
            finally:
                release.set()
                in_flight, _ = await task
            assert in_flight.status.value == "COMPLETED", in_flight
            assert in_flight.output.text == "reply from qwen-a"
        finally:
            await service.close()

        service, _ = harness.service_at(tmp_path)
        try:
            entries = {m.entry_id: m for m in await service.list_model_entries(_request(ListModelEntriesRequest))}
            assert entries[first.entry_id].model_id == "qwen-a" and not entries[first.entry_id].is_default
            assert entries[second.entry_id].is_default
            restarted, _ = await harness.run_turn(service, "再聊一句", 3)
            assert restarted.status.value == "COMPLETED", restarted
            assert restarted.output.text == "reply from qwen-b"
        finally:
            await service.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("value", [-1, 101, True, False, 80.5, "80", ""])
def test_codex_usage_rejects_invalid_values_on_wire_and_in_process(value):
    fields = dict(tenant_id=SCOPE[0], user_id=SCOPE[1], session_id="s", request_id="r", codex_max_usage_pct=value)
    with pytest.raises(ValueError):
        UpdateSettingsRequest(**fields)
    with pytest.raises(ValueError):
        UpdateSettingsRequest.from_dict(fields)


def test_llama_cpp_quota_update_preserves_the_model_across_restart(tmp_path, monkeypatch):
    from agent import local_qwen

    monkeypatch.setenv("TSAGENT_QWEN_PORT", "18084")
    monkeypatch.setenv("TSAGENT_CODEX_MODEL", "env-model")
    monkeypatch.delenv("TSAGENT_CODEX_MIN_REMAINING_PCT", raising=False)
    monkeypatch.setattr(llm_module.application_llm, "_provider_mode", "llama_cpp")

    async def scenario():
        service, store = harness.service_at(tmp_path)
        try:
            with patch.object(llm_module.LLMRouter, "_get_active_provider", side_effect=AssertionError("client created")):
                settings = await service.get_settings(_request(GetSettingsRequest))
            assert settings.active_provider == "llama_cpp"
            assert settings.active_model == local_qwen.MODEL
            assert settings.codex_max_usage_pct == 50
            with patch.object(llm_module.application_llm, "configure") as configure:
                updated = await service.update_settings(_request(UpdateSettingsRequest, codex_max_usage_pct=80))
                assert updated.codex_model == "env-model"
                updated = await service.update_settings(_request(
                    UpdateSettingsRequest, codex_model="fixture-model", codex_reasoning_effort="high"))
                configure.assert_not_called()
            assert (updated.codex_model, updated.codex_reasoning_effort) == ("fixture-model", "high")
            assert updated.codex_max_usage_pct == 80
            assert updated.provider_mode == "llama_cpp"
        finally:
            await service.close()
            store.close()

        monkeypatch.setenv("TSAGENT_CODEX_MIN_REMAINING_PCT", "32.6")
        service, store = harness.service_at(tmp_path)
        try:
            reopened = await service.get_settings(_request(GetSettingsRequest, session_id="another-session"))
            assert reopened == updated
            cleared = await service.update_settings(_request(
                UpdateSettingsRequest, codex_model="", codex_reasoning_effort=""))
            assert (cleared.codex_model, cleared.codex_reasoning_effort) == ("", "")
            for scope in ({"user_id": "bob"}, {"tenant_id": "other"}):
                other = await service.get_settings(_request(GetSettingsRequest, **scope))
                assert other.codex_max_usage_pct == 67
        finally:
            await service.close()
            store.close()

    asyncio.run(scenario())


def test_deleted_default_stops_driving_new_runs_and_trial_chat(tmp_path, monkeypatch):
    _stub_ollama(monkeypatch)

    async def scenario():
        service, _ = harness.service_at(tmp_path)
        try:
            deleted = await service.upsert_model_entry(_request(
                UpsertModelEntryRequest, display_name="A", provider="ollama", model_id="qwen-a",
            ))
            await service.upsert_model_entry(_request(
                UpsertModelEntryRequest, display_name="B", provider="ollama", model_id="qwen-b",
            ))
            before = await service.trial_persona(_request(TrialPersonaRequest, message="你好"))
            assert before.reply == "reply from qwen-a"

            await service.delete_model_entry(_request(DeleteModelEntryRequest, entry_id=deleted.entry_id))
            entries = await service.list_model_entries(_request(ListModelEntriesRequest))
            assert len(entries) == 1 and not entries[0].is_default
            settings = await service.get_settings(_request(GetSettingsRequest))
            assert settings.active_model == "base-ollama"
            after = await service.trial_persona(_request(TrialPersonaRequest, message="你好"))
            assert after.reply == "reply from base-ollama"
            run, _ = await harness.run_turn(service, "聊聊周末", 1)
            assert run.status.value == "COMPLETED", run
            assert run.output.text == "reply from base-ollama"
        finally:
            await service.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("field", ["codex_model", "codex_reasoning_effort"])
@pytest.mark.parametrize("value", [True, "bad value", "name\n", "--option", 12])
def test_codex_selection_rejects_invalid_input(field, value):
    with pytest.raises(ValueError):
        _request(UpdateSettingsRequest, **{field: value})
