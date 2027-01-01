import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from agent import skills
from agent.flash_budget import allocation_for_store
from agent.llm import LLMRouter
from agent.project_planning import make_plan
from agent.service.contracts import StartRunRequest, WorkItemLookupRequest, EventStreamRequest
from tests.test_ha_r1_harness import service_at, setup_provider


def test_project_plan_links_skill_and_checks_without_dispatch(monkeypatch, tmp_path):
    monkeypatch.setattr(skills, "_loaded", skills.load_skills())
    provider = setup_provider(monkeypatch, [])
    requests = []

    async def ask(system, data, *, stage, schema):
        requests.append(data)
        assert schema is not None
        if "技能目录" in data:
            assert "card-roguelike" in data["技能目录"]
            return '{"skills":["card-roguelike"],"public_skill":"","facts":[]}', {}
        assert "灯下异闻录" in data["技能"]["card-roguelike"]
        return json.dumps(dict(goal="成长构筑", applications={"card-roguelike":"同手牌演算两种打法"},
                               steps=[dict(task="计算利息", check="九金无利息")], trial="重开同一种子")), {}

    monkeypatch.setattr("agent.project_planning._ask", ask)

    async def scenario():
        service, store = service_at(tmp_path)
        try:
            item = store.create_work_item("t", "u", "first", "做一款卡牌肉鸽")
            req = StartRunRequest(tenant_id="t", user_id="u", session_id="omni", request_id="p",
                                  origin_planet="sun", request_text="请规划",
                                  metadata={"project_plan":{"task_id":item.task_id}})
            run = await service.start_run(req)
            async for _ in service.stream_events(EventStreamRequest(tenant_id="t", user_id="u", session_id="omni", request_id="events", run_id=run.run_id)):
                pass
            detail = await service.get_work_item(WorkItemLookupRequest("t","u","lookup",item.task_id))
            assert detail.plan_run_id == run.run_id
            assert detail.plan_status == "COMPLETED", store.read_run_snapshot("t",run.run_id)
            assert "同手牌演算" in detail.plan_text and "九金" in detail.plan_text
            assert not detail.runs and not provider.calls and not detail.item.scope_requested
            assert not store.work_item_plan("t", "bob", item.task_id)
            assert (await service.start_run(req)).run_id == run.run_id and len(requests) == 2
            assert "视觉参考板" in detail.plan_text
        finally:
            await service.close()

    asyncio.run(scenario())


def research_reply():
    return json.dumps(dict(tasks=[dict(query=f"shop screen {i}", purpose="陈列", accept="商品", reject="封面")
                                  for i in range(4)]))


@pytest.mark.parametrize("issues", [[], ["取空存款后无法验证正利息"]])
def test_flash_design_and_independent_review(monkeypatch, tmp_path, issues):
    from agent import project_research
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("TSAGENT_QWEN_PORT","18088")
    monkeypatch.setattr("agent.llm.DEEPSEEK_API_KEY","fake")
    monkeypatch.setattr(project_research.DuckDuckGoSearchProvider,"available",lambda self: True)
    monkeypatch.setattr(project_research, "public_proxy", lambda: None)
    monkeypatch.delenv("TSAGENT_REFERENCE_BROWSER", raising=False)
    queries, models = [], []
    async def search(self, query, *, max_results):
        queries.append(query)
        return SimpleNamespace(sources=[dict(url="https://example.org/demo",title="案例",snippet="路径选择")])
    async def post(self,url,*,headers,json):
        body=json
        models.append(body["model"])
        text=body["messages"][1]["content"]
        if "deepseek" in url:
            assert len(body["messages"]) == 2
            assert body["model"]=="deepseek-flash" and "PRIVATE" not in text
            assert "路径选择" not in text
            assert body["response_format"] == {"type":"json_object"}
            if len(models)==2:
                assert "已授权目标" not in text and "余额计息" not in text and "卡牌" in text
                content=research_reply()
            elif len(models)==3:
                assert "已授权目标" in text and "余额计息" in text
                assert "公开计息资料" in text and "待检查存档" in text
                content='{"applications":{},"steps":[{"task":"路线","check":"互斥"}],"trial":"走两次"}'
            else:
                assert "待审提案" in text and "走两次" in text
                content=__import__("json").dumps(dict(findings=[dict(detail=i, criterion="", risk="none", evidence="material") for i in issues], reason="review"))
        else:
            assert "PRIVATE" in text
            content='{"skills":[],"public_skill":"","facts":["余额计息"]}'
        return httpx.Response(200,request=httpx.Request("POST", url),json={
            "model":body["model"],"usage":{"prompt_tokens":300,"completion_tokens":100},"choices":[{"finish_reason":"stop","message":{"content":content}}]})
    monkeypatch.setattr(project_research.DuckDuckGoSearchProvider,"search",search)
    monkeypatch.setattr(httpx.AsyncClient,"post",post)
    (tmp_path/"index.html").write_text("PRIVATE SOURCE")
    item=SimpleNamespace(repository_root=str(tmp_path),goal="已授权目标",next_step="PRIVATE",original_text="PRIVATE IDEA")
    turn=make_plan(item,public_topic="卡牌",allow_flash=True,allocation=allocation_for_store(tmp_path/"runtime.db"),prior_research={
        "topic": "公开计息资料", "gaps": ["待检查存档"],
    })
    text,calls=asyncio.run(turn)
    assert [r["stage"] for r in calls]==["skills","flash_research","flash_design","flash_review"]
    assert "未读原文" in text and "https://example.org/demo" not in text and "未安装" in text
    assert "prototype" in text and all(i in text for i in issues)
    assert queries==["卡牌 案例","卡牌 site:github.com SKILL.md"]
    assert models.count("deepseek-flash")==3


def test_plan_for_an_older_item_uses_research_topic_as_goal(monkeypatch, tmp_path):
    item = SimpleNamespace(repository_root=str(tmp_path), goal="  ", original_text="游戏测试", next_step="")
    prior = {"topic": "开发开放式 RPG", "gaps": ["存档机制尚缺原型"]}

    async def ask(system, data, *, stage, schema):
        assert data["目标"] == prior["topic"]
        assert data["原始想法"] == "游戏测试" and data["已有调研"] == prior
        if stage == "skills":
            return '{"skills":[],"public_skill":"","facts":[]}', {}
        return '{"applications":{},"steps":[{"task":"验证读档原型","check":"重开后背包不变"}],"trial":"读档"}', {}

    monkeypatch.setattr("agent.project_planning._ask", ask)
    result, _ = asyncio.run(make_plan(item, public_topic="", allow_flash=False, prior_research=prior))
    assert result.startswith(prior["topic"]) and "验证读档原型" in result


def test_no_pro_or_implicit_cloud():
    with pytest.raises(ValueError,match="disabled"):
        LLMRouter().configure(deepseek_model="deepseek-v4-pro")
    with pytest.raises(ValueError,match="public topic"):
        StartRunRequest(tenant_id="t",user_id="u",session_id="s",request_id="r",origin_planet="sun",
                        request_text="计划",metadata={"project_plan":{"task_id":"x","flash_design_review":True}})


def test_retired_default_kept_but_not_scheduled(tmp_path):
    from agent.runtime_store.sqlite import SqliteRuntimeStore
    from agent.runtime_store.errors import DurableStoreError
    from agent.service.contracts import UpsertModelEntryRequest

    path = tmp_path / "old.db"
    with pytest.raises(ValueError, match="disabled"):
        UpsertModelEntryRequest("t", "u", "s", "r", "Pro", "deepseek", "deepseek-pro")
    store = SqliteRuntimeStore.open(path)
    try:
        store.upsert_model_entry("t", "u", "p", "Pro", "deepseek", "deepseek-v4-pro")
    finally:
        store.close()
    store = SqliteRuntimeStore.open(path)
    try:
        assert store.get_default_model_entry("t", "u") is None
        with pytest.raises(DurableStoreError, match="disabled"):
            store.set_default_model_entry("t", "u", "p")
    finally:
        store.close()


