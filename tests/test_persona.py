"""Earth step-4 contract tests: persona layers, versioning, suggestions,
prompt injection and stateless trial chat."""

import asyncio
import json
from types import SimpleNamespace

import pytest

import tests.test_ha_r1_harness as harness
from agent.runtime_store.sqlite import SqliteRuntimeStore


def _store_at(tmp_path):
    return SqliteRuntimeStore.open(tmp_path / "runtime.sqlite")
from agent.persona import (
    DEFAULT_CORE,
    DEFAULT_EXPRESSION,
    detect_expression_directive,
    normalize_core,
    normalize_expression,
    persona_prompt,
    load_persona_prompt,
    ensure_persona_prompt,
)


def _req(cls, **over):
    base = {
        "tenant_id": "ha-tenant",
        "user_id": "ha-user",
        "session_id": "ha-session",
        "request_id": "req-1",
    }
    base.update(over)
    return cls.from_dict(base)


class TestNormalize:
    def test_defaults_fill_and_unknown_keys_dropped(self):
        core = normalize_core({"name": "X", "evil": "y"})
        assert core["name"] == "X" and core["address"] == "你"
        assert "evil" not in core
        expr = normalize_expression({"verbosity": "loud", "tone": "冷静"})
        assert expr["verbosity"] == "standard" and expr["tone"] == "冷静"

    def test_persona_prompt_renders_identity(self):
        text = persona_prompt(DEFAULT_CORE, DEFAULT_EXPRESSION)
        assert "霄（Aelia）" in text and "人格" in text

    def test_load_persona_prompt_defaults_without_store(self):
        ctx = SimpleNamespace(application=SimpleNamespace(runtime_store=None),
                              tenant_id="t", user_id="u")
        assert "霄（Aelia）" in load_persona_prompt(ctx)


class TestDetection:
    def test_long_term_directive_proposes(self):
        hit = detect_expression_directive("以后给我短一点的回答")
        assert hit["patch"] == {"verbosity": "brief"}
        assert hit["fields"] == ["verbosity"] and "以后" in hit["quote"]

    def test_one_shot_request_does_not_propose(self):
        assert detect_expression_directive("这次回答短一点") is None
        assert detect_expression_directive("帮我写个函数") is None

    def test_avoidance_directive(self):
        hit = detect_expression_directive("以后不要说客套话")
        assert hit["patch"]["avoidances"] == "客套话"

    def test_emoji_directive(self):
        hit = detect_expression_directive("以后别用表情符号")
        assert hit["patch"]["emoji"] == "never"


class TestStore:
    def test_publish_and_current(self, tmp_path):
        store = _store_at(tmp_path)
        core = json.dumps(normalize_core(None), ensure_ascii=False)
        expr = json.dumps({"verbosity": "brief"}, ensure_ascii=False)
        v = store.publish_persona_version("ha-tenant", "ha-user", core, expr)
        layers = store.get_current_persona("ha-tenant", "ha-user")
        assert layers is not None and layers[1]["verbosity"] == "brief"
        # 其他用户不受影响
        assert store.get_current_persona("ha-tenant", "other") is None
        [listed] = store.list_persona_versions("ha-tenant", "ha-user")
        assert listed.version_id == v.version_id

    def test_draft_roundtrip(self, tmp_path):
        store = _store_at(tmp_path)
        d = store.upsert_persona_draft(
            "ha-tenant", "ha-user", '{"name":"霄"}', '{"verbosity":"brief"}'
        )
        assert json.loads(d.expression_json)["verbosity"] == "brief"
        revised = store.upsert_persona_draft(
            "ha-tenant", "ha-user", d.core_json, '{"verbosity":"detailed"}'
        )
        assert revised == store.get_persona_draft("ha-tenant", "ha-user")
        assert json.loads(revised.expression_json)["verbosity"] == "detailed"

    def test_suggestion_dedupe_same_field(self, tmp_path):
        store = _store_at(tmp_path)
        a = store.create_persona_suggestion(
            "ha-tenant", "ha-user", '{"verbosity":"brief"}',
            '["verbosity"]', quote="以后短点",
        )
        b = store.create_persona_suggestion(
            "ha-tenant", "ha-user", '{"verbosity":"detailed"}',
            '["verbosity"]', quote="以后详细点",
        )
        assert b.suggestion_id == a.suggestion_id  # pending 同字段不重复
        store.resolve_persona_suggestion(
            "ha-tenant", "ha-user", a.suggestion_id, "REJECTED"
        )
        c = store.create_persona_suggestion(
            "ha-tenant", "ha-user", '{"verbosity":"detailed"}',
            '["verbosity"]', quote="以后详细点",
        )
        assert c.suggestion_id != a.suggestion_id

    def test_cross_user_resolve_rejected(self, tmp_path):
        store = _store_at(tmp_path)
        s = store.create_persona_suggestion(
            "ha-tenant", "ha-user", '{}', '["verbosity"]'
        )
        from agent.runtime_store.errors import DurableStoreError
        with pytest.raises(DurableStoreError):
            store.resolve_persona_suggestion(
                "ha-tenant", "other-user", s.suggestion_id, "ACCEPTED"
            )


