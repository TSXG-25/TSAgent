import asyncio
import json
import sqlite3
from types import SimpleNamespace

import httpx
from PIL import Image
import pytest

from agent import flash_budget, project_cloud, project_planning, visual_review
from agent.project_decision import Decision, DecisionInput, Finding, decide
from agent.service.contracts import StartRunRequest, StartWorkItemRequest
from evals.aelia.lantern.replay import cases, replay


@pytest.mark.parametrize("checks,budget,tries,expected", [
    ({"a":"failed"}, True, 1, "rework"),
    ({"a":"failed"}, False, 1, "pause"),
    ({"a":"failed"}, True, 0, "pause"),
    ({}, True, 1, "investigate"),
    ({"a":"passed"}, True, 1, "deliver"),
])
def test_only_host_decides_unambiguous_steps(checks, budget, tries, expected):
    ctx = DecisionInput(goal="task", phase="verification", criteria={"a":"test"}, evidence={"run":"log"},
                        checks=checks, retries_left=tries, budget_available=budget)
    record = asyncio.run(decide(ctx, "unused"))
    assert record["receipt"] is None and record["decision"]["action"] == expected


def test_documented_exception_and_advisory_boundary():
    ctx = cases()["shop"]
    advisory = Finding(detail="polish", criterion="", risk="none", evidence="R1")
    ctx.findings = [advisory] * 10
    assert ctx.options() == ["prototype"]
    ctx.findings[0] = advisory.model_copy(update={"risk":"security"})
    assert ctx.options() == ["pause"]
    with pytest.raises(ValueError, match="Finding requires"):
        DecisionInput.model_validate({**ctx.model_dump(), "findings":[dict(
            detail="vague", criterion="", risk="data_loss", evidence="made-up")]})


def test_cannot_expand_actions_or_invent_ids():
    ctx = cases()["shop"]
    answer = Decision(action="deliver", reason="x", evidence_refs=["R1"], acceptance_ids=["scope"], next_check="y")
    with pytest.raises(ValueError, match="outside"):
        answer.record(ctx)
    with pytest.raises(ValueError, match="unknown"):
        answer.model_copy(update=dict(action="prototype", evidence_refs=["other"])).record(ctx)


def test_role_consent_is_explicit_and_scoped():
    spec = dict(task_id="x", public_topic="cards", flash_design_review=True, planner="kimi-k3")
    def parse():
        StartRunRequest(tenant_id="t", user_id="u", session_id="s", request_id="r", request_text="plan",
                        origin_planet="sun", metadata={"project_plan":spec})
    with pytest.raises(ValueError, match="consent"):
        parse()
    spec["allow_ogrouter"] = True
    parse()
    spec["coordinator"] = "deepseek-pro"
    with pytest.raises(ValueError, match="unauthorized"):
        parse()
    with pytest.raises(ValueError, match="explicit candidate"):
        StartWorkItemRequest("t","u","r","i","aelia",vision_model="kimi-k3")


def test_ledger_shared_migration_and_no_double_settlement(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path/".tsagent").mkdir()
    db = sqlite3.connect(tmp_path/".tsagent"/"flash-planning.sqlite")
    db.execute("CREATE TABLE charges(id INTEGER PRIMARY KEY,month TEXT,stage TEXT,amount INTEGER,settled INTEGER)")
    db.execute("INSERT INTO charges VALUES(1,strftime('%Y-%m','now','+8 hours'),'old',20,1)")
    db.commit()
    monkeypatch.setattr(flash_budget, "LIMIT", 100)
    t = flash_budget.reserve("x", 1, model="kimi-k3", input_limit=0)
    with pytest.raises(ValueError, match="预留"):
        flash_budget.reserve("y", 1, input_limit=0)
    assert flash_budget.settle(t, dict(prompt_tokens=0, completion_tokens=0)) == 0
    with pytest.raises(ValueError, match="already"):
        flash_budget.settle(t, dict(prompt_tokens=0, completion_tokens=0))
    flash_budget.reserve("y", 10, input_limit=0)
    assert db.execute("SELECT SUM(amount) FROM charges").fetchone()[0] == 100
    db.close()