def test_chat_plan_for_existing_item(monkeypatch, tmp_path):
    from tests.test_work_item_chat import decision, turn

    monkeypatch.setenv("TSAGENT_QWEN_PORT", "18088")
    instructions = []

    async def local(item, *, public_topic, allow_flash, instruction, allocation, identity_context="", prior_research=None):
        assert not prior_research
        instructions.append(instruction)
        assert not public_topic and not allow_flash
        assert "跨模型身份约束" in identity_context
        return "规划完成 " + item.original_text, []

    monkeypatch.setattr("agent.project_planning.make_plan", local)
    from agent.memory import long_term
    monkeypatch.setattr(long_term, "FACTS_DB_PATH", tmp_path / "facts.db")

    async def scenario():
        service, store = service_at(tmp_path)
        try:
            item = store.create_work_item("t", "u", "game", "提灯")
            text = "给提灯找技能，拆一下工作和试玩标准"
            begin = "开始做提灯"
            setup_provider(monkeypatch, [
                decision(begin, "start", item.task_id), decision(text, "plan", item.task_id),
            ])
            assert "等待你确认" in await turn(service, store, begin, "begin")
            assert not instructions
            assert "规划完成 提灯" in await turn(service, store, text, "ask")
            assert instructions == [text]
            assert store.work_item_plan("t", "u", item.task_id)
        finally:
            await service.close()

    asyncio.run(scenario())


def test_shared_local_endpoint_and_constrained_generation(monkeypatch, tmp_path, caplog):
    from PIL import Image
    from agent.project_planning import decide_assignment
    from evals.aelia.lantern.run import check_vision
    from agent.visual_review import CaptureTelemetry, evaluate_visual_screenshots

    caplog.set_level("INFO", logger="aelia.inference")

    monkeypatch.setenv("TSAGENT_QWEN_PORT", "18084")
    monkeypatch.setattr(skills, "_loaded", skills.load_skills())
    sent = []
    limits = []

    async def props(self, url):
        assert url == "http://127.0.0.1:18084/props"
        return httpx.Response(200, request=httpx.Request("GET", url),
                              json={"modalities": {"vision": True}, "model_path": "Qwen4-35B"})

    async def post(self, url, *, json, **kwargs):
        assert url == "http://127.0.0.1:18084/v1/chat/completions"
        assert json["response_format"]["type"] == "json_schema"
        schema = json["response_format"]["schema"]
        if len(sent) in (0, 5):
            assert json["chat_template_kwargs"]["enable_thinking"] is True
        sent.append(schema)
        limits.append(json["max_tokens"])
        content = [
            '{"color":"blue"}', '{"action":"plan","reason":"需调研"}', '{"skills":["card-roguelike"],"public_skill":"","facts":[]}',
            '{"goal":"game","applications":{"card-roguelike":"成长"},"steps":[{"task":"试用","check":"有两条路"}],"trial":"选择路线"}',
            '{"action":"dispatch","reason":"ready","brief":"implement"}',
            '{"verdict":"pass","summary":"clean","defects":[]}',
        ][len(sent)-1]
        return httpx.Response(200, request=httpx.Request("POST", url), json={
            "model":json["model"], "choices":[{"finish_reason":"stop","message":{"content":content}}]})

    monkeypatch.setattr(httpx.AsyncClient, "get", props)
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    from agent.runtime_store.contracts import WorkItemRecord
    item = WorkItemRecord("game", "s", "idea", "goal", "", None, "", "", "", "", "", ("index.html",), True, "verify")
    asyncio.run(check_vision())
    asyncio.run(decide_assignment(item, ["index.html"], ""))
    init_png = tmp_path / "initial.png"
    act_png = tmp_path / "active.png"
    Image.new("RGB", (64, 48), "blue").save(init_png)
    Image.new("RGB", (64, 48), "green").save(act_png)
    asyncio.run(evaluate_visual_screenshots(init_png, act_png, goal="goal", telemetry=CaptureTelemetry()))
    assert limits == [256, 2048, 1024, 4096, 2048, 1536]
    calls = [json.loads(r.message) for r in caplog.records if r.name == "aelia.inference"]
    assert [r["stage"] for r in calls] == ["preflight", "assignment", "skills", "plan", "assignment", "review"]
    assert all(r["elapsed_ms"] >= 0 and r["finish_reason"] == "stop" for r in calls)
    vision, initial, selection, proposal, assignment, review = sent
    assert "plan" in initial["properties"]["action"]["enum"]
    assert "verdict" in review["required"]
    assert "color" in vision["required"]
    assert "card-roguelike" in selection["properties"]["skills"]["items"]["enum"]
    assert "trial" not in proposal["required"]
    assert proposal["properties"]["steps"]["items"]["$ref"] == "#/$defs/Step"
    assert set(proposal["$defs"]["Step"]["required"]) == {"task", "check"}
    assert proposal["properties"]["applications"]["required"] == ["card-roguelike"]
    assert assignment["properties"]["action"]["enum"] == ["dispatch", "hold"]


def test_incomplete_mini_proposal_cannot_pass_validation():
    from pydantic import ValidationError
    from agent.project_planning import Proposal

    with pytest.raises(ValidationError) as failure:
        Proposal.model_validate({"goal": "游戏", "applications": {},
                                 "steps": [{"task": "开局"}, "验收"]})
    assert {e["loc"] for e in failure.value.errors()} == {
        ("steps", 0, "check"), ("steps", 1)
    }


def test_truncated_plan_records_usage_before_json_parse(monkeypatch, caplog):
    from agent.project_planning import _ask, proposal_schema

    monkeypatch.setenv("TSAGENT_QWEN_PORT", "18084")
    caplog.set_level("INFO", logger="aelia.inference")

    async def post(self, url, *, json, headers):
        assert json["max_tokens"] == 4096
        return httpx.Response(200, request=httpx.Request("POST", url), json={
            "model": json["model"], "usage": {"completion_tokens": 4096},
            "choices": [{"finish_reason": "length", "message": {"content": "private-fragment"}}],
        })

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    with pytest.raises(ValueError, match="plan response incomplete: length"):
        asyncio.run(_ask("private-input", {}, stage="plan", schema=proposal_schema([], 0)))
    record, = [json.loads(r.message) for r in caplog.records if r.name == "aelia.inference"]
    assert record["usage"]["completion_tokens"] == record["max_tokens"] == 4096
    assert record["finish_reason"] == "length" and record["stage"] == "plan"
    assert "private-" not in json.dumps(record)


def test_skill_body_stays_local_and_hold_is_not_a_plan(monkeypatch):
    import agent.project_planning as planning
    monkeypatch.setattr(planning, "merged_skills", lambda root: {"ui": SimpleNamespace(
        body="UNSHARED TEXT", description="UI")})
    async def offline(*args, **kwargs):
        return [], [], [dict(source="https://example.org/cover.png", decision="舍弃",
                             observation="UNRELATED")], []
    monkeypatch.setattr(planning, "research", offline)
    stages = []
    async def ask(system, data, *, stage, schema, allocation=None):
        stages.append(stage)
        if stage == "skills":
            return '{"skills":["ui"],"public_skill":"","facts":["rule"]}', {}
        if stage == "flash_research":
            return research_reply(), {}
        if stage == "skill_notes":
            assert data["技能"]["ui"] == "UNSHARED TEXT"
            return '{"ui":"价格分层"}', {}
        assert "UNSHARED TEXT" not in str(data) and "价格分层" in str(data)
        assert "UNRELATED" not in str(data)
        if stage == "flash_design":
            return '{"applications":{"ui":"突出价格"},"steps":[{"task":"布局","check":"价格可见"}],"trial":"开店"}', {}
        return '{"findings":[{"detail":"覆盖存档","criterion":"","risk":"data_loss","evidence":"proposal"}],"reason":"有存档风险"}', {}
    monkeypatch.setattr(planning, "_ask", ask)
    text, _ = asyncio.run(make_plan(SimpleNamespace(repository_root="",goal="价格",next_step=""),
                                    public_topic="shop",allow_flash=True))
    assert "已暂停派工" in text and "有存档风险" in text and "核对授权" in text
    assert stages == ["skills","flash_research","skill_notes","flash_design","flash_review"]


def test_flash_reserves_before_call_and_settles_by_usage(tmp_path, monkeypatch):
    from agent import flash_budget
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(flash_budget, "LIMIT", 2 * flash_budget.MAX_INPUT + 8192)
    allocation = allocation_for_store(tmp_path / "runtime.db")
    ticket = flash_budget.reserve("flash_design", 1024, allocation=allocation)
    with pytest.raises(ValueError, match="预留"):
        flash_budget.reserve("flash_review", 512, allocation=allocation)
    assert flash_budget.settle(ticket, dict(prompt_tokens=100, completion_tokens=20)) == 360
    flash_budget.reserve("flash_review", 512, allocation=allocation)


