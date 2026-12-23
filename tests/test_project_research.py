import asyncio
import io
from types import SimpleNamespace

import httpx
from PIL import Image
import pytest

from agent import desktop_trial, project_planning as planning, project_research as research, skills
from agent.runtime_store.contracts import WorkItemRecord


def image():
    buf = io.BytesIO()
    Image.new("RGB", (80, 50), "blue").save(buf, "PNG")
    return buf.getvalue()


def work(root):
    return WorkItemRecord("a", "s", "idea", "PRIVATE 冷色", "", None, "", "", "", str(root),
                          "ws", ("index.html",), True, "verify")


def choice():
    return dict(relevance="同类界面", scene="商店", observation="深蓝", decision="借鉴", reason="分层", check="蓝底价格可辨")


def test_local_board_through_assignment_and_review(monkeypatch, tmp_path):
    monkeypatch.setattr(skills, "_loaded", {})
    (tmp_path/"index.html").write_text("existing")
    refs = tmp_path/"references"
    refs.mkdir()
    (refs/"blue.png").write_bytes(image())
    (refs/"dup.png").write_bytes(image())
    (refs/"bad.png").write_bytes(b"broken")
    (refs/"aaa.png").symlink_to(tmp_path/"index.html")
    def no_search(*args):
        pytest.fail("Private project should not search")
    monkeypatch.setattr(research.DuckDuckGoSearchProvider, "available", no_search)
    async def vision(raw, mime, prompt, **kwargs):
        assert "冷色" in prompt and raw == image()
        return choice(), {}
    monkeypatch.setattr(research, "local_vision", vision)
    async def ask(system, data, *, stage, schema):
        if stage == "assignment" and not data["计划"]:
            return '{"action":"plan","reason":"需要审图"}', {}
        if stage == "skills":
            assert data["项目节选"]["index.html"] == "existing"
            return '{"skills":[],"public_skill":"","facts":[]}', {}
        if stage == "plan":
            assert len(data["视觉参考板"]) == 1
            assert data["视觉参考板"][0]["check"] == "蓝底价格可辨"
            return '{"goal":"demo","applications":{},"steps":[{"task":"edit","check":"price"}],"trial":"open"}', {}
        assert "蓝底价格可辨" in data["计划"] and "references/blue.png" in data["计划"]
        return '{"action":"dispatch","reason":"ok","brief":"build"}', {}
    monkeypatch.setattr(planning, "_ask", ask)
    decision, plan, calls = asyncio.run(planning.decide_assignment(work(tmp_path), ["index.html"], ""))
    assert plan.startswith("PRIVATE 冷色\n")
    assert decision.brief == plan
    assert decision.action == "dispatch" and "未选用技能" in plan and "bad.png 未读图" in plan
    assert calls[2]["stage"] == "reference" and not (tmp_path/"skills").exists()

    async def review(raw, mime, prompt, **kwargs):
        assert "蓝底价格可辨" in prompt and raw == b"candidate"
        return dict(action="fix", finding="价格不可见", check="显示价格"), {}
    monkeypatch.setattr(desktop_trial, "local_vision", review)
    (tmp_path/"candidate.png").write_bytes(b"candidate")
    trial = dict(evidence=dict(purchase=dict(frame="candidate.png")), sha256="test")
    assert asyncio.run(desktop_trial.assess(tmp_path, trial, {}, design=plan))["purchase"]["action"] == "fix"


def test_public_reads_only_named_hosts_and_distinguishes_snippets(tmp_path, monkeypatch):
    monkeypatch.setattr(research.DuckDuckGoSearchProvider, "available", lambda self: True)
    async def search(self, query, **kwargs):
        assert query.startswith("public ") and "PRIVATE" not in query
        urls = ["https://github.com/org/proj/blob/main/cards/SKILL.md",
                "https://example.com/SKILL.md"] if "github" in query else []
        return SimpleNamespace(sources=[dict(title="cards", url=url, snippet="only hint") for url in urls])
    monkeypatch.setattr(research.DuckDuckGoSearchProvider, "search", search)
    monkeypatch.setattr(research, "public_proxy", lambda: None)
    def respond(request):
        assert "PRIVATE" not in str(request.url)
        if request.url.host == "raw.githubusercontent.com":
            assert request.url.path == "/org/proj/main/cards/SKILL.md"
            return httpx.Response(200, text="---\nname: cards\ndescription: test\n---\nunique-body")
        pytest.fail("Unexpected HTTP source")
    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw:client(transport=httpx.MockTransport(respond), **kw))
    monkeypatch.delenv("TSAGENT_REFERENCE_BROWSER", raising=False)
    sources, _, board, _ = asyncio.run(research.research("public"))
    assert sources[0]["excerpt"] == "unique-body" and sources[1]["type"] == "技能线索"
    assert "excerpt" not in sources[1] and not board
    assert not list(tmp_path.iterdir())


