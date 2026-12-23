import asyncio
import base64
from io import BytesIO
from types import SimpleNamespace

from mcp.types import ImageContent, TextContent
from PIL import Image
import pytest

from agent.desktop import Desktop, pointer_program
from agent.llm import _to_openai_messages, _OllamaHTTPProvider
from agent.mcp.client import mcp_session
from agent.services.workspace_service import WorkspaceService
from scripts.counter_smoke import step
from tests.test_mcp_client import STDIO_SPEC, _FakeSession, _patch_transport


def test_real_image_blocks_and_execution(monkeypatch, tmp_path):
    async def run():
        buf = BytesIO()
        Image.new("RGB", (3, 4), "red").save(buf, format="PNG")
        data = base64.b64encode(buf.getvalue()).decode()
        blocks = [TextContent(type="text", text="AX"),
                  ImageContent(type="image", data=data, mimeType="image/png")]
        session = _FakeSession(("cua_run_code",), [SimpleNamespace(content=blocks, isError=False)])
        _patch_transport(monkeypatch, session)
        monkeypatch.setattr("agent.mcp.client.shutil.which", lambda _: "/usr/bin/fake")
        ctx = SimpleNamespace(workspace=WorkspaceService.scoped(tmp_path), cancellation_view=None)
        desktop = Desktop(ctx, "test")
        async with mcp_session(STDIO_SPEC, content_blocks=True) as call:
            desktop.call = call
            await step(ctx, desktop, "desktop.observe", path="test.png")
        assert (tmp_path/"test.png").read_bytes() == buf.getvalue()
        assert desktop.ax == "AX"
        ctx.workspace.close()
        message = [{"role":"user", "content":[{"type":"text","text":"what?"},
                   {"type":"image_url", "image_url":{"url":"data:image/png;base64," + data}}]}]
        assert _to_openai_messages(message) == message
        assert _OllamaHTTPProvider._chat_messages(message) == [
            {"role":"user", "content":"what?", "images":[data]}]
    asyncio.run(run())


def test_no_arbitrary_program_or_input_after_takeover():
    with pytest.raises(ValueError):
        pointer_program("desktop.click", {"x":"0];await cua.listApps()", "y":0})
    with pytest.raises(ValueError):
        pointer_program("cua_run_code", {"x":1,"y":2})
    async def run():
        calls = []
        async def call(name, args):
            calls.append(name)
        d = Desktop(None, "test")
        d.call = call
        await d.stop()
        with pytest.raises(asyncio.CancelledError):
            await d.execute("desktop.click", {}, None)
        assert calls == ["cua_reset"]
    asyncio.run(run())


def test_elicitation_restricted_to_requested_app_and_session():
    async def run():
        d = Desktop(None, "AeliaCounter")
        def request(name):
            return SimpleNamespace(
                message=f"Allow computer use to launch if needed, read, capture, and control {name}?",
                requestedSchema={"properties":{"decision":{"enum":["Allow for this session","Always allow"]}}})
        assert (await d.elicit(None, request("Other"))).action == "decline"
        result = await d.elicit(None, request("AeliaCounter"))
        assert result.content == {"decision":"Allow for this session"}
        permanent = request("AeliaCounter")
        permanent.requestedSchema["properties"]["decision"]["enum"] = ["Always allow"]
        assert (await d.elicit(None, permanent)).action == "decline"
    asyncio.run(run())


def test_counter_interruption_finalizes_run(tmp_path, monkeypatch):
    from scripts.counter_smoke import CounterSmoke
    from agent.runtime_store import SqliteRuntimeStore
    from agent.service import AgentService, StartRunRequest
    from agent.service.context_factory import ServiceContextFactory
    from agent.interruption import CancelRunRequest

    async def scenario():
        ready = asyncio.Event()
        async def pending(ctx, view):
            ready.set()
            await ctx.delegation.request_approval(ctx, approval_id=f"{ctx.run_id}:pending",
                                                  action="desktop.click", risk_level="R2")
        smoke = CounterSmoke()
        monkeypatch.setattr(smoke, "verify_counter", pending)
        store = SqliteRuntimeStore.open(tmp_path / "rt.sqlite")
        service = AgentService(runtime_store=store, launcher=smoke,
                               context_factory=ServiceContextFactory(store, workspace_root=tmp_path))
        ids = dict(tenant_id="demo", user_id="operator", session_id="counter")
        try:
            run = await service.start_run(StartRunRequest(**ids, request_id="start", request_text="counter"))
            await asyncio.wait_for(ready.wait(), 5)
            await service.cancel_run(CancelRunRequest(**ids, run_id=run.run_id,
                                                      request_id="takeover", requested_by="operator"))
            await asyncio.wait_for(asyncio.shield(smoke.worker), 3)
            assert store.get_approval("demo", run.run_id, f"{run.run_id}:pending").status == "EXPIRED"
            assert not store.list_approvals("demo", "counter", status="PENDING")
            assert store.read_run_snapshot("demo", run.run_id, session_id="counter").head.run_status == "CANCELLED"
        finally:
            await service.close()
    asyncio.run(scenario())