@pytest.mark.parametrize("failure", [httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout])
def test_flash_retains_reservation_only_if_call_might_have_reached_provider(tmp_path, monkeypatch, failure):
    from agent import flash_budget, project_planning

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr("agent.llm.DEEPSEEK_API_KEY", "fake")
    monkeypatch.setattr(flash_budget, "LIMIT", 2 * flash_budget.MAX_INPUT + 2048 * 8)

    async def fail(self, *args, **kwargs):
        raise failure("network")

    monkeypatch.setattr(httpx.AsyncClient, "post", fail)
    allocation = allocation_for_store(tmp_path / "runtime.db")
    with pytest.raises(failure):
        asyncio.run(project_planning.review_design({}, {}, allocation=allocation))
    if failure == httpx.ReadTimeout:
        with pytest.raises(ValueError, match="预留"):
            flash_budget.reserve("flash_review", 2048, allocation=allocation)
    else:
        flash_budget.reserve("flash_review", 2048, allocation=allocation)

@pytest.mark.parametrize("flags,expected", [
    ({"research": True}, ("mechanism",)),
    ({"skills": True}, ("skill",)),
    ({"examples": True}, ("project",)),
    ({"research": True, "skills": True, "examples": True}, ("mechanism", "skill", "project")),
])
async def test_work_preparation_honors_selected_sources_and_reports_gaps_to_planner(
    monkeypatch, tmp_path, flags, expected,
):
    from agent.project_research import ModelOutputError
    from agent.work_item_chat import WorkItemChat

    observed = []

    async def research(self, ctx, task_id, topic, *, collaborative, query_kinds, fresh, allow_flash, **kwargs):
        assert not allow_flash and collaborative and not fresh and topic == "设计新的计数器"
        observed.append(query_kinds)
        raise ModelOutputError("未能取得资料")

    async def ask(system, data, *, stage, schema):
        if stage == "triage":
            return json.dumps(dict(
                action="research_and_plan", project_diagnosis="空项目", questions=[], reason="用户要求调研",
                research_plan=dict(public_topic="设计新的计数器", goals=["核心交互"], search_angles=["计数器实现"],
                                   out_of_scope=[], acceptance_criteria=["至少一条依据"]),
            )), {}
        if stage == "skills":
            assert flags.get("skills")
            return '{"skills":[],"public_skill":"","facts":[]}', {}
        assert stage == "plan" and "未能取得资料" in data["本次要求"]
        assert "已有调研" not in data
        return json.dumps(dict(applications={}, steps=[dict(task="制作最小原型", check="点击后加一")],
                               trial="从零开始", allowed_paths=["app.py"], verification_command="python -m unittest")), {}

    monkeypatch.setattr(WorkItemChat, "research", research)
    monkeypatch.setattr("agent.project_planning._ask", ask)
    setup_provider(monkeypatch, [])
    service, store = service_at(tmp_path)
    try:
        item = store.create_work_item("t", "u", "new", "设计新的计数器")
        request = StartRunRequest(
            "t", "u", item.session_id, "plan", item.original_text, origin_planet="sun",
            metadata={"project_plan": {"task_id": item.task_id, "research": False, "skills": False,
                                      "examples": False, **flags}},
        )
        run = await service.start_run(request)
        async for _ in service.stream_events(EventStreamRequest(
                tenant_id="t", user_id="u", session_id=item.session_id, request_id="events", run_id=run.run_id)):
            pass
        assert observed == [expected]
        detail = await service.get_work_item(WorkItemLookupRequest("t", "u", "lookup", item.task_id))
        assert detail.plan_status == "COMPLETED" and "制作最小原型" in detail.plan_text
        assert "视觉参考板" not in detail.plan_text and not detail.runs
    finally:
        await service.close()


async def test_fresh_project_plan_recollects_for_answers_and_replaces_dossier(monkeypatch, tmp_path):
    from agent import project_research as research

    collected = []

    async def collect(topic, **kwargs):
        collected.append(topic)
        return research.ResearchPacket(topic=topic, facts=[research.EvidenceFact(
            fact=f"资料{len(collected)}", quote="计数器", url="https://example.org/counter",
            kind="web", version="1", accessed_at="2026-12-26",
        )])

    async def review(topic, **kwargs):
        return research.ReviewOutput(accepted_ids=[1], covered_goals=["G1"]), {}, "qwen"

    async def ask(system, data, *, stage, schema):
        if stage == "triage":
            return json.dumps(dict(
                action="research_and_plan", project_diagnosis="计数器项目", questions=[], reason="按要求调研",
                research_plan=dict(public_topic=data["目标"], goals=["核心设计"], search_angles=["计数器"],
                                   out_of_scope=[], acceptance_criteria=["有依据"]),
            )), {}
        assert stage == "plan"
        fact = data["已有调研"]["accepted_facts"][0]["fact"]
        proposal = dict(applications={}, steps=[dict(task=fact, check="点击后加一")], trial="试用")
        if "action" in schema["properties"]:
            return json.dumps(dict(action="plan", rejection_reason="", revised_research_plan=None, proposal=proposal)), {}
        return json.dumps(proposal), {}

    setup_provider(monkeypatch, [])
    monkeypatch.setattr(research, "collect_topic_evidence", collect)
    monkeypatch.setattr(research, "_review_research_round", review)
    monkeypatch.setattr("agent.project_planning._ask", ask)
    service, store = service_at(tmp_path)
    try:
        item = store.create_work_item("t", "u", "new", "设计新的计数器")
        updated = item.original_text + "\n\n### 用户开工前确认\n- 平台？手机"
        for version, goal in enumerate((item.original_text, updated), 1):
            store.update_work_item("t", "u", item.task_id, goal=goal, next_step="")
            spec = dict(task_id=item.task_id, research=True, skills=False, examples=False, fresh=version == 2)
            run = await service.start_run(StartRunRequest(
                "t", "u", item.session_id, f"plan-{version}", goal, origin_planet="sun", metadata={"project_plan": spec},
            ))
            async for _ in service.stream_events(EventStreamRequest(
                    tenant_id="t", user_id="u", session_id=item.session_id, request_id="events", run_id=run.run_id)):
                pass
            detail = await service.get_work_item(WorkItemLookupRequest("t", "u", "lookup", item.task_id))
            assert detail.plan_status == "COMPLETED" and f"资料{version}" in detail.plan_text
            dossier = research.load_research_dossier(tmp_path / "research-dossiers" / f"{item.task_id}.json")
            assert (dossier["research_version"], dossier["run_id"], dossier["topic"]) == (version, run.run_id, goal)
        assert collected == [item.original_text, updated]
    finally:
        await service.close()


def test_plan_shows_the_effective_write_scope():
    from agent.project_planning import Proposal

    plan = dict(applications={}, steps=[dict(task="导入模块", check="验证逻辑")], trial="试用")
    assert Proposal(**plan, allowed_paths=[".", "src", "test"]).allowed_paths == ["."]
    assert Proposal(**plan, allowed_paths=["src"]).allowed_paths == ["src"]


def test_plan_question_limits_and_recommendation():
    from agent.project_planning import Proposal

    plan = dict(applications={}, steps=[dict(task="导入模块", check="验证逻辑")], trial="试用")
    q = dict(question="主题？", options=["明亮", "暗色"], default="明亮")
    assert not Proposal(**plan).questions
    for count in range(6):
        assert len(Proposal(**plan, questions=[q] * count).questions) == count
    for invalid in ([q] * 6, [dict(q, question=" ")], [dict(q, default="其他")],
                    [dict(q, options=["明亮"])], [dict(q, options=["明亮"] * 5)]):
        with pytest.raises(ValueError):
            Proposal(**plan, questions=invalid)