def test_empty_search_keeps_no_visual_claim(monkeypatch):
    monkeypatch.setattr(research.DuckDuckGoSearchProvider, "available", lambda self: False)
    monkeypatch.delenv("TSAGENT_REFERENCE_BROWSER", raising=False)
    refs, notes, board, calls = asyncio.run(research.research("public"))
    assert not (refs or board or calls)
    assert "未配置" in str(notes) and "没有读到参考画面" in research.board_text(board)


def test_context_reaches_behavior_beyond_styles(tmp_path):
    (tmp_path/"index.html").write_text(
        "/* theme */\n"*850 + '<button onclick="pay()">购买</button>\n余额按 2% 结算\n'
        + "\n"*30 + "function pay(){\nwallet -= price;\n}")
    context = research.project_context(str(tmp_path), "强化购买和余额反馈")["index.html"]
    assert "余额按 2%" in context and "wallet -= price" in context


def test_saved_plan_review_sees_source_and_cannot_rewrite_brief(monkeypatch, tmp_path):
    (tmp_path/"index.html").write_text("余额按 2% 结算")
    async def ask(system, data, *, stage, schema):
        assert stage == "assignment" and "brief" not in schema["properties"]
        assert "2%" in data["项目节选"]["index.html"]
        assert data["计划"] == "改用 7%"
        return '{"action":"hold","reason":"未经授权更改利率"}', {}
    monkeypatch.setattr(planning, "_ask", ask)
    decision, _, _ = asyncio.run(planning.decide_assignment(
        work(tmp_path), ["index.html"], "", saved_plan="改用 7%"))
    assert decision.action == "hold" and decision.brief == ""



@pytest.mark.parametrize("enlarged", [True, False])
def test_browser_preview_not_grid(monkeypatch, enlarged):
    from agent import visual_browser
    from contextlib import asynccontextmanager
    @asynccontextmanager
    async def session(_):
        yield object()
    monkeypatch.setattr(visual_browser,"chrome_session",session)
    monkeypatch.setenv("TSAGENT_REFERENCE_BROWSER","chrome")
    monkeypatch.setattr(research.DuckDuckGoSearchProvider,"available",lambda self:False)
    async def frames(desktop, query, goal, folder):
        assert query == goal == "paper shop"
        (folder/"preview.png").write_bytes(image())
        return dict(url=visual_browser.image_search_url(query), outcome="preview",
                    frames={"preview": desktop_trial.digest(image())})
    async def vision(raw, *args, **kw):
        return dict(choice(), enlarged=enlarged, relevance="无关"), {}
    monkeypatch.setattr(visual_browser,"search_window",frames)
    monkeypatch.setattr(research,"local_vision",vision)
    _, notes, board, calls = asyncio.run(research.research("paper shop"))
    assert len(calls) == 1
    if enlarged:
        assert board[0]["decision"] == "舍弃"
    else:
        assert not board and "未确认打开单图" in str(notes)


def test_browser_uses_fresh_grid_and_stops_on_challenge(tmp_path, monkeypatch):
    from agent import visual_browser as vb
    desktop = SimpleNamespace(frame=image(),digest="")
    actions = []
    async def execute(action,args,ws):
        actions.append(action)
        if action == "desktop.observe":
            desktop.digest = args["path"]
        else:
            assert args["observation"] == "grid.png" and action=="desktop.scroll"
    desktop.execute = execute
    picks=iter(["scroll","blocked"])
    async def vision(*args, **kwargs):
        return dict(action=next(picks),x=500,y=500,reason="example"),{}
    monkeypatch.setattr(vb,"local_vision",vision)
    record=dict(frames={},picks=[])
    assert asyncio.run(vb.browse(desktop,None,"goal",record,tmp_path)) is None
    assert actions.count("desktop.scroll")==1 and "desktop.click" not in actions