class TestServicePersona:
    def test_draft_publish_rollback_chain(self, tmp_path):
        from agent.service.contracts import (
            GetPersonaRequest,
            PublishPersonaRequest,
            RollbackPersonaRequest,
            SavePersonaDraftRequest,
        )

        async def scenario():
            service, _store = harness.service_at(tmp_path)
            try:
                p = await service.get_persona(_req(GetPersonaRequest))
                assert p.published is None
                assert p.draft_core["name"] == "霄（Aelia）"

                core = {**p.draft_core, "personality": "冷静克制"}
                expr = {**p.draft_expression, "verbosity": "brief"}
                p = await service.save_persona_draft(
                    _req(SavePersonaDraftRequest, core=core, expression=expr))
                assert p.draft_expression["verbosity"] == "brief"
                assert p.published is None  # 草稿不生效

                p = await service.publish_persona(_req(PublishPersonaRequest))
                assert p.published is not None
                assert p.published.expression["verbosity"] == "brief"
                assert p.published.source == "manual"

                # 改草稿再发布第二版
                expr2 = {**expr, "verbosity": "detailed"}
                p = await service.save_persona_draft(
                    _req(SavePersonaDraftRequest, core=core, expression=expr2))
                p = await service.publish_persona(_req(PublishPersonaRequest))
                assert p.published.expression["verbosity"] == "detailed"
                assert len(p.versions) == 2

                # 回退到第一版 → 新发布一条 source=rollback 的版本
                p = await service.rollback_persona(
                    _req(RollbackPersonaRequest,
                         version_id=p.versions[1].version_id))
                assert p.published.expression["verbosity"] == "brief"
                assert p.published.source == "rollback"
                assert len(p.versions) == 3
            finally:
                await service.close()

        asyncio.run(scenario())

    def test_accept_suggestion_publishes_version(self, tmp_path):
        from agent.service.contracts import (
            GetPersonaRequest,
            RespondPersonaSuggestionRequest,
        )

        async def scenario():
            service, store = harness.service_at(tmp_path)
            try:
                sug = store.create_persona_suggestion(
                    "ha-tenant", "ha-user", '{"verbosity":"brief"}',
                    '["verbosity"]', quote="以后短点",
                    session_id="ha-session", run_id="run-1",
                )
                p = await service.respond_persona_suggestion(
                    _req(RespondPersonaSuggestionRequest,
                         suggestion_id=sug.suggestion_id, accept=True))
                assert p.published.expression["verbosity"] == "brief"
                assert p.published.source == "suggestion"
                assert p.published.suggestion_id == sug.suggestion_id
                [resolved] = [s for s in p.suggestions
                              if s.suggestion_id == sug.suggestion_id]
                assert resolved.status == "ACCEPTED"
            finally:
                await service.close()

        asyncio.run(scenario())

    def test_reject_suggestion_leaves_persona(self, tmp_path):
        from agent.service.contracts import RespondPersonaSuggestionRequest

        async def scenario():
            service, store = harness.service_at(tmp_path)
            try:
                sug = store.create_persona_suggestion(
                    "ha-tenant", "ha-user", '{"verbosity":"brief"}',
                    '["verbosity"]', quote="以后短点",
                )
                p = await service.respond_persona_suggestion(
                    _req(RespondPersonaSuggestionRequest,
                         suggestion_id=sug.suggestion_id, accept=False))
                assert p.published is None
                [resolved] = [s for s in p.suggestions
                              if s.suggestion_id == sug.suggestion_id]
                assert resolved.status == "REJECTED"
            finally:
                await service.close()

        asyncio.run(scenario())

    def test_run_text_creates_pending_suggestion(self, tmp_path, monkeypatch):
        """A start_run containing a long-term directive lands as a PENDING
        suggestion with the run as provenance — nothing auto-applies."""
        from agent.service.contracts import GetPersonaRequest, StartRunRequest

        text = "以后给我短一点的回答"
        harness.setup_provider(monkeypatch, [
            (text, harness.intent(text, artifact=False)), (text, "完成"),
        ])

        async def scenario():
            service, _store = harness.service_at(tmp_path)
            try:
                handle = await service.start_run(StartRunRequest(
                    tenant_id="ha-tenant", user_id="ha-user",
                    session_id="ha-session", request_id="req-directive",
                    request_text=text,
                ))
                p = await service.get_persona(_req(GetPersonaRequest))
                pending = [s for s in p.suggestions if s.status == "PENDING"]
                assert len(pending) == 1
                assert pending[0].run_id == handle.run_id
                assert pending[0].changed_fields == ("verbosity",)
                assert p.published is None  # 未确认前不生效
            finally:
                await service.close()

        asyncio.run(scenario())

    def test_trial_writes_nothing(self, tmp_path, monkeypatch):
        from agent.service.contracts import (
            GetPersonaRequest,
            TrialPersonaRequest,
        )
        import agent.llm as llm_mod

        calls = []

        class FakeLLM:
            async def ainvoke(self, messages):
                calls.append(messages)
                return SimpleNamespace(content="试聊回答")

        monkeypatch.setattr(llm_mod, "llm", FakeLLM())

        async def scenario():
            service, store = harness.service_at(tmp_path)
            try:
                reply = await service.trial_persona(_req(
                    TrialPersonaRequest,
                    core={"name": "霄（Aelia）", "address": "你", "personality": "直接"},
                    expression={"verbosity": "brief"},
                    message="你好",
                    history=[{"role": "user", "content": "之前"}, {"role": "assistant", "content": "回"}],
                ))
                assert reply.reply == "试聊回答"
                system = calls[0][0].content
                assert "霄（Aelia）" in system and "硬性规则" in system
                # 试聊不产生会话、Run、记忆或建议
                p = await service.get_persona(_req(GetPersonaRequest))
                assert p.suggestions == ()
                assert store.list_run_heads("ha-tenant", "ha-session") == []
            finally:
                await service.close()

        asyncio.run(scenario())