@pytest.mark.parametrize("standalone", [True, False])
async def test_work_research_and_single_metered_design(monkeypatch, tmp_path, standalone):
    from agent import flash_budget, project_research as research

    provider = setup_provider(monkeypatch, [])
    searches, designs = [], []

    async def collect(topic, *, query_kinds, **kwargs):
        searches.append((topic, query_kinds))
        return research.ResearchPacket(topic=topic, facts=[research.EvidenceFact(
            fact="撤销应保存上一步", quote="不要上传原文", url="https://example.org/counter",
            kind="web", version="1", accessed_at="2026-12-26",
        )])

    async def review(topic, *, allow_flash, **kwargs):
        assert not allow_flash
        return research.ReviewOutput(accepted_ids=[1], covered_goals=["G1"]), {}, "qwen"

    async def post(self, url, *, headers, json):
        assert json["model"] == "deepseek-flash"
        prompt, content = (x["content"] for x in json["messages"])
        assert len((prompt + content).encode()) + 1024 <= 120_000
        assert "private-credential" not in content and "REDACTED" in content
        if "总设计师" in prompt and "分流决策" in prompt:
            body_out = dict(
                action="plan_directly" if standalone else "research_and_plan",
                project_diagnosis="计数器项目", questions=[], reason="ok",
                research_plan=None if standalone else dict(
                    public_topic="给计数器加撤销", goals=["撤销状态栈"],
                    search_angles=["undo stack"], out_of_scope=["3D引擎"],
                    acceptance_criteria=["包含撤销实现方式"],
                ),
            )
            return httpx.Response(200, request=httpx.Request("POST", url), json={
                "model": json["model"], "usage": {"prompt_tokens": 50, "completion_tokens": 20},
                "choices": [{"finish_reason": "stop", "message": {"content": __import__("json").dumps(body_out, ensure_ascii=False)}}],
            })
        assert "撤销应保存上一步" in content and "不要上传原文" not in content
        assert "保留后续要求" in content
        designs.append(content)
        proposal = dict(applications={}, steps=[dict(task="保存上一步", check="回退")], trial="点击撤销")
        if '"re_research"' in prompt:
            out_obj = dict(action="plan", rejection_reason="", revised_research_plan=None, proposal=proposal)
        else:
            out_obj = proposal
        return httpx.Response(200, request=httpx.Request("POST", url), json={
            "model": json["model"], "usage": {"prompt_tokens": 100, "completion_tokens": 20},
            "choices": [{"finish_reason": "stop", "message": {"content": __import__("json").dumps(out_obj, ensure_ascii=False)}}],
        })

    monkeypatch.setattr(research, "collect_topic_evidence", collect)
    monkeypatch.setattr(research, "_review_research_round", review)
    monkeypatch.setattr("agent.llm.DEEPSEEK_API_KEY", "fake")
    fake_profile = lambda *args, **kwargs: {
        "summary": {"total_files": 1, "total_code_lines": 10, "extensions": {".md": 1},
                    "manifests": ["README.md"], "has_web_entry": False, "image_assets": [],
                    "full_source_included": True},
        "tree": ["README.md (10L, 100B)"],
        "files": {"README.md": 'password=private-credential"\n保留后续要求' + "中文" * 30_000},
        "omitted_files": [],
    }
    monkeypatch.setattr("agent.project_research.inspect_project_profile", fake_profile)
    monkeypatch.setattr("agent.project_planning.inspect_project_profile", fake_profile)
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    service, store = service_at(tmp_path)
    try:
        goal = "给计数器加撤销 password=private-credential"
        item = store.create_work_item("t", "u", "new", goal)
        store.update_work_item("t", "u", item.task_id, goal=goal, next_step="")

        async def submit(kind, **options):
            run = await service.start_run(StartRunRequest(
                "t", "u", item.session_id, kind, goal, origin_planet="sun",
                metadata={kind: {"task_id": item.task_id, **options}},
            ))
            async for _ in service.stream_events(EventStreamRequest(
                    tenant_id="t", user_id="u", session_id=item.session_id, request_id=kind + "-events",
                    run_id=run.run_id)):
                pass
            return await service.get_work_item(WorkItemLookupRequest("t", "u", "lookup", item.task_id))

        if standalone:
            report = await submit("project_research", query_kinds=["mechanism"], collaborative=True,
                                  public_topic=goal, allow_flash=False, fresh=True)
            assert report.delivery.facts_count == 1 and report.item.goal == goal
            assert not report.plan_run_id and not designs
        detail = await submit("project_plan", planner="deepseek-flash", reuse_research=standalone,
                              research=not standalone, skills=False, examples=False)
        expected_topic = "给计数器加撤销 password=[REDACTED]" if standalone else "给计数器加撤销"
        assert searches == [(expected_topic, ("mechanism",))]
        assert detail.plan_status == "COMPLETED" and "保存上一步" in detail.plan_text
        assert detail.plan_options["planner"] == "deepseek-flash"
        assert len(designs) == 1 and not provider.calls
        allocation = flash_budget.allocation_for_store(store.path)
        assert flash_budget.budget_snapshot(allocation=allocation)["spent_micro_cny"] > 0
        assert flash_budget.work_item_cost_summary(item.task_id, allocation=allocation)["model_micro_cny"] == detail.delivery.cost_micro_cny
    finally:
        await service.close()


async def test_planner_rejects_missing_key_blackhole_and_unknown_model(monkeypatch, tmp_path):
    allocation = allocation_for_store(tmp_path / "runtime.db")
    item = SimpleNamespace(goal="计数器", repository_root="", next_step="", original_text="计数器")
    options = dict(public_topic="", allow_flash=False, use_skills=False, use_examples=False,
                   allocation=allocation)
    async def no_request(*args, **kwargs):
        pytest.fail("Rejected planning must not send any requests")

    monkeypatch.setattr(httpx.AsyncClient, "post", no_request)
    with pytest.raises(ValueError, match="Unknown project planner"):
        await make_plan(item, planner="unknown", **options)
    monkeypatch.setattr("agent.llm.DEEPSEEK_API_KEY", "")
    with pytest.raises(ValueError, match="Missing DeepSeek key.*本地千问"):
        await make_plan(item, planner="deepseek-flash", **options)
    monkeypatch.setattr("agent.llm.DEEPSEEK_API_KEY", "fake")
    with pytest.raises(PermissionError, match="黑洞"):
        await make_plan(item, planner="deepseek-flash", prior_research={"facts": [{"scope": "blackhole"}]}, **options)
    assert not allocation.ledger.exists()


@pytest.mark.parametrize("planner", ["local", "kimi-k3", "qwen3.8-max"])
async def test_selected_planner_without_cloud_review(monkeypatch, tmp_path, planner):
    allocation = allocation_for_store(tmp_path / "runtime.db")
    item = SimpleNamespace(goal="撤销", repository_root="", next_step="")
    stages = []

    async def generate(system, data, *, stage, schema, **kwargs):
        stages.append(stage)
        if planner != "local":
            assert kwargs["allocation"] == allocation and kwargs["model"] == planner
        return '{"applications":{},"steps":[{"task":"保存上一步","check":"回退"}],"trial":"点击撤销"}', {}

    monkeypatch.setattr("agent.project_planning._ask" if planner == "local" else "agent.project_cloud.ask", generate)
    await make_plan(item, planner=planner, public_topic="", allow_flash=False, allocation=allocation,
                    use_skills=False, use_examples=False)
    assert stages == (["plan"] if planner == "local" else ["design"])


def test_inspect_project_profile_reads_full_tree_ignores_artifacts_and_extracts_images(tmp_path):
    from PIL import Image
    from agent.project_research import (
        format_public_tech_summary,
        inspect_project_profile,
        read_repo_file,
        search_repo_text,
    )

    (tmp_path / "index.html").write_text("<!-- header -->\n" * 120 + "<canvas id='game'></canvas>\n")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "game.js").write_text("export function startGame() { return 'ok'; }\n")
    (tmp_path / "src" / "styles.css").write_text("body { background: #101018; }\n")
    (tmp_path / "assets").mkdir()
    Image.new("RGBA", (96, 16), (255, 0, 0, 255)).save(tmp_path / "assets" / "spritesheet.png")
    (tmp_path / ".env").write_text("DEEPSEEK_API_KEY=sk-secret-123\n")
    (tmp_path / "package-lock.json").write_text("{}")
    (tmp_path / "node_modules" / "pkg").mkdir(parents=True)
    (tmp_path / "node_modules" / "pkg" / "index.js").write_text("ignored")
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist" / "bundle.js").write_text("ignored")
    outside = tmp_path.parent / "outside_secret.txt"
    outside.write_text("do not read")
    (tmp_path / "leak.txt").symlink_to(outside)

    profile = inspect_project_profile(str(tmp_path), "优化游戏页面")
    assert profile["summary"]["has_web_entry"] is True
    assert profile["summary"]["full_source_included"] is True
    assert {"path": "assets/spritesheet.png", "size": "96x16"} in profile["summary"]["image_assets"]
    assert "<canvas id='game'></canvas>" in profile["files"]["index.html"]
    assert "startGame" in profile["files"]["src/game.js"]
    assert "src/styles.css" in profile["files"]
    joined_tree = "\n".join(profile["tree"])
    for forbidden in (".env", "node_modules", "dist/bundle.js", "package-lock.json", "leak.txt"):
        assert forbidden not in joined_tree and forbidden not in profile["files"]
    tech = format_public_tech_summary(profile)
    assert "HTML5" in tech and str(tmp_path) not in tech

    small = inspect_project_profile(str(tmp_path), "优化", byte_budget=600)
    assert small["summary"]["full_source_included"] is False
    assert "ERROR" in read_repo_file(str(tmp_path), ".env")
    assert "ERROR" in read_repo_file(str(tmp_path), "../outside_secret.txt")
    assert "startGame" in read_repo_file(str(tmp_path), "src/game.js")
    assert any("src/game.js:1:" in hit for hit in search_repo_text(str(tmp_path), "startGame"))