def test_browser_click_maps_screenshot_and_rechecks(tmp_path, monkeypatch):
    from agent import visual_browser as vb
    desktop = SimpleNamespace(frame=image(),digest="")
    clicks = []
    async def execute(action, args, workspace):
        if action == "desktop.observe":
            desktop.digest = args["path"]
        else:
            clicks.append((action,args))
    desktop.execute = execute
    async def pick(*a,**kw):
        return dict(action="preview", x=500, y=600, reason="shop"), {}
    monkeypatch.setattr(vb,"local_vision",pick)
    record = dict(frames={},picks=[])
    assert asyncio.run(vb.browse(desktop,None,"goal",record,tmp_path)) == image()
    assert clicks == [("desktop.click",dict(x=40,y=30,observation="grid.png"))]
    assert record["frames"]["preview"] == "preview.png"
    with pytest.raises(ValueError):
        vb.pointer(vb.Pick(action="preview",x=500,y=0,reason="outside"), (80,50))


def test_image_search_terms_are_independent_and_encoded():
    from urllib.parse import parse_qs, urlsplit
    from agent.visual_browser import image_search_url, search_terms

    terms = search_terms(["RPG shop", "RPG shop\n\n---\n\n价格 + UI & cards"])
    assert terms == ["RPG shop", "价格 + UI & cards"]
    url = urlsplit(image_search_url(terms[1]))
    assert (url.netloc, url.path) == ("www.google.com", "/search")
    assert parse_qs(url.query) == {"q": [terms[1]], "udm": ["2"], "safe": ["active"]}


def test_simple_assignment_skips_research_and_planning(monkeypatch, tmp_path):
    stages = []

    async def ask(system, data, *, stage, schema):
        stages.append(stage)
        assert stage == "assignment" and not data["计划"]
        assert "PRIVATE" in data["目标"] and "idea" not in str(data)
        return '{"action":"dispatch","reason":"目标明确"}', {}

    monkeypatch.setattr(planning, "_ask", ask)
    item = work(tmp_path)
    decision, plan, _ = asyncio.run(planning.decide_assignment(item, ["index.html"], ""))
    assert decision.brief == item.goal and not plan and stages == ["assignment"]


def test_research_card_has_only_public_scope_and_flexible_queries(monkeypatch):
    async def ask(system, data, *, stage, schema):
        assert stage == "flash_research"
        assert set(data) == {"目标", "重点", "允许范围", "交付", "停止条件"}
        assert data["目标"] == "相册参考"
        return '{"tasks":[{"query":"家庭相册 排版","purpose":"层级","accept":"可见缩略图","reject":"无图"}]}', {}

    monkeypatch.setattr(planning, "_ask", ask)
    brief, _ = asyncio.run(planning.plan_research("相册参考"))
    assert [t.query for t in brief.tasks] == ["家庭相册 排版"]


