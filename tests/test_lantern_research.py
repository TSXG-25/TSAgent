import asyncio
import io
import json
from contextlib import asynccontextmanager

import pytest
from PIL import Image
from pydantic import ValidationError

from agent import project_research as pr, visual_browser as vb
from agent.visual_review import sha256_bytes as digest
from evals.aelia.lantern import research as mini


@pytest.fixture
def batch(tmp_path, monkeypatch):
    plan = tmp_path / "brief.json"
    tasks = [dict(query=f"game shop {i}", purpose=f"关注点{i}", accept="价格", reject="封面") for i in range(4)]
    plan.write_text(json.dumps(dict(plan=dict(tasks=tasks), topic="game shop",
                    receipt=dict(model="deepseek-flash", stage="flash_research", finish_reason="stop"))))
    starts = []

    class Window:
        clicked = False
        digest = None
        window = {"windowId": 100}

        async def _window_call(self, code, description):
            if "app.paste(" in code:
                self.clicked = False
                starts.append(json.loads(code.split("app.paste(")[1][:-1]))

        async def execute(self, action, args, ws):
            if action == "desktop.click":
                self.clicked = True
                return
            assert action == "desktop.observe"
            buf = io.BytesIO()
            Image.new("RGB", (140, 90), "red" if self.clicked else (0, len(starts), 200)).save(buf, "PNG")
            self.frame = buf.getvalue()
            self.digest = digest(self.frame)
            ws.write_bytes(args["path"], self.frame)

    @asynccontextmanager
    async def session(*args, **kwargs):
        yield Window()

    async def preflight():
        return {"ok": True}

    async def pick(raw, mime, prompt, **kw):
        assert "关注点" in prompt and "价格" in prompt
        return dict(action="preview", x=500, y=500, reason="price"), {}

    async def no_wait(*args):
        pass

    monkeypatch.setattr(mini, "check_vision", preflight)
    monkeypatch.setattr(vb.asyncio, "sleep", no_wait)
    monkeypatch.setattr(vb, "chrome_session", session)
    monkeypatch.setattr(vb, "local_vision", pick)
    return plan, starts, tmp_path / "results"


def answer():
    return dict(enlarged=True, relevance="同类界面", scene="商店", observation="价格",
                decision="借鉴", reason="可读", check="可见"), {}


def test_resume_after_interrupt_before_review(batch, monkeypatch):
    plan, starts, out = batch
    calls = []
    async def review(raw, mime, prompt, **kw):
        calls.append(prompt)
        if len(calls) == 2:
            raise asyncio.CancelledError()
        return answer()
    monkeypatch.setattr(pr, "local_vision", review)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(mini.main(plan.parent, plan))
    assert len(starts) == 2
    assert (out/"search-0/result.json").is_file()
    assert (out/"search-1/preview.png").is_file()
    assert asyncio.run(mini.main(plan.parent, plan))
    assert len(calls) == 5 and calls[1] == calls[2]
    assert starts == [vb.image_search_url(f"game shop {i}") for i in range(4)]
    assert asyncio.run(mini.main(plan.parent, plan))
    assert len(calls) == 5 and len(starts) == 4
    plan.write_bytes(plan.read_bytes()+b" ")
    with pytest.raises(ValueError, match="Brief changed"):
        asyncio.run(mini.main(plan.parent, plan))


def test_failed_turn_does_not_discard_other_jobs(batch, monkeypatch):
    plan, starts, out = batch
    calls = []
    async def review(raw, mime, prompt, **kw):
        calls.append(prompt)
        if len(calls) == 1:
            raise ExceptionGroup("MCP", [ValueError("review response incomplete: length (limit=1024)")])
        return answer()
    monkeypatch.setattr(pr, "local_vision", review)
    assert not asyncio.run(mini.main(plan.parent, plan))
    result = json.loads((out/"references.json").read_text())
    assert result["statuses"] == ["failed", "reviewed", "reviewed", "reviewed"]
    assert "length" in result["notes"][0]
    assert asyncio.run(mini.main(plan.parent, plan))
    assert len(starts) == 4 and len(calls) == 5