@pytest.mark.parametrize("mode", ["done", "scroll", "stale", "blocked", "cancel"])
def test_mercury_desktop_loop(tmp_path, monkeypatch, mode):
    from contextlib import asynccontextmanager
    from agent.service import StartRunRequest
    from tests.test_ha_r1_harness import service_at, setup_provider

    def frame(color):
        buf = BytesIO()
        Image.new("RGB", (640, 480), color).save(buf, format="PNG")
        return ImageContent(type="image", mimeType="image/png",
                            data=base64.b64encode(buf.getvalue()).decode())

    clicks, images = [], []
    provider = setup_provider(monkeypatch, [])

    @asynccontextmanager
    async def session(spec, *, elicitation_callback, content_blocks):
        async def call(name, args):
            if name in ("cua_get_api_reference", "cua_reset"):
                return []
            assert name == "cua_run_code"
            code = args["code"]
            if "cua.getApp(" in code:
                assert 'cua.getApp("test.app")' in code
                decision = await elicitation_callback(None, SimpleNamespace(
                    message="Allow computer use to launch if needed, read, capture, and control Demo?",
                    requestedSchema={"properties":{"decision":{"enum":["Allow for this session"]}}}))
                assert decision.action == "accept"
                return [TextContent(type="text", text='{"windowId":1,"title":"Preview"}')]
            if "const candidates =" in code:
                return [TextContent(type="text", text='{"windowId":1,"title":"Preview"}')]
            if "getScreenshot" in code:
                changed = mode == "stale" and "Recheck" in args["description"]
                return [frame("blue" if clicks or changed else "red")]
            if "win.click" in code or "win.scroll" in code:
                clicks.append(code)
                return [TextContent(type="text", text='{"dispatched":true}')]
            return [TextContent(type="text", text='{"sessionLocked":false,"systemInput":false,"permissions":{"accessibility":true,"screenRecording":true}}')]
        # Real MCP ClientSession and stdio transports nest AnyIO task groups.
        import anyio
        async with anyio.create_task_group(), anyio.create_task_group():
            yield call

    async def vision(raw, mime, prompt):
        assert mime == "image/png" and "点击一次" in prompt
        images.append(raw)
        if mode == "cancel":
            await asyncio.Event().wait()
        if mode == "scroll":
            if len(images) == 1:
                return {"action":"scroll", "x":123, "y":456, "lines":2, "summary":"red"}, {}
            return {"action":"done", "summary":"blue"}, {}
        if len(images) == 1:
            return {"action":"click", "x":123, "y":456, "summary":"red"}, {}
        return {"action":"blocked" if mode=="stale" else mode, "summary":"blue"}, {}

    monkeypatch.setattr("agent.desktop.mcp_session", session)
    monkeypatch.setattr("agent.loop.desktop.local_vision", vision)

    async def scenario():
        service, store = service_at(tmp_path)
        ids = dict(tenant_id="t", session_id="s", user_id="u")
        try:
            from agent.service.errors import AgentServiceError
            request = StartRunRequest(
                **ids, request_id="test", request_text="点击一次", origin_planet="mercury",
                metadata={"desktop":{"app_name":"Demo","bundle_id":"test.app","title":"Preview"}},
            )
            monkeypatch.delenv("TSAGENT_QWEN_PORT", raising=False)
            with pytest.raises(AgentServiceError, match="TSAGENT_QWEN_PORT"):
                await service.start_run(request)
            monkeypatch.setenv("TSAGENT_QWEN_PORT", "18085")
            run = await service.start_run(request)
            async with asyncio.timeout(20):
                while True:
                    head = store.get_run_head("t", run.run_id)
                    if head.run_status not in ("CREATED", "RUNNING", "WAITING_USER", "CANCELLING"):
                        break
                    assert head.run_status != "WAITING_USER"
                    if mode == "cancel" and images and head.run_status == "RUNNING":
                        from agent.interruption import CancelRunRequest
                        await service.cancel_run(CancelRunRequest(
                            **ids, run_id=run.run_id, request_id="stop", requested_by="u",
                        ))
                    await asyncio.sleep(.03)
            result = store.read_run_snapshot("t", run.run_id)
            assert not store.list_approvals("t", "s")
            assert not provider.calls, provider.calls
            assert (head.run_status == "COMPLETED") == (mode in ("done", "scroll")), result.output
            if mode == "cancel":
                assert head.run_status == "CANCELLED"
                assert not store.list_approvals("t", "s", status="PENDING")
            if mode in ("stale", "cancel"):
                assert not clicks and len(images) == (2 if mode == "stale" else 1)
            else:
                expected = "win.scroll({x:123,y:456,deltaLinesX:0,deltaLinesY:2" if mode == "scroll" else "win.click([123,456]"
                assert len(clicks) == 1 and expected in clicks[0]
                assert len(images) == 2 and images[0] != images[1]
                assert len(result.artifacts) == 2
        finally:
            await service.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("case", ["new", "resume", "reopen", "wrong-app", "duplicate"])