def test_c1_c2_c3_c4_autonomous_research_pipeline(monkeypatch, tmp_path):
    """Verify Batch 3 (C1–C4):
    - C1: decomposes topic into mechanism/project/skill queries
    - C2: adapts strategy after round-1 empty hits
    - C3: snippet-only numbers stay in leads and never enter verified facts;
          invalid line citations are rejected; real full-text lines are preserved with version & quote
    - C4: real SKILL.md is inspected (purpose/limits/required_tools); templates are skipped; nothing installed
    """
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.setattr(research.DuckDuckGoSearchProvider, "available", lambda self: True)
    monkeypatch.setattr(research, "public_proxy", lambda: None)

    async def ddg_search(self, query, *, max_results=4):
        return SimpleNamespace(sources=[{
            "url": "https://blog.example.org/snippet-only",
            "title": "未读原文的博客",
            "snippet": "摘要宣称吞吐量提升 999%，但没有打开正文",
        }])

    monkeypatch.setattr(research.DuckDuckGoSearchProvider, "search", ddg_search)

    plan_calls = []

    async def fake_local(system, data, schema, *, stage, max_tokens=2048):
        if stage == "research_plan_r1":
            plan_calls.append((stage, list(data["previous_attempts"])))
            return schema.model_validate({
                "queries": [
                    {"kind": "mechanism", "terms": "hyper-rare-nonexistent-xyz-1", "strategy": "首轮精确机制词"},
                    {"kind": "project", "terms": "hyper-rare-nonexistent-xyz-2", "strategy": "首轮精确项目词"},
                    {"kind": "skill", "terms": "hyper-rare-nonexistent-xyz-3", "strategy": "首轮精确技能词"},
                ]
            }), {"stage": stage, "provider": "ollama"}
        if stage == "research_plan_r2":
            # C2: round 1 empty attempts must be fed back as observation
            plan_calls.append((stage, list(data["previous_attempts"])))
            assert any(a["source"] == "github" and a["hits"] == 0 for a in data["previous_attempts"])
            return schema.model_validate({
                "queries": [
                    {"kind": "mechanism", "terms": "agent orchestration", "strategy": "缩短关键词改英文"},
                    {"kind": "project", "terms": "personal agent runtime", "strategy": "换项目通用词"},
                    {"kind": "skill", "terms": "agent SKILL.md", "strategy": "换技能检索词"},
                ]
            }), {"stage": stage, "provider": "ollama"}
        if stage.startswith("inspect_skill:"):
            assert "template" not in data["path"].lower()
            return schema.model_validate({
                "purpose": "拆解复杂课题并核验来源出处",
                "limits": "仅限只读公开网页与开源仓库，不修改本地代码",
                "required_tools": ["web_search", "read_file"],
            }), {"stage": stage, "provider": "ollama"}
        if stage == "extract_facts":
            # Snippet-only URL must never appear in full-text materials
            material_urls = {m["url"] for m in data["materials"].values()}
            assert "https://blog.example.org/snippet-only" not in material_urls
            return schema.model_validate({
                "facts": [
                    {"source_id": 1, "line": 1, "fact": "协调器采用任务委派与独立核验机制", "relevance": "适合霄复用"},
                    {"source_id": 1, "line": 999, "fact": "编造的无效行号事实", "relevance": "应被机械拒收"},
                ],
                "gaps": ["尚未核实多机并发锁机制"],
            }), {"stage": stage, "provider": "ollama"}
        raise AssertionError(f"Unexpected stage: {stage}")

    monkeypatch.setattr(research, "_ask_local_research", fake_local)

    real_skill_md = (
        "---\nname: evidence-research\ndescription: Collect verifiable public evidence from docs\n---\n"
        "# Evidence Research Skill\n\nUse web_search and read_file to inspect primary documentation.\n"
        "Never install external packages or trust search snippets without opening the source text.\n"
    )
    template_skill_md = (
        "---\nname: template\ndescription: replace me\n---\n"
        "Insert <skill-name> instructions here.\n"
    )
    readme_md = (
        "Orchestrator delegates subtasks to isolated workers and verifies deliverables independently.\n"
        "Checkpoints persist stage state in SQLite for crash recovery.\n"
    )

    def respond(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if request.url.host == "api.github.com" and request.url.path == "/search/repositories":
            q = request.url.params.get("q", "")
            if "hyper-rare-nonexistent" in q:
                return httpx.Response(200, json={"items": []})
            return httpx.Response(200, json={"items": [{
                "full_name": "acme/agent-hub",
                "default_branch": "main",
                "license": {"spdx_id": "MIT"},
                "description": "Personal agent coordinator and skills",
                "pushed_at": "2026-12-01T00:00:00Z",
                "html_url": "https://github.com/acme/agent-hub",
            }]})
        if request.url.host == "api.github.com" and request.url.path == "/repos/acme/agent-hub/git/trees/main":
            return httpx.Response(200, json={
                "sha": "abcdef1234567890",
                "truncated": False,
                "tree": [
                    {"path": "README.md", "type": "blob"},
                    {"path": "templates/SKILL.md", "type": "blob"},
                    {"path": "examples/demo/SKILL.md", "type": "blob"},
                    {"path": "skills/research/SKILL.md", "type": "blob"},
                ],
            })
        if request.url.host == "raw.githubusercontent.com":
            if request.url.path.endswith("/README.md"):
                return httpx.Response(200, text=readme_md)
            if request.url.path.endswith("/skills/research/SKILL.md"):
                return httpx.Response(200, text=real_skill_md)
            if "SKILL.md" in request.url.path:
                return httpx.Response(200, text=template_skill_md)
        pytest.fail(f"Unexpected HTTP request: {url}")

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient",
        lambda **kw: real_client(transport=httpx.MockTransport(respond), **kw),
    )

    packet = asyncio.run(research.collect_topic_evidence("个人 Agent 协调架构与已有 Skills", max_retry_rounds=2))
    report = research.render_research_report(packet)

    # C1: mechanism, project, skill all covered
    kinds = {a["kind"] for a in packet.attempts}
    assert {"mechanism", "project", "skill"}.issubset(kinds)
    # C2: round 1 empty -> round 2 adapted strategy with hits
    assert any(a["round"] == 1 and a["source"] == "github" and a["hits"] == 0 for a in packet.attempts)
    assert any(a["round"] == 2 and a["source"] == "github" and a["hits"] > 0 for a in packet.attempts)
    # C3: only line-verified full-text fact accepted; fabricated line & snippet 999% excluded from facts
    assert len(packet.facts) == 1
    assert packet.facts[0].version == "abcdef123456"
    assert "Orchestrator delegates subtasks" in packet.facts[0].quote
    assert packet.facts[0].url == "https://github.com/acme/agent-hub/blob/abcdef1234567890/README.md"
    assert any(lead["url"] == "https://blog.example.org/snippet-only" for lead in packet.leads)
    assert "999%" not in report
    assert "编造的无效行号事实" not in report
    # C4: only real SKILL.md included (templates excluded), with purpose/limits/required_tools & clickable URL
    assert [s.name for s in packet.skills] == ["evidence-research"]
    assert packet.skills[0].required_tools == ["web_search", "read_file"]
    assert "skills/research/SKILL.md" in packet.skills[0].url
    assert not list(tmp_path.iterdir())