async def test_explore_project_profile_caps_at_four_readonly_rounds(monkeypatch, tmp_path):
    from agent.project_planning import explore_project_profile

    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.js").write_text("export const alpha = 1;\n")
    profile = {
        "summary": {"total_files": 20, "total_code_lines": 5000, "extensions": {".js": 20},
                    "manifests": [], "has_web_entry": False, "image_assets": [],
                    "full_source_included": False},
        "tree": ["src/a.js (1L, 24B)"],
        "files": {},
        "omitted_files": ["src/a.js"],
    }
    rounds = 0

    async def ask(system, data, *, stage, schema, allocation=None):
        nonlocal rounds
        rounds += 1
        assert stage == "explore"
        if rounds == 1:
            return json.dumps({"action": "read_file", "path": "src/a.js", "start_line": 1, "end_line": 20}), {}
        return json.dumps({"action": "search_text", "query": "alpha"}), {}

    monkeypatch.setattr("agent.project_planning._ask", ask)
    enriched, calls = await explore_project_profile(str(tmp_path), "检查 alpha", profile, planner="local")
    assert rounds == 4 and len(calls) == 4
    assert "alpha = 1" in enriched["files"]["src/a.js"]
    assert "src/a.js:1:" in enriched["files"]["_search:alpha"]


async def test_triage_clarify_skips_research_and_confirm_rejects_clarify_phase(monkeypatch, tmp_path):
    from agent.service.contracts import ConfirmWorkItemRequest
    from agent.service.errors import AgentServiceError
    from agent.work_item_chat import WorkItemChat

    research_calls = []

    async def fail_if_researched(self, *args, **kwargs):
        research_calls.append(args)
        pytest.fail("Clarify phase must not trigger research")

    question = dict(question="首要优化方向是哪一项？", options=["画面与页面", "玩法与关卡", "性能"], default="画面与页面")
    seen_enums = []

    async def ask(system, data, *, stage, schema, allocation=None):
        if stage == "triage":
            seen_enums.append(list(schema["properties"]["action"]["enum"]))
            if "ask_user" in schema["properties"]["action"]["enum"]:
                return json.dumps(dict(
                    action="ask_user",
                    project_diagnosis="这是一个 2D Canvas 小游戏，当前页面较简陋。",
                    questions=[question],
                    research_plan=None,
                    reason="需求宽泛，先确认方向",
                )), {}
            return json.dumps(dict(
                action="plan_directly",
                project_diagnosis="这是一个 2D Canvas 小游戏，方向已明确为优化页面。",
                questions=[],
                research_plan=None,
                reason="方向明确，直接出方案",
            )), {}
        assert stage == "plan"
        return json.dumps(dict(
            applications={},
            steps=[dict(task="重做页面布局与清晰 HUD", check="首屏无模糊汉字与重复文案")],
            non_goals=["不改动无关物理碰撞结构"],
            visual_criteria=["菜单文字清晰无裁切"],
            trial="打开 index.html 试玩",
            allowed_paths=["."],
            verification_command="",
            questions=[],
        )), {}

    monkeypatch.setattr(WorkItemChat, "research", fail_if_researched)
    monkeypatch.setattr("agent.project_planning._ask", ask)
    setup_provider(monkeypatch, [])
    service, store = service_at(tmp_path)
    try:
        repo = tmp_path / "repo"
        repo.mkdir()
        (repo / "README.md").write_text("# Demo\n")
        import subprocess
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.email", "t@localhost"], cwd=repo, check=True)
        subprocess.run(["git", "add", "."], cwd=repo, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)
        store.upsert_workspace("t", "ws-demo", path=str(repo))
        item = store.create_work_item("t", "u", "broad", "优化一下这款游戏")

        clarify_run = await service.start_run(StartRunRequest(
            "t", "u", item.session_id, "plan-clarify", "优化一下这款游戏", origin_planet="sun",
            metadata={"project_plan": {"task_id": item.task_id, "research": True, "skills": False, "examples": False}},
        ))
        async for _ in service.stream_events(EventStreamRequest(
                tenant_id="t", user_id="u", session_id=item.session_id, request_id="ev1", run_id=clarify_run.run_id)):
            pass
        detail = await service.get_work_item(WorkItemLookupRequest("t", "u", "look1", item.task_id))
        assert not research_calls
        assert detail.plan_status == "COMPLETED"
        assert detail.plan_phase == "clarify"
        assert len(detail.plan_questions) == 1 and detail.plan_questions[0].question == question["question"]

        with pytest.raises(AgentServiceError, match="先回答方向问题"):
            await service.confirm_work_item(ConfirmWorkItemRequest(
                "t", "u", "confirm-clarify", item.task_id, "ws-demo", detail.plan_text,
                (".",), "", False, plan_run_id=detail.plan_run_id,
            ))

        plan_run = await service.start_run(StartRunRequest(
            "t", "u", item.session_id, "plan-after-clarify", "优化一下这款游戏\n- 画面与页面", origin_planet="sun",
            metadata={"project_plan": {"task_id": item.task_id, "research": False, "skills": False,
                                       "examples": False, "clarified": True}},
        ))
        async for _ in service.stream_events(EventStreamRequest(
                tenant_id="t", user_id="u", session_id=item.session_id, request_id="ev2", run_id=plan_run.run_id)):
            pass
        detail2 = await service.get_work_item(WorkItemLookupRequest("t", "u", "look2", item.task_id))
        assert "ask_user" in seen_enums[0] and "ask_user" not in seen_enums[1]
        assert detail2.plan_phase == "plan"
        assert "不做什么" in detail2.plan_text and "视觉与界面验收" in detail2.plan_text
    finally:
        await service.close()


@pytest.mark.parametrize("action", ["clarify", "pause"])
async def test_review_preserves_draft_without_dispatch(action, monkeypatch, tmp_path):
    from agent import project_cloud, project_planning
    from agent.service.contracts import ConfirmWorkItemRequest
    from agent.service.errors import AgentServiceError

    question = "请确认音频来源" + "。" * 210 + "是否允许使用本地文件？"

    async def ask(system, data, *, stage, **kwargs):
        if stage == "triage":
            return json.dumps(dict(action="plan_directly", project_diagnosis="本地游戏", reason="无需搜索")), {}
        if stage == "skills":
            return '{"skills":[],"public_skill":"","facts":[]}', {}
        if stage == "plan":
            return json.dumps(dict(applications={}, allowed_paths=["."],
                                   steps=[dict(task="制作赛道", check="能进入比赛")])), {}
        assert stage == "flash_review"
        return json.dumps(dict(reason="存在音频来源分歧", findings=[dict(
            detail="音频来源", criterion="goal", evidence="proposal",
            risk="data_loss" if action == "pause" else "none",
        )])), {}

    async def coordinate(*args, **kwargs):
        assert kwargs["stage"] == "coordination" and action == "clarify"
        return json.dumps(dict(action=action, reason="需要用户取舍", next_check=question,
                               evidence_refs=["proposal"], acceptance_ids=["goal"])), {}

    monkeypatch.setattr(project_planning, "_ask", ask)
    monkeypatch.setattr(project_cloud, "ask", coordinate)
    setup_provider(monkeypatch, [])
    service, store = service_at(tmp_path)
    try:
        item = store.create_work_item("t", "u", "review", "做一款赛车游戏")
        run = await service.start_run(StartRunRequest(
            "t", "u", item.session_id, "review", item.original_text, origin_planet="sun",
            metadata={"project_plan": dict(task_id=item.task_id, research=False, skills=False, examples=False,
                                          planner="local", flash_design_review=True, public_topic="赛车游戏")},
        ))
        async for _ in service.stream_events(EventStreamRequest(
                tenant_id="t", user_id="u", session_id=item.session_id, request_id="ev", run_id=run.run_id)):
            pass
        lookup = WorkItemLookupRequest("t", "u", "check", item.task_id)
        detail = await service.get_work_item(lookup)
        assert detail.plan_status == "COMPLETED" and detail.plan_phase == action
        assert "制作赛道" in detail.plan_text and not detail.plan_paths
        assert not detail.runs
        next_step = await service.work_item_next_action(lookup)
        assert next_step.waiting_decision
        from agent.work_item_chat import WorkItemChat
        chat = WorkItemChat(store, "t", "u", "status", "现在进展怎么样")
        status = await chat.handle(None, "status", item.task_id, chat.candidates())
        assert next_step.next_action in status
        if action == "clarify":
            assert question in detail.plan_text and question in next_step.next_action
        with pytest.raises(AgentServiceError, match="先回答方向问题|派工已暂停"):
            await service.confirm_work_item(ConfirmWorkItemRequest(
                "t", "u", "confirm", item.task_id, "workspace", detail.plan_text,
                (".",), "", False, plan_run_id=run.run_id,
            ))
    finally:
        await service.close()