def test_blocked_stops_and_no_preview_never_passes(batch, monkeypatch):
    plan, starts, out = batch
    async def pick(*args, **kw):
        return dict(action="blocked" if len(starts)==1 else "skip", x=0, y=0, reason="test"), {}
    monkeypatch.setattr(vb, "local_vision", pick)
    assert not asyncio.run(mini.main(plan.parent, plan))
    assert len(starts) == 1 and (out/"search-0/grid.png").is_file()
    assert json.loads((out/"references.json").read_text())["state"] == "blocked"
    assert not asyncio.run(mini.main(plan.parent, plan))
    assert len(starts) == 5
    assert json.loads((out/"references.json").read_text())["coverage"] == "none"


def test_stop_and_defective_brief_prevent_dispatch(batch):
    plan, starts, out = batch
    out.mkdir()
    (out/"STOP").touch()
    with pytest.raises(InterruptedError):
        asyncio.run(mini.main(plan.parent, plan))
    data = json.loads(plan.read_text())
    # A one-line URL is a valid search term. It cannot replace an existing checkpoint's input.
    data["plan"]["tasks"][0]["query"] = "https://example.com"
    plan.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="Brief changed"):
        asyncio.run(mini.main(plan.parent, plan))
    for query in ["game shop 1", "many\nlines", ""]:
        data["plan"]["tasks"][0]["query"] = query
        plan.write_text(json.dumps(data))
        with pytest.raises(ValidationError):
            asyncio.run(mini.main(plan.parent, plan))
    assert not starts


def test_altered_reviewed_evidence_never_passes_on_resume(batch, monkeypatch):
    plan, starts, out = batch

    async def review(*args, **kwargs):
        return answer()

    monkeypatch.setattr(pr, "local_vision", review)
    assert asyncio.run(mini.main(plan.parent, plan))
    (out/"search-0/preview.png").write_bytes(b"replaced")
    with pytest.raises(ValueError, match="digest mismatch"):
        asyncio.run(mini.main(plan.parent, plan))
    assert len(starts) == 4
    assert json.loads((out/"references.json").read_text())["state"] != "complete"