def test_work_item_project_research_persists_durable_event(monkeypatch, tmp_path):
    """Formal TSAgent Omni entry runs C1–C4 research and persists project.research event."""
    from agent.service.contracts import EventStreamRequest, StartRunRequest
    from tests.test_ha_r1_harness import service_at

    fake_packet = research.ResearchPacket(
        topic="个人知识库软件对比",
        attempts=[{"round": 1, "source": "github", "kind": "project", "terms": "local knowledge base", "strategy": "开源项目", "hits": 2}],
        facts=[research.EvidenceFact(
            fact="支持本地 Markdown 双链存储",
            quote="Stores notes as local Markdown files with wikilinks.",
            url="https://github.com/acme/kb/blob/1234567890ab/README.md",
            kind="project",
            version="1234567890ab",
            accessed_at="2026-12-23T00:00:00Z",
            relevance="满足离线数据自主权",
        )],
        skills=[],
        leads=[],
        gaps=["未找到专用 SKILL.md"],
        notes=["在线材料只读，未安装或创建外部技能"],
    )

    async def fake_collect(topic, *, max_retry_rounds=2):
        assert topic == "个人知识库软件对比"
        return fake_packet

    monkeypatch.setattr(research, "collect_topic_evidence", fake_collect)

    # Validation guard: requires non-empty public_topic & direct Omni request
    with pytest.raises(ValueError, match="public topic"):
        StartRunRequest(
            tenant_id="t", user_id="u", session_id="s", request_id="bad",
            origin_planet="sun", user_utterance=True, request_text="调研",
            metadata={"project_research": {"task_id": "task-1", "public_topic": "   "}},
        )

    async def scenario():
        service, store = service_at(tmp_path)
        try:
            item = store.create_work_item("t", "u", "kb-idea", "我想做一个个人知识库软件")
            req = StartRunRequest(
                tenant_id="t", user_id="u", session_id="omni", request_id="res-1",
                origin_planet="sun", user_utterance=True, request_text="调研个人知识库",
                metadata={"project_research": {"task_id": item.task_id, "public_topic": "个人知识库软件对比"}},
            )
            handle = await service.start_run(req)
            async for _ in service.stream_events(EventStreamRequest(
                tenant_id="t", user_id="u", session_id="omni", request_id="ev-1", run_id=handle.run_id,
            )):
                pass
            snap = store.read_run_snapshot("t", handle.run_id, session_id="omni")
            assert snap.head.run_status == "COMPLETED"
            assert "本地 Markdown 双链存储" in snap.output.text
            assert "1234567890ab" in snap.output.text
            events = store.read_events("t", handle.run_id, session_id="omni", after_sequence=0, limit=50)
            research_events = [e for e in events if e.event_type == "project.research"]
            assert len(research_events) == 1
            import json as _json
            payload = _json.loads(research_events[0].payload_json)
            assert payload["task_id"] == item.task_id
            assert payload["facts"][0]["version"] == "1234567890ab"
        finally:
            await service.close()

    asyncio.run(scenario())