async def test_research_rework_bounded_to_one_attempt_and_persists_events(monkeypatch, tmp_path):
    from agent import project_research as research

    collected_plans = []

    async def collect(topic, **kwargs):
        collected_plans.append((topic, kwargs.get("research_plan")))
        return research.ResearchPacket(topic=topic, facts=[research.EvidenceFact(
            fact=f"调研资料第{len(collected_plans)}轮", quote="真实引文",
            url=f"https://example.org/doc-{len(collected_plans)}",
            kind="web", version="1", accessed_at="2026-12-30",
        )])

    async def review(topic, **kwargs):
        return research.ReviewOutput(accepted_ids=[1], covered_goals=["G1"]), {}, "qwen"

    design_calls = 0

    async def ask(system, data, *, stage, schema, allocation=None):
        nonlocal design_calls
        if stage == "triage":
            return json.dumps(dict(
                action="research_and_plan", project_diagnosis="2D 网页游戏", questions=[], reason="用户勾选调研",
                research_plan=dict(
                    public_topic="HTML5 2D 像素游戏 UI 排版",
                    goals=["高清 HUD 与菜单叠加"],
                    search_angles=["HTML5 canvas DOM HUD overlay"],
                    out_of_scope=["Unity", "Unreal", "3D HDRP"],
                    acceptance_criteria=["覆盖 2D 网页 UI 方案"],
                ),
            )), {}
        assert stage == "plan"
        design_calls += 1
        if design_calls == 1:
            assert "action" in schema["properties"]
            return json.dumps(dict(
                action="re_research",
                rejection_reason="首轮资料偏向桌面引擎，需聚焦 HTML5 像素游戏 DOM UI",
                revised_research_plan=dict(
                    public_topic="HTML5 像素游戏高清 DOM HUD 覆盖层",
                    goals=["避免低分辨率 Canvas 模糊字体"],
                    search_angles=["pixel art game crisp DOM UI overlay"],
                    out_of_scope=["Unity", "Unreal", "3D"],
                    acceptance_criteria=["明确 Canvas 与 DOM 分层做法"],
                ),
                proposal=None,
            )), {}
        # Second design call must NOT allow rejecting research again (bounded to 1 rework)
        assert "action" not in schema["properties"]
        assert "调研资料第2轮" in json.dumps(data["已有调研"], ensure_ascii=False)
        return json.dumps(dict(
            applications={},
            steps=[dict(task="将菜单与 HUD 移至高清 DOM 层", check="中文清晰无锯齿")],
            non_goals=["不引入四叉树或对象池"],
            visual_criteria=["首屏与游戏内无重复文案"],
            trial="打开 index.html 试玩",
            allowed_paths=["."],
            verification_command="",
            questions=[],
        )), {}

    setup_provider(monkeypatch, [])
    monkeypatch.setattr(research, "collect_topic_evidence", collect)
    monkeypatch.setattr(research, "_review_research_round", review)
    monkeypatch.setattr("agent.project_planning._ask", ask)
    service, store = service_at(tmp_path)
    try:
        item = store.create_work_item("t", "u", "rework", "美化2D网页游戏界面")
        run = await service.start_run(StartRunRequest(
            "t", "u", item.session_id, "plan-rework", "美化2D网页游戏界面", origin_planet="sun",
            metadata={"project_plan": {"task_id": item.task_id, "research": True, "skills": False,
                                       "examples": False, "clarified": True}},
        ))
        events = []
        async for ev in service.stream_events(EventStreamRequest(
                tenant_id="t", user_id="u", session_id=item.session_id, request_id="ev-rw", run_id=run.run_id)):
            events.append(ev.event_type)
        detail = await service.get_work_item(WorkItemLookupRequest("t", "u", "look-rw", item.task_id))
        assert detail.plan_status == "COMPLETED" and detail.plan_phase == "plan"
        assert design_calls == 2 and len(collected_plans) == 2
        assert collected_plans[0][1].out_of_scope == ["Unity", "Unreal", "3D HDRP"]
        assert collected_plans[1][0] == "HTML5 像素游戏高清 DOM HUD 覆盖层"
        for expected_event in ("project.triaging", "project.research_plan", "project.research_rework", "project.planned"):
            assert expected_event in events
        assert "不引入四叉树或对象池" in detail.plan_text
        dossier = research.load_research_dossier(tmp_path / "research-dossiers" / f"{item.task_id}.json")
        assert dossier["rework_attempt"] == 1
    finally:
        await service.close()


async def test_visual_baseline_diagnosis_degrades_gracefully(monkeypatch, tmp_path):
    from agent import project_research as research, visual_review

    (tmp_path / "index.html").write_text("<html><body>hello</body></html>")
    monkeypatch.setattr(visual_review, "capture_initial_web_screenshot_sync", lambda root, out: False)
    diag, path = await research.capture_visual_baseline_diagnosis(str(tmp_path), "abc123", cache_dir=tmp_path / "cache")
    assert diag == "" and path is None


def test_explore_project_profile_passes_previous_search_hits_to_next_round(monkeypatch, tmp_path):
    from agent import project_planning as pp, project_research as pr

    lines = [f"// line {i} padding content for large repo testing" for i in range(1, 1100)]
    lines[1050] = "function UniqueMarkerRenderHud() { return 'found-hud-code'; }"
    (tmp_path / "index.html").write_text("\n".join(lines), encoding="utf-8")
    profile = pr.inspect_project_profile(str(tmp_path), "修复 HUD", byte_budget=4096)
    assert profile["summary"]["full_source_included"] is False

    seen_payloads: list[dict] = []

    async def fake_ask(prompt, data, *, stage, schema, **kwargs):
        seen_payloads.append(data)
        if len(seen_payloads) == 1:
            return json.dumps({"action": "search_text", "query": "UniqueMarkerRenderHud", "reason": "定位 HUD"}), {}
        if len(seen_payloads) == 2:
            clues = data.get("已获得线索") or []
            assert any("index.html:1051" in c.get("result", "") and "UniqueMarkerRenderHud" in c.get("result", "") for c in clues), clues
            return json.dumps({"action": "read_file", "path": "index.html", "start_line": 1048, "end_line": 1055, "reason": "读上下文"}), {}
        clues = data.get("已获得线索") or []
        assert any("found-hud-code" in c.get("result", "") for c in clues), clues
        return json.dumps({"action": "done", "reason": "已定位完成"}), {}

    monkeypatch.setattr(pp, "_ask", fake_ask)
    enriched, calls = asyncio.run(pp.explore_project_profile(str(tmp_path), "修复 HUD", profile, planner="local"))
    assert len(calls) == 3
    assert any("found-hud-code" in v for v in enriched["files"].values())