@pytest.mark.parametrize("route", ["normal","wrong","text-only","absent","estimated"])
def test_ogrouter_protocol_and_price_accounting(tmp_path, monkeypatch, route):
    monkeypatch.setenv("HOME",str(tmp_path))
    monkeypatch.setenv("OGROUTER_API_KEY","test")
    calls = []
    async def get(self,url,*,headers):
        assert url == "https://ogrouter.ai/v1/models"
        return httpx.Response(200,request=httpx.Request("GET",url),json={"data":[] if route=="absent" else [
            {"id":"kimi-k3", "max_completion_tokens":131072, "modalities":["text"] if route=="text-only" else ["text","image"]}]})
    async def post(self,url,*,headers,json):
        calls.append(url)
        assert headers["Authorization"]=="Bearer test"
        assert json["provider"]["allow_fallbacks"] is False
        assert json["provider"]["data_collection"] == "deny"
        assert json["provider"]["max_price"] == {"prompt":"2","completion":"10"}
        assert json["messages"][1]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")
        return httpx.Response(200,request=httpx.Request("POST",url),headers={
            "X-OGRouter-Model":"different" if route=="wrong" else "kimi-k3",
            "X-OGRouter-Cost": "0.00009500",
            "X-OGRouter-Usage-Estimated":str(route=="estimated")},json={
                "model":"upstream-alias", "usage":{"prompt_tokens":10,"completion_tokens":3,
                    "completion_tokens_details":{"reasoning_tokens":5}},
                "choices":[{"finish_reason":"stop","message":{"content":"{}"}}]})
    monkeypatch.setattr(httpx.AsyncClient,"get",get)
    monkeypatch.setattr(httpx.AsyncClient,"post",post)
    task=project_cloud.ask("x",{},stage="visual_mentor",model="kimi-k3",schema={},limit=20,image=b"image")
    if route=="normal":
        _, receipt = asyncio.run(task)
        assert receipt["model"]=="kimi-k3" and receipt["upper_micro_cny"]==800
        assert receipt["cost_usd"] == "0.00009500"
    else:
        with pytest.raises(ValueError):
            asyncio.run(task)
    assert len(calls)==int(route not in ("text-only","absent"))


def test_cloud_vision_review_passes_composite_sheet(tmp_path, monkeypatch):
    initial = tmp_path / "after-initial.png"
    active = tmp_path / "after-active.png"
    Image.new("RGB", (64, 48), "navy").save(initial)
    Image.new("RGB", (64, 48), "teal").save(active)
    calls = []

    async def ask(*args, **kwargs):
        calls.append((kwargs["stage"], kwargs["model"], kwargs["image"]))
        return '{"verdict":"pass","summary":"布局清晰无缺陷","defects":[]}', {}

    monkeypatch.setattr(project_cloud, "ask", ask)
    verdict, used_model = asyncio.run(visual_review.evaluate_visual_screenshots(
        initial, active, goal="检查页面", telemetry=visual_review.CaptureTelemetry(), vision_model="kimi-k3",
    ))
    assert verdict.verdict == "pass" and used_model == "kimi-k3"
    assert len(calls) == 1 and calls[0][0] == "visual_review" and calls[0][1] == "kimi-k3"
    assert calls[0][2].startswith(b"\x89PNG\r\n\x1a\n")


def test_replay_resume_blinding_and_missing_key(tmp_path, monkeypatch):
    calls=[]
    async def ask(system,data,*,model,**kwargs):
        calls.append(model)
        if model=="kimi-k3":
            raise ValueError("Missing OGROUTER_API_KEY")
        return json.dumps(dict(action="prototype",reason="try",next_check="play",
                               evidence_refs=["R1"],acceptance_ids=["read"])), {"upper_micro_cny":1}
    monkeypatch.setattr(project_cloud,"ask",ask)
    for _ in range(2):
        asyncio.run(replay(tmp_path, ["shop"], 1, ["deepseek-flash","kimi-k3"]))
    assert calls==["deepseek-flash","kimi-k3","kimi-k3"]
    assert "deepseek-flash" not in (tmp_path/"blind.json").read_text()
    assert len(json.loads((tmp_path/"blind.json").read_text()))==1