def test_packaged_brief_uses_only_local_vision(batch, monkeypatch):
    """Optional delivery check uses the actual sent brief against offline desktop fixtures."""
    import os
    import httpx
    from pathlib import Path
    from agent.desktop import local_vision
    from evals.aelia.lantern.run import check_vision

    plan, starts, out = batch
    if "AELIA_TEST_BRIEF" in os.environ:
        plan = Path(os.environ["AELIA_TEST_BRIEF"])
    resumed = "AELIA_TEST_CHECKPOINT" in os.environ
    if resumed:
        import shutil
        shutil.copytree(os.environ["AELIA_TEST_CHECKPOINT"], out)
        assert json.loads((out/"search-0/result.json").read_text())["status"] == "blocked"
    tasks = json.loads(plan.read_text())["plan"]["tasks"]
    monkeypatch.setenv("TSAGENT_QWEN_PORT", "18084")
    monkeypatch.setattr(mini, "check_vision", check_vision)
    monkeypatch.setattr(pr, "local_vision", local_vision)
    monkeypatch.setattr(vb, "local_vision", local_vision)
    calls = []

    async def props(self, url):
        assert url == "http://127.0.0.1:18084/props"
        return httpx.Response(200, request=httpx.Request("GET",url),
                              json={"modalities":{"vision":True},"model_path":"Qwen4-35B"})

    async def post(self, url, *, json):
        from json import dumps
        assert url == "http://127.0.0.1:18084/v1/chat/completions"
        assert json["chat_template_kwargs"]["enable_thinking"]
        text, picture = json["messages"][0]["content"]
        assert picture["type"] == "image_url"
        offset = len(calls) + int(resumed)
        if not offset:
            value = dict(color="blue")
        else:
            task = tasks[(offset-1)//2]
            assert all(task[k] in text["text"] for k in ("purpose","accept","reject"))
            value = (dict(action="preview", x=500, y=500, reason="test") if offset%2 else answer()[0])
        calls.append(url)
        return httpx.Response(200, request=httpx.Request("POST", url), json=dict(
            model=json["model"], choices=[dict(finish_reason="stop", message=dict(content=dumps(value)))]))

    monkeypatch.setattr(httpx.AsyncClient, "get", props)
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    for _ in range(2):
        assert asyncio.run(mini.main(out.parent, plan))
    assert starts == [vb.image_search_url(task["query"]) for task in tasks]
    assert len(calls) == 9 - int(resumed)


@pytest.mark.parametrize("existing", [None, 41])
def test_chrome_live_window_programs(monkeypatch, existing):
    """Run the actual DSH JS in order. Titles and sizes change after navigation."""
    import subprocess
    from types import SimpleNamespace
    from agent.desktop import Desktop
    from mcp.types import TextContent

    d = Desktop(SimpleNamespace(cancellation_view=None), "Google Chrome")
    programs = []
    js = r"""
const state = [{windowId:"40",title:"A",isOnScreen:true,bounds:{width:800,height:600}}, {windowId:"41",title:"B",isOnScreen:true,bounds:{width:800,height:600}}]
let active, pasted=""
const events = []
const inspect = text => console.log(text)
const appMock = {
 getWindows:async()=>state,
 getWindow:async id=>{
   if (!state.some(w=>w.windowId===id)) throw Error("No such window")
   return {show:async()=>{active=id}, click:async xy=>({dispatched:true})}
 },
 pressKey:async (chord,modifiers=[])=>{
   if (chord==="l" && !modifiers.includes("command")) throw Error("missing modifier")
   if (chord==="n") state.push({windowId:"99",title:"menu",isOnScreen:true,bounds:{width:110,height:48}},
     {windowId:"100",title:"hidden",isOnScreen:false,bounds:{width:800,height:600}})
   if (chord==="n" && modifiers.includes("command")) state.push({windowId:"42",title:"New Tab",isOnScreen:true,bounds:{width:800,height:600}})
   if (chord==="enter") state.find(w=>w.windowId===active).title=pasted
   events.push([active,chord])
 },
 paste:async text=>{pasted=text;events.push([active,text])}
}
const cua = {
 getApp:async selector=>{if(selector!=="com.google.Chrome")throw Error("wrong app");return appMock},
 getCapabilities:async()=>({sessionLocked:false,systemInput:false,permissions:{accessibility:true,screenRecording:true}})
}
"""
    async def call(name, args):
        if name == "cua_get_api_reference":
            return []
        programs.append(args["code"])
        script = js + ";\n(async()=>{" + ";\n".join(programs) + "})()"
        output = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
        return [TextContent(type="text",text=output.stdout.splitlines()[-1])]

    @asynccontextmanager
    async def session(ctx, **kwargs):
        assert kwargs["title"] is None
        d.call = call
        await d.select(kwargs["bundle_id"], None)
        yield d

    async def no_wait(*args):
        pass

    async def scenario():
        async with vb.chrome_session(existing) as desktop:
            target = existing or 42
            assert desktop.window["windowId"] == str(target)
            url = vb.image_search_url("Hades shop currency display")
            await vb.navigate(desktop, url, {})
            result = await desktop._window_call("inspect(JSON.stringify(events))", "check")
            events = json.loads(result[0].text)
            assert events[-3:] == [[str(target),"l"], [str(target),url], [str(target),"enter"]]
            assert len(events)==(4 if existing is None else 3)
            d.digest = "old"
            await desktop.switch_window(40)
            assert not d.digest and d.window["windowId"] == "40"
            with pytest.raises(PermissionError):
                await d.execute("desktop.click", {"x":1,"y":2,"observation":"old"}, None)

    monkeypatch.setattr(vb, "desktop_session", session)
    monkeypatch.setattr(vb.asyncio, "sleep", no_wait)
    asyncio.run(scenario())


def test_unchanged_window_never_becomes_a_new_result(monkeypatch, tmp_path):
    from types import SimpleNamespace
    calls = []
    async def observe(action, args, ws):
        calls.append(action)

    async def no_wait(*args):
        pass

    monkeypatch.setattr(vb.asyncio, "sleep", no_wait)
    desktop = SimpleNamespace(digest="previous", execute=observe)
    with pytest.raises(RuntimeError, match="unchanged"):
        asyncio.run(vb.browse(desktop, None, "new", dict(frames={},picks=[]), tmp_path))
    assert calls == ["desktop.observe"] * 2


def test_loading_then_grid(batch, monkeypatch):
    plan, starts, out = batch
    picks = iter(["wait","preview","skip","skip","skip"])

    async def pick(*args, **kwargs):
        return dict(action=next(picks), x=500, y=500, reason="loading"), {}

    async def review(*args, **kwargs):
        return answer()

    monkeypatch.setattr(vb, "local_vision", pick)
    monkeypatch.setattr(pr, "local_vision", review)
    assert asyncio.run(mini.main(plan.parent, plan))
    assert len(starts) == 4
    actions = json.loads((out/"search-0/actions.json").read_text())
    assert [p["action"] for p in actions["picks"]] == ["wait","preview"]