class TestPromptInjection:
    def test_build_system_prompt_injects_persona(self):
        from agent.loop.prompt import build_system_prompt

        auth = SimpleNamespace(
            requested_outcomes=["answer"], write_scopes=[],
            requires_execution=False,
        )
        out = build_system_prompt(
            authorization=auth, goal_state={}, skills={}, workflows=[],
            freshness_required=False, source_grounding_required=False,
            persona_text="## 人格\n- 你的名字是 霄（Aelia）",
        )
        assert "霄（Aelia）" in out.split("授权边界")[0]  # 人格在规则之前

    def test_product_context_injects_persona(self):
        from agent.product_context import product_context

        out = product_context("## 人格\n- 你的名字是 霄（Aelia）")
        assert out.startswith("## 人格") and "TSAgent" in out


class TestReviewFixes:
    def test_publish_uses_confirmed_layers_not_stale_draft(self, tmp_path):
        """改完 → 试聊 → 直接发布：发布的是此刻表单，不是上次保存的草稿。"""
        from agent.service.contracts import (
            PublishPersonaRequest,
            SavePersonaDraftRequest,
        )

        async def scenario():
            service, _store = harness.service_at(tmp_path)
            try:
                await service.save_persona_draft(_req(
                    SavePersonaDraftRequest,
                    core={"name": "霄", "address": "你", "personality": "旧"},
                    expression={"verbosity": "standard"},
                ))
                # 表单改成新的、没点保存，直接发布
                p = await service.publish_persona(_req(
                    PublishPersonaRequest,
                    core={"name": "霄", "address": "你", "personality": "新"},
                    expression={"verbosity": "brief"},
                ))
                assert p.published.core["personality"] == "新"
                assert p.published.expression["verbosity"] == "brief"
                assert p.draft_expression["verbosity"] == "brief"  # 草稿同步
            finally:
                await service.close()

        asyncio.run(scenario())

    def test_rollback_scoped_to_owner(self, tmp_path):
        """Bob 不能用 Alice 的版本 ID 把她的人格发布到自己名下。"""
        import json as _json

        store = _store_at(tmp_path)
        v = store.publish_persona_version(
            "ha-tenant", "alice",
            _json.dumps({"name": "Alice人格"}), _json.dumps({"verbosity": "brief"}),
        )
        from agent.runtime_store.errors import DurableStoreError
        with pytest.raises(DurableStoreError):
            store.get_persona_version("ha-tenant", "bob", v.version_id)
        # 本人仍可读取
        assert store.get_persona_version(
            "ha-tenant", "alice", v.version_id
        ).version_id == v.version_id

    def test_cross_user_accept_rejected(self, tmp_path):
        store = _store_at(tmp_path)
        sug = store.create_persona_suggestion(
            "ha-tenant", "alice", '{"verbosity":"brief"}', '["verbosity"]'
        )
        from agent.runtime_store.errors import DurableStoreError
        with pytest.raises(DurableStoreError):
            store.resolve_persona_suggestion(
                "ha-tenant", "bob", sug.suggestion_id, "ACCEPTED"
            )
        with pytest.raises(DurableStoreError):
            store.accept_persona_suggestion(
                "ha-tenant", "bob", sug.suggestion_id,
                fallback_core_json="{}", fallback_expression_json="{}",
            )
        # 建议仍是 PENDING，未产生版本
        assert store.get_persona_suggestion(
            "ha-tenant", "alice", sug.suggestion_id
        ).status == "PENDING"
        assert store.list_persona_versions("ha-tenant", "bob") == []

    def test_accept_failure_leaves_no_version(self, tmp_path):
        """采纳失败（非 PENDING）时既不改状态也不产生版本。"""
        store = _store_at(tmp_path)
        sug = store.create_persona_suggestion(
            "ha-tenant", "ha-user", '{"verbosity":"brief"}', '["verbosity"]'
        )
        store.resolve_persona_suggestion(
            "ha-tenant", "ha-user", sug.suggestion_id, "REJECTED"
        )
        from agent.runtime_store.errors import DurableStoreError
        with pytest.raises(DurableStoreError):
            store.accept_persona_suggestion(
                "ha-tenant", "ha-user", sug.suggestion_id,
                fallback_core_json="{}", fallback_expression_json="{}",
            )
        assert store.list_persona_versions("ha-tenant", "ha-user") == []
        assert store.get_persona_suggestion(
            "ha-tenant", "ha-user", sug.suggestion_id
        ).status == "REJECTED"

    def test_persona_snapshot_pinned_per_run(self, tmp_path):
        """运行中发布新版不影响已开始的 Run。"""
        import json as _json

        store = _store_at(tmp_path)
        ctx = SimpleNamespace(
            application=SimpleNamespace(runtime_store=store),
            tenant_id="ha-tenant", user_id="ha-user",
        )
        first = ensure_persona_prompt(ctx)  # 快照在 Run 开始时定型
        assert "霄（Aelia）" in first
        store.publish_persona_version(
            "ha-tenant", "ha-user",
            _json.dumps({"name": "改名后", "address": "你", "personality": ""}),
            _json.dumps({"verbosity": "brief"}),
        )
        again = ensure_persona_prompt(ctx)
        assert again == first and "改名后" not in again

    def test_neptune_request_is_not_feedback(self):
        assert detect_expression_directive("以后把短视频放进 Neptune") is None
        assert detect_expression_directive("以后回答短一点")["patch"]["verbosity"] == "brief"

    def test_delegation_text_not_scanned(self, tmp_path, monkeypatch):
        """委派合成文本不产生建议。"""
        from types import SimpleNamespace

        from agent.runtime_store.view import DurableRuntimeStoreView
        from agent.service.contracts import GetPersonaRequest

        text = "以后给我短一点的回答"
        harness.setup_provider(monkeypatch, [
            (text, harness.intent(text, artifact=False)), (text, "完成"),
        ])

        async def scenario():
            service, store = harness.service_at(tmp_path)
            try:
                store.create_task_head("ha-tenant", "ha-session", "parent-task")
                store.initialize_run("ha-tenant", "ha-session", "parent-run",
                                     request_id="req-parent", task_id="parent-task")
                view = DurableRuntimeStoreView(
                    store, tenant_id="ha-tenant", session_id="ha-session", run_id="parent-run",
                    request_id="req-parent", writer_id="test-writer",
                )
                parent = SimpleNamespace(run_id="parent-run", user_id="ha-user", durable_store_view=view, workspace=None)
                assert "完成" in await service.spawn_subtask(parent, request_text=text)
                p = await service.get_persona(_req(GetPersonaRequest))
                assert p.suggestions == ()
            finally:
                await service.close()

        asyncio.run(scenario())

    def test_suggestion_write_failure_does_not_strand_run(
        self, tmp_path, monkeypatch
    ):
        """建议写入失败不影响 Run 接纳。"""
        from agent.service.contracts import StartRunRequest
        from agent.runtime_store.errors import DurableStoreError

        text = "以后给我短一点的回答"
        harness.setup_provider(monkeypatch, [
            (text, harness.intent(text, artifact=False)), (text, "完成"),
        ])

        async def scenario():
            service, store = harness.service_at(tmp_path)
            try:
                def boom(*_a, **_k):
                    raise DurableStoreError.__mro__[1]("injected")
                monkeypatch.setattr(
                    store, "create_persona_suggestion", boom
                )
                handle = await service.start_run(StartRunRequest(
                    tenant_id="ha-tenant", user_id="ha-user",
                    session_id="ha-session", request_id="req-resilient",
                    request_text=text,
                ))
                assert handle.run_id  # Run 照常接纳
            finally:
                await service.close()

        asyncio.run(scenario())