async def test_revise_plan_rejects_foreign_previous_plan_run_id(monkeypatch, tmp_path):
    from agent.runtime_store.errors import DurableStoreError
    from agent.service.contracts import CreateWorkItemRequest, EventStreamRequest, StartRunRequest
    from agent.work_item_chat import WorkItemChat
    from tests.test_ha_r1_harness import setup_provider
    from tests.test_work_items import service_at

    async def fake_ask(system, data, *, stage, schema, **kwargs):
        if stage == "skills":
            return '{"skills":[],"public_skill":"","facts":[]}', {}
        return '{"goal":"TOP_SECRET_PLAN_A","applications":{},"steps":[{"task":"仅属于A","check":"ok"}],"trial":"open"}', {}

    monkeypatch.setattr("agent.project_planning._ask", fake_ask)
    setup_provider(monkeypatch, [])
    service, store = service_at(tmp_path)
    try:
        item_a = await service.create_work_item(CreateWorkItemRequest("t", "u1", "c-a", "秘密项目 A"))
        item_b = await service.create_work_item(CreateWorkItemRequest("t", "u1", "c-b", "普通项目 B"))
        item_other = await service.create_work_item(CreateWorkItemRequest("t", "u2", "c-c", "别人项目 C"))

        plan_a = await service.start_run(StartRunRequest(
            tenant_id="t", user_id="u1", session_id=item_a.session_id,
            request_id="plan-a", request_text="为项目 A 做方案", origin_planet="sun",
            metadata={"project_plan": {"task_id": item_a.task_id}},
        ))
        async for _ in service.stream_events(EventStreamRequest(
            tenant_id="t", user_id="u1", session_id=item_a.session_id, request_id="ev-a", run_id=plan_a.run_id,
        )):
            pass

        # Owner of item A can read plan A
        text_a = store.read_work_item_plan_text("t", "u1", item_a.task_id, plan_a.run_id)
        assert "仅属于A" in text_a

        # Item B (same user, different item) MUST be rejected
        with pytest.raises(DurableStoreError):
            store.read_work_item_plan_text("t", "u1", item_b.task_id, plan_a.run_id)

        # Another user MUST be rejected
        with pytest.raises(DurableStoreError):
            store.read_work_item_plan_text("t", "u2", item_other.task_id, plan_a.run_id)
        with pytest.raises(DurableStoreError):
            store.read_work_item_plan_text("t", "u2", item_a.task_id, plan_a.run_id)

        # WorkItemChat.plan rejects foreign previous_plan_run_id BEFORE touching item B's work_item_plans
        chat = WorkItemChat(
            store, "t", "u1", "run-b-attack", "更新方案",
            plan_request={"task_id": item_b.task_id, "previous_plan_run_id": plan_a.run_id, "revise_plan": True},
        )
        with pytest.raises(DurableStoreError):
            await chat.plan(SimpleNamespace(session_id=item_b.session_id, cancellation_view=None), item_b.task_id)
        assert store.work_item_plan("t", "u1", item_b.task_id) == ""
    finally:
        await service.close()
        store.close()


async def test_revise_plan_passes_previous_plan_to_design_stage(monkeypatch, tmp_path):
    from agent.service.contracts import CreateWorkItemRequest, EventStreamRequest, StartRunRequest
    from tests.test_ha_r1_harness import setup_provider
    from tests.test_work_items import service_at

    seen_stages: list[tuple[str, dict]] = []

    async def fake_ask(system, data, *, stage, schema, **kwargs):
        seen_stages.append((stage, data if isinstance(data, dict) else {}))
        if stage == "triage":
            return json.dumps({
                "action": "plan_directly",
                "project_diagnosis": "已有项目结构清晰",
                "reason": "按用户意见调整原方案",
            }), {}
        if stage == "skills":
            return '{"skills":[],"public_skill":"","facts":[]}', {}
        return json.dumps({
            "goal": "更新后的方案",
            "applications": {},
            "steps": [
                {"task": "保留第一步", "check": "检查一"},
                {"task": "保留第二步", "check": "检查二"},
            ],
            "trial": "open",
            "allowed_paths": ["."],
            "verification_command": "",
            "questions": [],
        }), {}

    monkeypatch.setattr("agent.project_planning._ask", fake_ask)
    setup_provider(monkeypatch, [])
    service, store = service_at(tmp_path)
    try:
        item = await service.create_work_item(CreateWorkItemRequest("t", "u1", "c-rev", "原计划任务"))
        plan1 = await service.start_run(StartRunRequest(
            tenant_id="t", user_id="u1", session_id=item.session_id,
            request_id="plan-1", request_text="原计划任务", origin_planet="sun",
            metadata={"project_plan": {"task_id": item.task_id, "research": False, "skills": False, "examples": False, "clarified": True}},
        ))
        async for _ in service.stream_events(EventStreamRequest(
            tenant_id="t", user_id="u1", session_id=item.session_id, request_id="ev-1", run_id=plan1.run_id,
        )):
            pass

        seen_stages.clear()
        plan2 = await service.start_run(StartRunRequest(
            tenant_id="t", user_id="u1", session_id=item.session_id,
            request_id="plan-2", request_text="删除第三步，其他保持不变", origin_planet="sun",
            metadata={"project_plan": {
                "task_id": item.task_id, "research": False, "skills": False, "examples": False,
                "clarified": True, "revise_plan": True, "previous_plan_run_id": plan1.run_id,
            }},
        ))
        async for _ in service.stream_events(EventStreamRequest(
            tenant_id="t", user_id="u1", session_id=item.session_id, request_id="ev-2", run_id=plan2.run_id,
        )):
            pass

        triage_data = next(d for st, d in seen_stages if st == "triage")
        plan_data = next(d for st, d in seen_stages if st == "plan")
        assert "保留第一步" in triage_data.get("原方案", "")
        assert "保留第一步" in plan_data.get("上一版方案（按用户补充修改）", "")
        assert [st for st, _ in seen_stages] == ["triage", "plan"]
    finally:
        await service.close()
        store.close()


def test_visual_check_action_requires_non_empty_target_for_click_and_key():
    from pydantic import ValidationError
    from agent.project_planning import VisualCheckAction

    assert VisualCheckAction(kind="wait", target="").kind == "wait"
    assert VisualCheckAction(kind="click", target="Start").target == "Start"
    for kind in ("click", "key"):
        with pytest.raises(ValidationError):
            VisualCheckAction(kind=kind, target="")
        with pytest.raises(ValidationError):
            VisualCheckAction(kind=kind, target="   ")


@pytest.mark.parametrize("extra", [False, True])
async def test_optional_tool_recommendations_only_render_missing_tools(monkeypatch, extra):
    from agent.project_planning import Proposal
    from pydantic import ValidationError

    data = {"applications": {}, "steps": [{"task": "完善光照", "check": "出现阴影"}], "trial": "查看场景"}
    assert not Proposal.model_validate(data).recommended_tools
    installed = [{"name": "godot", "version": "4.8"}]
    engine = dict(name="Godot", kind="engine", reason="更新光照", install_hint="brew install godot", fallback="手绘")
    blender = dict(name="Blender", kind="asset_tool", reason="制作模型", install_hint="brew install --cask blender",
                   fallback="原生网格")
    assert len(Proposal.model_validate(dict(data, recommended_tools=[engine, blender, blender])).recommended_tools) == 3
    with pytest.raises(ValidationError):
        Proposal.model_validate(dict(data, recommended_tools=[blender] * 4))
    with pytest.raises(ValidationError):
        Proposal.model_validate(dict(data, recommended_tools=[dict(blender, kind="unknown")]))

    async def generate(system, payload, *, schema, **kwargs):
        assert "installed_tools" in system and payload["项目画像"]["summary"]["installed_tools"] == installed
        assert "recommended_tools" not in schema["required"]
        return json.dumps(dict(data, recommended_tools=[engine, blender] if extra else [engine])), {}

    monkeypatch.setattr("agent.project_planning._ask", generate)
    text, _ = await make_plan(
        SimpleNamespace(goal="改进场景", next_step="", repository_root=""), public_topic="", allow_flash=False,
        use_skills=False, use_examples=False, profile={"summary": {"installed_tools": installed}}, compact=True,
    )
    assert "brew install godot" not in text
    assert ("建议安装的工具（可选，不装也可直接开工）" in text) == extra
    if extra:
        assert all(s in text for s in ("Blender", "asset_tool", "制作模型", "brew install --cask blender", "原生网格"))


@pytest.mark.parametrize("trial", [{}, {"trial": "  "}, {"trial": "打开应用"}])
async def test_optional_trial_and_cloud_design_receipts(monkeypatch, trial):
    from agent import project_planning as pp

    requests = []

    async def ask(system, data, **kwargs):
        assert "trial" in system and "最短试用步骤" in system
        requests.append(data)
        proposal = dict(applications={}, steps=[dict(task="启动", check="看到首页")], **trial)
        if len(requests) == 1:
            del proposal["steps"]
            proposal["applications"] = {"/Users/private/secret": []}
        return json.dumps(dict(action="plan", proposal=proposal)), dict(charge_id=len(requests), upper_micro_cny=10)

    monkeypatch.setattr(pp.project_cloud, "ask", ask)
    text, calls = await make_plan(
        SimpleNamespace(goal="显示首页", repository_root="", next_step=""), public_topic="", allow_flash=False,
        planner=pp.DEEPSEEK_MODEL, use_skills=False, use_examples=False, can_reject_research=True,
        profile={"summary": {}},
    )
    assert len(requests) == 2 and "proposal.steps" in requests[1]["上次失败"]
    assert "修正要求" in requests[1] and "/Users/private" not in str(requests[1])
    assert [c["charge_id"] for c in calls] == [1, 2] and sum(c["upper_micro_cny"] for c in calls) == 20
    assert calls[1]["corrected_after"] == requests[1]["上次失败"]
    assert ("实际试用" in text) == bool(trial.get("trial", "").strip())