@pytest.mark.parametrize("action", ["prototype", "clarify", "investigate", "supplement", "unresolved", "budget", "early_budget"])
def test_cloud_roles_flow_and_persist_decision(monkeypatch, tmp_path, action):
    from agent.work_item_chat import WorkItemChat
    from tests.test_project_planning import research_reply
    supplement = action in ("supplement", "unresolved")
    searches = []
    async def collect(self, ctx, task_id, topic, **kwargs):
        searches.append(kwargs)
    monkeypatch.setattr(WorkItemChat, "research", collect)
    async def local(*args,stage,**kwargs):
        if stage=="skills":
            return '{"skills":[],"public_skill":"","facts":[]}', {}
        if stage=="flash_research":
            return research_reply(),{}
        assert stage=="flash_review"
        return json.dumps(dict(reason="test",findings=[dict(detail="price",risk="none",evidence="proposal",criterion="goal")])),{}
    async def research(*args,**kwargs):
        return [],[],[],[]
    calls=[]
    async def cloud(*args,stage,model,**kwargs):
        calls.append((stage,model))
        if action == "early_budget" or (action == "budget" and stage == "coordination"):
            raise flash_budget.BudgetPause("本月剩余额度不足以预留项目调用费用")
        if stage == "triage":
            return json.dumps(dict(action="research_and_plan", project_diagnosis="shop", reason="查资料",
                research_plan=dict(public_topic="shop", goals=["shop"], search_angles=["price"],
                                   acceptance_criteria=["price"], out_of_scope=["3D"]))), {}
        if stage=="design":
            proposal = dict(applications={}, steps=[dict(task="shop", check="price")],trial="open")
            if supplement and len(searches) == 1:
                return json.dumps(dict(action="plan", proposal=proposal)), {}
            if supplement:
                assert "price" in args[1]["上一版方案（按用户补充修改）"]
            return json.dumps(proposal), {}
        choice = ("prototype" if len(searches) == 2 and action == "supplement" else "investigate") if supplement else action
        return json.dumps(dict(action=choice,reason="音频方案有分歧",next_check="请选择音频来源",
                               evidence_refs=["proposal"],acceptance_ids=["goal"])), {"model":model}
    monkeypatch.setattr(project_planning,"research",research)
    monkeypatch.setattr(project_planning,"_ask",local)
    monkeypatch.setattr(project_cloud,"ask",cloud)
    events=[]
    item=SimpleNamespace(goal="shop",repository_root="",next_step="",baseline_commit="",
                         task_id="item",original_text="shop",adopted_verification_run_id="")
    from agent.memory import long_term
    monkeypatch.setattr(long_term, "FACTS_DB_PATH", tmp_path / "facts.db")
    store=SimpleNamespace(path=tmp_path / "runtime.db", latest_work_item_research=lambda *args:None,
                          begin_work_item_plan=lambda *args:item,append_event=lambda *args,**kw:events.append(kw),
                          get_current_persona=lambda *args:None,get_work_item=lambda *args:item,
                          work_item_base_commit=lambda tenant, item: item.baseline_commit)
    chat=WorkItemChat(store,"t","u","run","",dict(planner="kimi-k3",coordinator="qwen3.8-max"))
    if supplement:
        chat.plan_request = dict(chat.plan_request, research=True, skills=False, examples=False)
    ctx=SimpleNamespace(cancellation_view=None,session_id="s")
    text = asyncio.run(chat.plan(ctx,"item","shop",True))
    if action in ("budget", "early_budget"):
        assert events[-1]["payload"]["phase"] == "pause"
        assert "额度不足" in text
        assert ("price" in text) == (action == "budget")
        return
    if supplement:
        assert len(searches) == 2 and searches[1]["fresh"]
        assert searches[1]["research_plan"].out_of_scope == ["3D"]
        assert searches[1]["research_plan"].goals == ["请选择音频来源"]
        assert events[-1]["payload"]["phase"] == ("plan" if action == "supplement" else "pause")
        assert len({e["event_id"] for e in events}) == len(events)
        assert len(events[-1]["payload"]["calls"]) == 9
        return
    assert "price" in text and "请选择音频来源" in text
    assert events[-1]["payload"]["phase"] == {"prototype":"plan","clarify":"clarify","investigate":"pause"}[action]
    assert calls==[("design","kimi-k3"),("coordination","qwen3.8-max")]
    assert [e["event_type"] for e in events]==["project.review", "project.decision", "project.planned"]
    assert events[1]["payload"]["decision"]["action"] == action