def test_trial_targets_process_before_selecting_window(case):
    import json
    import subprocess

    # Run the emitted JS against two Chrome processes. Bundle-only getApp always fails.
    programs = []
    async def call(name, args):
        if name == "cua_get_api_reference":
            return []
        programs.append(args["code"])
        body = """
const inspect = s => console.log(s);
const windows = [{windowId:"test-window",title:"Trial"}];
if (mode === "duplicate") windows.push(...windows);
const cua = {
  getCapabilities:async()=>({sessionLocked:false,systemInput:false,permissions:{accessibility:true,screenRecording:true}}),
  listApps:async()=>[{id:"com.google.Chrome",pid:111},{id:mode==="wrong-app"?"other":"com.google.Chrome",pid:222}],
  getApp:async sel=>{
    if(sel!=="222")throw Error("AMBIGUOUS_APP");
    return {getWindows:async()=>mode==="reopen"&&!reopened?[]:windows,
            getWindow:async id=>{if(id!=="test-window")throw Error("bad window")}};
  }
};
"""
        script = ("const mode=" + json.dumps(case) + "; let reopened=false;" + body +
                  "(async()=>{" + ";\n".join(programs) + "})()")
        result = subprocess.run(["node", "-e",script], capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(result.stderr)
        return [TextContent(type="text",text=result.stdout.splitlines()[-1])]

    async def reopen():
        programs.append("reopened=true")

    d = Desktop(SimpleNamespace(cancellation_view=None),"Google Chrome")
    d.call = call
    task = d.select("com.google.Chrome", "Trial", pid=222, reopen=reopen if case in ("resume","reopen") else None)
    if case == "wrong-app":
        with pytest.raises(PermissionError, match="TRIAL_PID_MISMATCH"):
            asyncio.run(task)
        assert not any("getApp(" in p for p in programs)
    elif case == "duplicate":
        with pytest.raises(RuntimeError, match="TRIAL_WINDOW_NOT_UNIQUE"):
            asyncio.run(task)
    else:
        asyncio.run(task)
        assert d.window["windowId"] == "test-window"
        assert ("reopened=true" in programs) == (case == "reopen")


def test_native_pixels_and_accessibility_click():
    assert pointer_program("desktop.click",{"x":1120,"y":613}) == "win.click([1120,613])"
    assert pointer_program("desktop.click",{"element_id":"e42"}) == 'win.click("e42")'
    assert "relative" not in pointer_program("desktop.scroll",{"x":1120,"y":613,"lines":1})

    async def run():
        desktop = Desktop(None,"demo")
        desktop.digest = "observed"
        frame = BytesIO()
        Image.new("RGB",(1280,800)).save(frame,"PNG")
        desktop.frame = frame.getvalue()
        with pytest.raises(ValueError,match="outside"):
            await desktop.execute("desktop.click",{"observation":"observed","x":1280,"y":0},None)
        with pytest.raises(ValueError,match="element"):
            await desktop.execute("desktop.click",{"observation":"observed","element_id":"e42"},None)
    asyncio.run(run())
