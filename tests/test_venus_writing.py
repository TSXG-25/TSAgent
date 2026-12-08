"""Venus two-layer writing style: resolution, admission merge, work record."""

import asyncio
from hashlib import sha256

import pytest

import tests.test_ha_r1_harness as harness
from agent.product_context import writing_request
from agent.runtime_store.sqlite import SqliteRuntimeStore
from agent.service.contracts import (
    EventStreamRequest,
    ReadArtifactRequest,
    RunLookupRequest,
    StartRunRequest,
    VenusStyleRequest,
    WorkspaceFileRequest,
    WritingSettings,
)
from agent.service.errors import AgentServiceError, ServiceErrorCode
from agent.service.venus import prepare_writing, resolve_writing_style


SCOPE = ("ha-tenant", "ha-user", "ha-session")


def _style_request(**overrides):
    return VenusStyleRequest.from_dict({
        "tenant_id": SCOPE[0],
        "user_id": SCOPE[1],
        "session_id": SCOPE[2],
        "request_id": "req-venus-style",
        **overrides,
    })


def _run_request(**overrides):
    return StartRunRequest.from_dict({
        "tenant_id": SCOPE[0],
        "user_id": SCOPE[1],
        "session_id": SCOPE[2],
        "request_id": "req-venus-run",
        "request_text": "写一篇产品介绍",
        "origin_planet": "venus",
        **overrides,
    })


def _lookup(run_id):
    return dict(tenant_id=SCOPE[0], user_id=SCOPE[1], session_id=SCOPE[2],
                request_id="req-lookup", run_id=run_id)


def _base(root, path):
    return WritingSettings(
        base_path=path,
        base_digest=sha256((root / path).read_bytes()).hexdigest(),
        workspace_root=str(root.resolve()),
    )


async def _finished_run(service, run_id):
    lookup = _lookup(run_id)
    async for _ in service.stream_events(EventStreamRequest.from_dict(lookup)):
        pass
    return await service.get_run(RunLookupRequest.from_dict(lookup))


class TestResolve:
    def test_project_beats_personal(self):
        assert resolve_writing_style("个人风格", "项目风格") == ("project", "项目风格")
        assert resolve_writing_style("个人风格", "  ") == ("personal", "个人风格")
        assert resolve_writing_style("  ", None) == ("", "")

    def test_prepare_records_style_and_sibling_output(self, tmp_path):
        (tmp_path / "style.md").write_text("项目风格文本", encoding="utf-8")
        (tmp_path / "spec.md").write_text("原文", encoding="utf-8")
        work = prepare_writing(_base(tmp_path, "spec.md"), "", tmp_path, "run-1")
        assert work.style_source == "project"
        assert work.style_text == "项目风格文本"
        assert work.base_path == "spec.md"
        assert work.output_path.startswith("spec-rev-")
        prompt = writing_request("写点什么", work)
        assert all(part in prompt for part in (work.style_text, work.base_path, work.output_path))

    def test_prepare_caps_recorded_style(self, tmp_path):
        work = prepare_writing(None, "x" * 9000, tmp_path, "run-1")
        assert len(work.style_text) == 8000


class TestStore:
    def test_round_trip_and_isolation(self, tmp_path):
        store = SqliteRuntimeStore.open(tmp_path / "runtime.sqlite")
        try:
            assert store.get_venus_style("ha-tenant", "ha-user") == ("", "")
            updated = store.save_venus_style("ha-tenant", "ha-user", "先结论后论证")
            assert store.get_venus_style("ha-tenant", "ha-user") == ("先结论后论证", updated)
            store.save_venus_style("ha-tenant", "other-user", "别人的风格")
            assert store.get_venus_style("ha-tenant", "ha-user")[0] == "先结论后论证"
            assert store.get_venus_style("ha-tenant", "other-user")[0] == "别人的风格"
        finally:
            store.close()


