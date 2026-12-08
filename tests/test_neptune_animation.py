"""Neptune admission, render inputs and durable work projection."""

import asyncio
import shlex
from dataclasses import replace

import pytest

import tests.test_ha_r1_harness as harness
from agent.service.animation import prepare_animation
from agent.service.contracts import (
    AnimationSettings,
    EventStreamRequest,
    ReadArtifactRequest,
    RunLookupRequest,
    StartRunRequest,
)
from agent.service.errors import AgentServiceError


IDENTITY = {"tenant_id": "ha-tenant", "user_id": "ha-user", "session_id": "ha-session"}


@pytest.mark.parametrize("delivers_video", [True, False])
def test_neptune_run_checks_artifacts_and_preserves_work_after_reopen(tmp_path, monkeypatch, delivers_video):
    monkeypatch.setattr("agent.service.animation.missing_render_dependencies", lambda: [])
    description = "做一段雨滴主题动画"
    request = StartRunRequest(
        **IDENTITY, request_id="create-animation", run_id="neptune-test",
        request_text=description, origin_planet="neptune",
        animation=AnimationSettings("A1", 12, 1920, 1080),
    )
    work, prompt = prepare_animation(request.animation, description, request.run_id, tmp_path)
    assert description in prompt and "A1 字雨" in prompt
    if delivers_video:
        command = next(line for line in prompt.splitlines() if "render_video.py" in line)

        def render_stub(cmd, workspace_root, timeout):
            assert workspace_root == str(tmp_path)
            assert timeout == 180
            assert shlex.split(cmd)[-9:] == [
                work.source_path, "--output", work.video_path, "--duration", "12",
                "--width", "1920", "--height", "1080",
            ]
            assert (tmp_path / work.source_path).read_text() == "<script>window.renderAt=t=>t</script>"
            (tmp_path / work.video_path).write_bytes(b"mp4-transport-fixture")
            return "render done"

        monkeypatch.setattr("tools.shell.shell_in_workspace", render_stub)
        harness.setup_provider(monkeypatch, [
            (work.video_path, harness.intent(
                description, resolved=description, artifact=True,
                outcomes=["FILE_MUTATION", "COMMAND_EXECUTION"],
                deliveries=[
                    {"id": "source", "kind": "file", "quantity": 1, "target": work.source_path, "acceptance_criteria": []},
                    {"id": "video", "kind": "file", "quantity": 1, "target": work.video_path, "acceptance_criteria": []},
                ],
            )),
            (description, harness.call_tool("write_file", path=work.source_path, content="<script>window.renderAt=t=>t</script>")),
            (description, harness.call_tool("shell", cmd=command, output_paths=[work.video_path], timeout=180)),
            (description, "成品与源码已保存"),
        ])
    else:
        harness.setup_provider(monkeypatch, [
            (work.video_path, harness.intent(description, domain="闲聊", action="chat")),
            (description, "完成了"),
        ])

    async def scenario():
        service, _ = harness.service_at(tmp_path)
        lookup = {**IDENTITY, "run_id": request.run_id, "request_id": "read-animation"}
        try:
            handle = await service.start_run(request)
            assert handle.run_id == request.run_id
            async for _ in service.stream_events(EventStreamRequest(**lookup)):
                pass
        finally:
            await service.close()

        service, _ = harness.service_at(tmp_path)
        try:
            run = await service.get_run(RunLookupRequest(**lookup))
            assert replace(run.animation, source_artifact_id="", video_artifact_id="") == work
            assert run.origin_planet == "neptune" and run.request_text == description
            if not delivers_video:
                assert run.status.value == "FAILED_TERMINAL", run
                assert run.failure_summary.code == "ANIMATION_OUTPUT_MISSING"
                return
            assert run.status.value == "COMPLETED", run
            by_id = {item.artifact_id: item for item in run.artifacts if item.verified}
            assert by_id[run.animation.source_artifact_id].display_name == "animation.html"
            movie = by_id[run.animation.video_artifact_id]
            assert movie.display_name == "animation.mp4"
            assert movie.reference.startswith("artifact://")
            preview = await service.read_artifact_preview(ReadArtifactRequest(**lookup, artifact_id=movie.artifact_id))
            assert preview.result == "ok" and preview.mime == "video/mp4"
        finally:
            await service.close()

    asyncio.run(scenario())


def test_neptune_rejects_missing_renderer_before_reservation(tmp_path, monkeypatch):
    monkeypatch.setattr("agent.service.animation.missing_render_dependencies", lambda: ["ffmpeg"])

    async def scenario():
        service, store = harness.service_at(tmp_path)
        try:
            with pytest.raises(AgentServiceError, match="missing animation render dependencies: ffmpeg"):
                await service.start_run(StartRunRequest(
                    **IDENTITY, request_id="missing-renderer", origin_planet="neptune",
                    request_text="字幕动画", animation=AnimationSettings("A1", 12, 1920, 1080),
                ))
            assert not store.list_run_heads_tenant(IDENTITY["tenant_id"])
        finally:
            await service.close()

    asyncio.run(scenario())