@pytest.mark.parametrize("topic, check, expected", [
    ("  Web Audio  ", "核对浏览器支持", ["Web Audio"]),
    ("", "核对浏览器支持", []),
    ("Web Audio", "   ", []),
])
async def test_investigate_without_active_plan(monkeypatch, tmp_path, topic, check, expected):
    from agent.work_item_chat import WorkItemChat

    events, searches = [], []
    item = SimpleNamespace(goal="私有需求", repository_root="", next_step="", task_id="item", adopted_verification_run_id="")
    store = SimpleNamespace(
        path=tmp_path / "runtime.db", begin_work_item_plan=lambda *args: item,
        work_item_base_commit=lambda *args: "", get_current_persona=lambda *args: None,
        get_work_item=lambda *args: item, append_event=lambda *args, **kw: events.append(kw),
        latest_work_item_research=lambda *args: {"payload": {"topic": topic}} if topic else None,
    )
    async def direct(*args, **kwargs):
        return SimpleNamespace(action="plan_directly", project_diagnosis="已有资料"), {}

    async def draft(*args, on_plan, **kwargs):
        on_plan("已保留草稿", dict(allowed_paths=["."], verification_command="", questions=[],
                              decision=dict(action="investigate" if not searches else "prototype",
                                            reason="缺资料", next_check=check)))
        return "已保留草稿", []

    async def collect(self, ctx, task_id, public_topic, **kwargs):
        assert kwargs["fresh"] and kwargs["research_plan"].public_topic == public_topic
        searches.append(public_topic)

    monkeypatch.setattr(project_planning, "triage_and_brief", direct)
    monkeypatch.setattr(project_planning, "make_plan", draft)
    monkeypatch.setattr(WorkItemChat, "research", collect)
    monkeypatch.setattr("agent.memory.long_term.FACTS_DB_PATH", tmp_path / "facts.db")
    chat = WorkItemChat(store, "t", "u", "run", "", dict(research=True, reuse_research=True, clarified=True))
    ctx = SimpleNamespace(cancellation_view=None, session_id="s")
    assert await chat.plan(ctx, "item", public_topic="") == "已保留草稿"
    assert searches == expected
    assert events[-1]["payload"]["phase"] == ("plan" if expected else "pause")


def test_replay_invalid_paid_answer_is_not_rebilled(tmp_path, monkeypatch):
    calls = []
    async def ask(*args, **kwargs):
        calls.append(kwargs["model"])
        return "not a decision", {"upper_micro_cny": 42}
    monkeypatch.setattr(project_cloud, "ask", ask)
    for _ in range(2):
        asyncio.run(replay(tmp_path, ["shop"], 1, ["kimi-k3"]))
    assert calls == ["kimi-k3"]
    assert json.loads((tmp_path / "blind.json").read_text()) == {}


@pytest.mark.parametrize("code", ["no_candidate", "upstream_overloaded"])
def test_replay_default_route_and_reservation(tmp_path, monkeypatch, code):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("OGROUTER_API_KEY", "test")

    async def get(self, url, **kwargs):
        return httpx.Response(200, request=httpx.Request("GET", url), json={"data": [
            {"id": "kimi-k3", "max_completion_tokens": 131072}]})

    async def post(self, url, *, headers, json):
        assert json["model"] == "kimi-k3" and "provider" not in json and "models" not in json
        return httpx.Response(503, request=httpx.Request("POST", url), json={"error": {"code": code}})

    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(project_cloud.ask("test", {}, stage="replay", model="kimi-k3", schema={}, limit=100))
    with sqlite3.connect(tmp_path / ".tsagent" / "flash-planning.sqlite") as db:
        amount, settled = db.execute("SELECT amount, settled FROM charges").fetchone()
    assert (amount == 0) == bool(settled) == (code == "no_candidate")