class TestService:
    def test_get_and_save_style(self, tmp_path):
        async def scenario():
            service, _store = harness.service_at(tmp_path)
            try:
                empty = await service.get_venus_style(_style_request(request_id="req-1"))
                assert empty.text == ""
                saved = await service.save_venus_style(
                    _style_request(request_id="req-2", text="冷静克制")
                )
                assert saved.text == "冷静克制" and saved.updated_at
                again = await service.get_venus_style(_style_request(request_id="req-3"))
                assert again.text == "冷静克制"
            finally:
                await service.close()

        asyncio.run(scenario())

    def test_venus_run_applies_project_style_after_intent(self, tmp_path, monkeypatch):
        (tmp_path / "style.md").write_text("项目：先结论后论证", encoding="utf-8")
        request = "写一篇产品介绍"
        harness.setup_provider(monkeypatch, [
            (request, harness.intent(request, resolved=request, domain="闲聊", action="chat")),
            ("项目：先结论后论证", "完成"),
        ])

        async def scenario():
            service, _ = harness.service_at(tmp_path)
            try:
                await service.save_venus_style(_style_request(text="个人：简短"))
                handle = await service.start_run(_run_request())
                snapshot = await _finished_run(service, handle.run_id)
                assert snapshot.status.value == "COMPLETED"
                assert snapshot.writing.style_source == "project"
                assert snapshot.writing.style_text == "项目：先结论后论证"
                assert snapshot.writing.workspace_root == str(tmp_path.resolve())
                assert snapshot.request_text == request
            finally:
                await service.close()

        asyncio.run(scenario())

    def test_personal_style_used_without_project_file(self, tmp_path, monkeypatch):
        request = "写一篇产品介绍"
        harness.setup_provider(monkeypatch, [
            (request, harness.intent(request, domain="闲聊", action="chat")),
            ("个人：简短", "完成"),
        ])

        async def scenario():
            service, _ = harness.service_at(tmp_path)
            try:
                await service.save_venus_style(_style_request(text="个人：简短"))
                handle = await service.start_run(_run_request())
                snapshot = await _finished_run(service, handle.run_id)
                assert snapshot.status.value == "COMPLETED"
                assert snapshot.writing.style_source == "personal"
            finally:
                await service.close()

        asyncio.run(scenario())

    def test_other_planet_runs_get_no_style(self, tmp_path, monkeypatch):
        harness.setup_provider(monkeypatch, [
            ("聊聊周末", harness.intent("聊聊周末", domain="闲聊", action="chat")),
            ("", "完成"),
        ])

        async def scenario():
            service, _store = harness.service_at(tmp_path)
            try:
                await service.save_venus_style(_style_request(request_id="req-s", text="个人：简短"))
                handle = await service.start_run(
                    _run_request(origin_planet="mars", request_id="req-mars",
                                 request_text="聊聊周末")
                )
                snapshot = await service.get_run(RunLookupRequest.from_dict({
                    "tenant_id": SCOPE[0], "user_id": SCOPE[1],
                    "session_id": SCOPE[2], "request_id": "req-lookup",
                    "run_id": handle.run_id,
                }))
                assert snapshot.writing is None
                assert "个人：简短" not in snapshot.request_text
            finally:
                await service.close()

        asyncio.run(scenario())

    def test_revision_cannot_write_base_and_publishes_only_new_version(self, tmp_path, monkeypatch):
        draft = tmp_path / "notes" / "draft.md"
        draft.parent.mkdir()
        draft.write_text("底稿原文", encoding="utf-8")
        (tmp_path / "style.md").write_text("STYLE-MARKER-VENUS", encoding="utf-8")
        run_id = "venus-revision"
        settings = _base(tmp_path, "notes/draft.md")
        work = prepare_writing(settings, "", tmp_path, run_id)
        description = "压缩一半篇幅"
        provider = harness.setup_provider(monkeypatch, [
            (description, harness.intent(description, resolved=description, domain="闲聊", action="chat")),
            ("STYLE-MARKER-VENUS", harness.call_tool("read_file", path=settings.base_path)),
            ("底稿原文", harness.call_tool("write_file", path=settings.base_path, content="非法覆盖")),
            ("EFFECT_SCOPE_VIOLATION", harness.call_tool("move_file", source=settings.base_path, destination=work.output_path)),
            ("UNKNOWN_TOOL", harness.call_tool("write_file", path=work.output_path, content="新版本")),
            (work.output_path, "已完成修订"),
        ])
        chat = provider.achat

        async def check_tool_catalog(messages, tools=None, **kwargs):
            names = {tool["function"]["name"] for tool in tools}
            assert {"read_file", "write_file"} <= names
            assert not names & {"shell", "run_python", "move_file", "edit_file", "browser_screenshot", "spawn_subtask"}
            return await chat(messages, tools=tools, **kwargs)

        monkeypatch.setattr(provider, "achat", check_tool_catalog)

        async def scenario():
            service, _ = harness.service_at(tmp_path)
            try:
                handle = await service.start_run(_run_request(
                    request_text=description, run_id=run_id, writing=settings.to_dict(),
                ))
                snapshot = await _finished_run(service, handle.run_id)
                assert snapshot.status.value == "COMPLETED", snapshot
                assert snapshot.writing == work
                assert draft.read_text(encoding="utf-8") == "底稿原文"
                assert (tmp_path / work.output_path).read_text(encoding="utf-8") == "新版本"
                artifacts = await service.list_artifacts(RunLookupRequest.from_dict(_lookup(run_id)))
                artifact, = artifacts
                wire = artifact.to_dict()
                assert wire["reference"] == f"artifact://{SCOPE[0]}/{run_id}/{artifact.artifact_id}"
                assert wire["workspace_path"] == work.output_path
                assert wire["verified"] is True
                body = await service.read_artifact(ReadArtifactRequest.from_dict({
                    **_lookup(run_id), "artifact_id": artifact.artifact_id,
                }))
                assert body.text == "新版本" and body.result == "ok" and not body.stale
                assert not provider.replies
            finally:
                await service.close()

            reopened, _ = harness.service_at(tmp_path)
            try:
                persisted = await reopened.get_run(RunLookupRequest.from_dict(_lookup(run_id)))
                assert persisted.writing == work
                assert persisted.artifacts[0].workspace_path == work.output_path
            finally:
                await reopened.close()

        asyncio.run(scenario())

    @pytest.mark.parametrize("redirected", [False, True])
    def test_existing_target_cannot_be_overwritten_or_counted_as_delivery(self, tmp_path, monkeypatch, redirected):
        (tmp_path / "draft.md").write_text("底稿原文", encoding="utf-8")
        run_id = "venus-existing-output"
        settings = _base(tmp_path, "draft.md")
        work = prepare_writing(settings, "", tmp_path, run_id)
        target = tmp_path / work.output_path
        alias_destination = tmp_path / "unrelated.md"
        if redirected:
            target.symlink_to(alias_destination)
        else:
            target.write_text("别人创建的文稿", encoding="utf-8")
        request = "压缩一半篇幅"
        harness.setup_provider(monkeypatch, [
            (request, harness.intent(request, resolved=request, domain="闲聊", action="chat")),
            (work.output_path, harness.call_tool("read_file", path=settings.base_path)),
            ("底稿原文", harness.call_tool("write_file", path=work.output_path, content="不能覆盖")),
            *[(work.output_path, "生成失败")] * 3,
        ])

        async def scenario():
            service, _ = harness.service_at(tmp_path)
            try:
                handle = await service.start_run(_run_request(
                    request_text=request, run_id=run_id, writing=settings.to_dict(),
                ))
                snapshot = await _finished_run(service, handle.run_id)
                assert snapshot.status.value == "FAILED_TERMINAL", snapshot
                assert snapshot.failure_summary.code == "EXECUTION_EVIDENCE_MISSING"
                assert not snapshot.artifacts
                if redirected:
                    assert target.is_symlink() and not alias_destination.exists()
                else:
                    assert target.read_text(encoding="utf-8") == "别人创建的文稿"
            finally:
                await service.close()

        asyncio.run(scenario())

    def test_revision_requires_current_document_at_admission(self, tmp_path):
        draft = tmp_path / "draft.md"
        draft.write_text("原文", encoding="utf-8")
        settings = _base(tmp_path, "draft.md").to_dict()
        draft.write_text("被别人更新的原文", encoding="utf-8")

        async def scenario():
            service, store = harness.service_at(tmp_path)
            try:
                for payload, code in [
                    (settings, ServiceErrorCode.STALE_DOCUMENT),
                    ({**settings, "workspace_root": str(tmp_path / "different")}, ServiceErrorCode.WORKSPACE_CHANGED),
                    ({"base_path": "draft.md"}, ServiceErrorCode.INVALID_REQUEST),
                ]:
                    with pytest.raises(AgentServiceError) as exc:
                        await service.start_run(_run_request(writing=payload))
                    assert exc.value.code == code
                assert not store.list_run_heads(SCOPE[0], SCOPE[2])
            finally:
                await service.close()

        asyncio.run(scenario())

    def test_style_creation_refuses_an_existing_document(self, tmp_path):
        path = tmp_path / "style.md"
        request = WorkspaceFileRequest(*SCOPE, "req-style", "style.md",
                                       content="本机草稿", workspace_root=str(tmp_path), create_only=True)

        async def scenario():
            service, _ = harness.service_at(tmp_path)
            try:
                with pytest.raises(AgentServiceError) as missing:
                    await service.read_workspace_file(request)
                assert missing.value.code == ServiceErrorCode.DOCUMENT_NOT_FOUND
                path.write_text("别处刚创建", encoding="utf-8")
                with pytest.raises(AgentServiceError) as conflict:
                    await service.write_workspace_file(request)
                assert conflict.value.code == ServiceErrorCode.STALE_DOCUMENT
                assert path.read_text(encoding="utf-8") == "别处刚创建"
            finally:
                await service.close()

        asyncio.run(scenario())

    def test_writing_field_rejected_off_venus(self):
        with pytest.raises(ValueError, match="originate in Venus"):
            _run_request(origin_planet="mars", writing={"base_path": "x.md"})