@pytest.mark.parametrize("first,reason", [
    ("{", "JSON"), ('{"action":"plan_directly","reason":"明确"}', "project_diagnosis"),
    ('{"action":"ask_user","project_diagnosis":"需澄清","reason":"方向"}', "direction question"),
])
async def test_cloud_triage_corrects_once(monkeypatch, first, reason):
    from agent import project_planning as pp
    requests, calls = [], []

    async def ask(system, data, **kwargs):
        requests.append(data)
        reply = first if len(requests) == 1 else '{"action":"plan_directly","project_diagnosis":"明确","reason":"可执行"}'
        return reply, {"charge_id": len(requests)}

    monkeypatch.setattr(pp.project_cloud, "ask", ask)
    decision, receipt = await pp.triage_and_brief("修改标题", {}, planner=pp.DEEPSEEK_MODEL,
                                                requested_research=False, calls=calls)
    assert decision.action == "plan_directly" and len(requests) == 2
    assert reason in requests[1]["上次失败"] and "修正要求" in requests[1]
    assert [c["charge_id"] for c in calls] == [1, 2] and receipt == calls[1]


@pytest.mark.parametrize("stage", ["design", "triage"])
@pytest.mark.parametrize("error", [None, httpx.ConnectError("offline"), ValueError("budget exhausted")])
async def test_cloud_correction_is_bounded_and_only_for_output(monkeypatch, stage, error):
    from agent import project_planning as pp
    requests = []

    async def ask(system, data, **kwargs):
        requests.append(data)
        if error:
            raise error
        return "{", {}

    monkeypatch.setattr(pp.project_cloud, "ask", ask)
    with pytest.raises(type(error) if error else pp.ModelOutputError, match=str(error) if error else "已自动修正一次.*JSON"):
        if stage == "design":
            await pp.design({"技能": {}, "在线资料": []}, planner="kimi-k3")
        else:
            await pp.triage_and_brief("修改标题", {}, planner="kimi-k3", requested_research=False)
    assert len(requests) == (1 if error else 2)


@pytest.mark.parametrize("field", ["criterion", "evidence"])
@pytest.mark.parametrize("corrected", [True, False])
async def test_design_review_corrects_unknown_references_before_coordination(monkeypatch, field, corrected):
    from agent import project_planning as pp
    requests, calls = [], []

    async def ask(system, data, *, schema, stage, allocation):
        assert stage == "flash_review"
        props = schema["$defs"]["Finding"]["properties"]
        assert props["criterion"]["enum"] == [*data["验收条件"], ""]
        assert props["evidence"]["enum"] == ["material", "proposal"]
        requests.append(data)
        finding = dict(detail="需要试用", criterion="trial", evidence="material", risk="none")
        if len(requests) == 1 or not corrected:
            finding[field] = "/Users/private/invalid"
        return json.dumps(dict(findings=[finding], reason="复审")), {"charge_id": len(requests)}

    monkeypatch.setattr(pp, "_ask", ask)
    material = {"目标": "做一个带剧情的游戏"}
    plan = pp.Proposal(applications={}, steps=[dict(task="启动", check="有标题")])
    turn = pp.review_design(material, plan.model_dump(), calls=calls)
    if corrected:
        review, _ = await turn
        context = pp.planning_context(material, plan, review)
        assert context.findings[0].criterion == "trial"
    else:
        with pytest.raises(pp.ModelOutputError, match="已自动修正一次"):
            await turn
    assert len(requests) == 2 and [c["charge_id"] for c in calls] == [1, 2]
    assert f"findings[0].{field}" in requests[1]["上次失败"]
    assert "/Users/private" not in str(requests[1])


async def test_cloud_exploration_repairs_missing_target_before_read(monkeypatch, tmp_path):
    from agent import project_planning as pp
    (tmp_path / "app.py").write_text("title = 'demo'")
    requests = []

    async def ask(system, data, **kwargs):
        requests.append(data)
        return ('{"action":"read_file"}' if len(requests) == 1 else '{"action":"read_file","path":"app.py"}'), {}

    monkeypatch.setattr(pp.project_cloud, "ask", ask)
    result, calls = await pp.explore_project_profile(
        str(tmp_path), "查看入口", {"summary": {"full_source_included": False}}, planner="kimi-k3", max_rounds=1,
    )
    assert len(calls) == 2 and "path" in requests[1]["上次失败"]
    assert "demo" in result["files"]["app.py"]


async def test_work_corrects_only_invalid_stages_and_keeps_receipts(monkeypatch):
    from agent import project_planning as pp
    from unittest.mock import AsyncMock
    search = AsyncMock(return_value=([], [], [], []))
    monkeypatch.setattr(pp, "research", search)
    monkeypatch.setattr(pp, "merged_skills", lambda root: {"ui": SimpleNamespace(body="private", description="UI")})
    replies = {
        "skills": ['{"skills":["ui"],"public_skill":"","facts":[]}'],
        "flash_research": ["{}", research_reply()],
        "skill_notes": ['{"ui":null}', '{"ui":"清晰层级"}'],
        "flash_design": ['{"applications":{"ui":"突出标题"},"steps":[{"task":"标题","check":"清晰"}]}'],
        "flash_review": ['{"reason":"复审","findings":[{"detail":"层级","criterion":"goal","risk":"none","evidence":"proposal"}]}'],
    }
    stages = []

    async def ask(system, data, *, stage, **kwargs):
        if stage in stages:
            assert "上次失败" in data
        stages.append(stage)
        if stage == "coordination":
            props = kwargs["schema"]["properties"]
            assert "goal" in props["acceptance_ids"]["items"]["enum"]
            assert "proposal" in props["evidence_refs"]["items"]["enum"]
            wrong = stages.count(stage) == 1
            raw = json.dumps(dict(action="prototype", reason="验证", next_check="标题",
                                  evidence_refs=["proposal"], acceptance_ids=["invented" if wrong else "goal"]))
        else:
            raw = replies[stage].pop(0)
        return raw, {"stage": stage, "charge_id": len(stages)}

    monkeypatch.setattr(pp, "_ask", ask)
    monkeypatch.setattr(pp.project_cloud, "ask", ask)
    text, calls = await pp.make_plan(SimpleNamespace(goal="美化标题", repository_root="", next_step=""),
                                     public_topic="标题", allow_flash=True, profile={"summary": {}})
    assert "prototype" in text and search.await_count == 1
    assert stages == ["skills", "flash_research", "flash_research", "skill_notes", "skill_notes",
                      "flash_design", "flash_review", "coordination", "coordination"]
    assert [c["charge_id"] for c in calls] == list(range(1, 10))


async def test_work_exhausted_correction_reports_contract_failure_without_dispatch(monkeypatch, tmp_path):
    from unittest.mock import AsyncMock

    ask = AsyncMock(return_value=("{}", {}))
    monkeypatch.setattr("agent.project_planning._ask", ask)
    setup_provider(monkeypatch, [])
    service, store = service_at(tmp_path)
    try:
        item = store.create_work_item("t", "u", "new", "设计一个计数器")
        run = await service.start_run(StartRunRequest(
            "t", "u", item.session_id, "plan", item.original_text, origin_planet="sun",
            metadata={"project_plan": {"task_id": item.task_id, "research": False, "skills": False, "examples": False}},
        ))
        async for _ in service.stream_events(EventStreamRequest(
                tenant_id="t", user_id="u", session_id=item.session_id, request_id="events", run_id=run.run_id)):
            pass
        failure = json.loads(store.read_run_snapshot("t", run.run_id).terminal_event.payload_json)
        assert ask.await_count == 2 and failure["failure_code"] == "MODEL_OUTPUT_INVALID", failure
        assert "修正一次" in failure["failure_detail"] and "project_diagnosis" in failure["failure_detail"]
        detail = await service.get_work_item(WorkItemLookupRequest("t", "u", "lookup", item.task_id))
        assert not detail.runs
    finally:
        await service.close()