class TestSecondReview:
    def test_publish_syncs_draft_in_one_commit(self, tmp_path):
        """发布后草稿 base 指向新版本 —— 同一事务的可见合同。"""
        import json as _json

        store = _store_at(tmp_path)
        v = store.publish_persona_version(
            "ha-tenant", "ha-user",
            _json.dumps({"name": "霄"}), _json.dumps({"verbosity": "brief"}),
        )
        draft = store.get_persona_draft("ha-tenant", "ha-user")
        assert draft is not None
        assert draft.base_version_id == v.version_id
        assert _json.loads(draft.expression_json)["verbosity"] == "brief"

    def test_accept_merges_over_latest_publish(self, tmp_path):
        """合并以提交时的当前版本为基 —— 不是事务外读到的旧值。"""
        import json as _json

        store = _store_at(tmp_path)
        store.publish_persona_version(
            "ha-tenant", "ha-user",
            _json.dumps({"name": "霄1"}),
            _json.dumps({"verbosity": "standard", "emoji": "never"}),
        )
        # 建议挂着，然后用户又发布了一版改了名字和详略
        sug = store.create_persona_suggestion(
            "ha-tenant", "ha-user", '{"emoji":"rarely"}', '["emoji"]'
        )
        store.publish_persona_version(
            "ha-tenant", "ha-user",
            _json.dumps({"name": "霄2"}),
            _json.dumps({"verbosity": "detailed", "emoji": "never"}),
        )
        v = store.accept_persona_suggestion(
            "ha-tenant", "ha-user", sug.suggestion_id,
            fallback_core_json="{}", fallback_expression_json="{}",
        )
        merged_core = _json.loads(v.core_json)
        merged_expr = _json.loads(v.expression_json)
        # 合并基于最新发布（霄2/detailed），不是旧版 —— 只叠加 emoji
        assert merged_core["name"] == "霄2"
        assert merged_expr["verbosity"] == "detailed"
        assert merged_expr["emoji"] == "rarely"
        # 草稿同步到采纳结果
        draft = store.get_persona_draft("ha-tenant", "ha-user")
        assert draft.base_version_id == v.version_id

    def test_clause_scoped_detection(self):
        # 长期标记修饰的是「改用 Python」，简短要求属于「这次」—— 不算长期反馈
        assert detect_expression_directive(
            "以后我们改用 Python，这次请简短回答"
        ) is None
        # 同一子句内 标记+线索 → 才算
        hit = detect_expression_directive("以后回答都简短一点")
        assert hit["patch"]["verbosity"] == "brief"
        # 跨子句的明确长期表达要求仍然成立
        hit = detect_expression_directive("帮我记一下。以后别用表情")
        assert hit["patch"]["emoji"] == "never"

    def test_user_utterance_false_skips_scan(self, tmp_path, monkeypatch):
        """合同标记非用户原话 → 不扫描。"""
        from agent.service.contracts import GetPersonaRequest, StartRunRequest

        text = "以后给我短一点的回答"
        harness.setup_provider(monkeypatch, [
            (text, harness.intent(text, artifact=False)), (text, "完成"),
        ])

        async def scenario():
            service, _store = harness.service_at(tmp_path)
            try:
                request = _req(StartRunRequest, request_id="req-spliced", request_text=text, user_utterance=False)
                await service.start_run(request)
                p = await service.get_persona(_req(GetPersonaRequest))
                assert p.suggestions == ()
            finally:
                await service.close()

        asyncio.run(scenario())
