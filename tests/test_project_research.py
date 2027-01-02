import asyncio
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace

import httpx
from PIL import Image
import pytest

from agent import project_planning as planning, project_research as research, skills, visual_review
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
            assert data["项目画像"]["files"]["index.html"] == "existing"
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
        assert "蓝底价格可辨" in prompt and raw.startswith(b"\x89PNG\r\n\x1a\n")
        return {
            "verdict": "fix",
            "summary": "价格文字不可见",
            "defects": [{
                "severity": "blocking",
                "dimension": "craft",
                "screen": "initial",
                "issue": "价格不可见",
                "fix_hint": "提高价格文字对比度",
            }],
        }, {}
    monkeypatch.setattr(visual_review, "local_vision", review)
    init_png = tmp_path / "after-initial.png"
    act_png = tmp_path / "after-active.png"
    init_png.write_bytes(image())
    act_png.write_bytes(image())
    verdict, _ = asyncio.run(visual_review.evaluate_visual_screenshots(
        init_png, act_png, goal=plan, telemetry=visual_review.CaptureTelemetry(), visual_criteria=["蓝底价格可辨"],
    ))
    assert verdict.verdict == "fix" and verdict.defects[0].issue == "价格不可见"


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
        assert "2%" in data["项目画像"]["files"]["index.html"]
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
                    frames={"preview": visual_review.sha256_bytes(image())})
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
    prompts = []
    async def pick(*a,**kw):
        prompts.append(a[2])
        return dict(action="preview", x=500, y=0 if len(prompts) == 1 else 600, reason="shop"), {}
    monkeypatch.setattr(vb,"local_vision",pick)
    record = dict(frames={},picks=[])
    assert asyncio.run(vb.browse(desktop,None,"goal",record,tmp_path)) == image()
    assert len(prompts) == 2 and "上次失败" in prompts[1]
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
    async def ask(system, data, *, stage, schema, allocation):
        assert stage == "flash_research"
        assert set(data) == {"目标", "重点", "允许范围", "交付", "停止条件"}
        assert data["目标"] == "相册参考"
        return '{"tasks":[{"query":"家庭相册 排版","purpose":"层级","accept":"可见缩略图","reject":"无图"}]}', {}

    monkeypatch.setattr(planning, "_ask", ask)
    brief, _ = asyncio.run(planning.plan_research("相册参考"))
    assert [t.query for t in brief.tasks] == ["家庭相册 排版"]


def test_query_plan_schema_excludes_replayed_search_history():
    schema = research.QueryPlan.model_json_schema()
    assert schema["additionalProperties"] is False
    assert schema["$defs"]["TopicQuery"]["additionalProperties"] is False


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


def test_d1_work_record_distinguishes_all_four_statuses():
    assert research.derive_work_status(confirmed=["ok"]) == "completed"
    assert research.derive_work_status(confirmed=["ok"], gaps=["缺一项"]) == "partial"
    assert research.derive_work_status(failed=True, confirmed=["ok"]) == "failed"
    assert research.derive_work_status(question_for_user="选方案 A 还是 B？", confirmed=["ok"]) == "needs_user"


def test_d5_assemble_work_records_keeps_missing_slot_explicit():
    """Two workers both cover G4 and neither covers G2 -> G2 stays explicitly missing."""
    goals = ["谁分解目标", "如何处理并发锁", "谁做独立验收", "失败后如何返工"]
    records = [
        research.WorkRecord(
            worker="qwen-r1",
            role="researcher",
            status="partial",
            did="调研项目 A",
            confirmed=["项目 A 通过主协调器拆分目标", "项目 A 失败后最多返工一次"],
            evidence=[{"url": "https://github.com/a/repo/blob/111/README.md"}],
            covered_goals=["G1", "G4"],
        ),
        research.WorkRecord(
            worker="flash-r1",
            role="reviewer",
            status="partial",
            did="审查项目 B",
            confirmed=["项目 B 由独立验证器重跑测试", "项目 B 失败后退回原执行者"],
            evidence=[{"url": "https://github.com/b/repo/blob/222/README.md"}],
            covered_goals=["G3", "G4"],
        ),
        research.WorkRecord(
            worker="broken-worker",
            role="researcher",
            status="failed",
            did="尝试查并发锁失败",
            covered_goals=["G2"],  # failed worker must not mark G2 covered
        ),
    ]
    slots, missing = research.assemble_work_records(goals, records)
    by_id = {s.goal_id: s for s in slots}
    assert by_id["G1"].status == "covered" and by_id["G1"].contributors == ["qwen-r1"]
    assert by_id["G2"].status == "missing" and by_id["G2"].contributors == []
    assert by_id["G3"].status == "covered" and by_id["G3"].contributors == ["flash-r1"]
    assert by_id["G4"].status == "covered" and by_id["G4"].contributors == ["qwen-r1", "flash-r1"]
    assert missing == ["G2: 如何处理并发锁"]


def test_batch4_collaborative_qwen_flash_gap_loop(monkeypatch):
    """Verify Batch 4 (C5, C6, D1, D3, D5):
    - C5: round 1 reads 4 docs from repo-alpha; Flash asks for repo-beta;
          round 2 skips all 4 already-read URLs (never re-fetched) and reads repo-beta only.
    - C6: side-by-side comparison links verified cells to source URLs and forces ungrounded cells to '未知'.
    - D3: facts carry documented vs verified_run tags, recommendations stay separate and grounded.
    - D1: unified WorkRecords emitted per worker/round with derived status & cost.
    - D5: goal slots track covered vs missing goals honestly.
    """
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.setattr(research.DuckDuckGoSearchProvider, "available", lambda self: False)
    monkeypatch.setattr(research, "public_proxy", lambda: None)

    raw_fetches: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.github.com" and request.url.path == "/search/repositories":
            q = request.url.params.get("q", "")
            items = [{
                "full_name": "org/repo-alpha",
                "default_branch": "main",
                "license": {"spdx_id": "MIT"},
                "description": "Alpha agent orchestrator",
                "pushed_at": "2026-12-01T00:00:00Z",
                "html_url": "https://github.com/org/repo-alpha",
            }]
            if "beta" in q.lower() or "verification" in q.lower():
                items.append({
                    "full_name": "org/repo-beta",
                    "default_branch": "main",
                    "license": {"spdx_id": "Apache-2.0"},
                    "description": "Beta independent verifier",
                    "pushed_at": "2026-12-05T00:00:00Z",
                    "html_url": "https://github.com/org/repo-beta",
                })
            return httpx.Response(200, json={"items": items})
        if request.url.host == "api.github.com" and request.url.path == "/repos/org/repo-alpha/git/trees/main":
            return httpx.Response(200, json={
                "sha": "aaaa111122223333",
                "tree": [
                    {"path": "README.md", "type": "blob"},
                    {"path": "docs/architecture.md", "type": "blob"},
                    {"path": "skills/s1/SKILL.md", "type": "blob"},
                    {"path": "skills/s2/SKILL.md", "type": "blob"},
                ],
            })
        if request.url.host == "api.github.com" and request.url.path == "/repos/org/repo-beta/git/trees/main":
            return httpx.Response(200, json={
                "sha": "bbbb444455556666",
                "tree": [{"path": "README.md", "type": "blob"}],
            })
        if request.url.host == "raw.githubusercontent.com":
            raw_fetches.append(request.url.path)
            if "repo-alpha" in request.url.path and request.url.path.endswith("README.md"):
                return httpx.Response(200, text="Alpha coordinator assigns tasks to specialist workers.\n")
            if "repo-alpha" in request.url.path and request.url.path.endswith("architecture.md"):
                return httpx.Response(200, text="Alpha retries read-only failures up to 2 times and stops on mutation errors.\n")
            if "repo-alpha" in request.url.path and request.url.path.endswith("s1/SKILL.md"):
                return httpx.Response(200, text="---\nname: alpha-plan\ndescription: plan tasks\n---\nBreak down tasks into scoped work items with explicit acceptance checks.\n")
            if "repo-alpha" in request.url.path and request.url.path.endswith("s2/SKILL.md"):
                return httpx.Response(200, text="---\nname: alpha-check\ndescription: check output\n---\nVerify produced files exist and run configured test commands before completion.\n")
            if "repo-beta" in request.url.path and request.url.path.endswith("README.md"):
                return httpx.Response(200, text="Beta runs an independent verifier container on candidate commits before merge.\n")
        pytest.fail(f"Unexpected HTTP request: {request.url}")

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient",
        lambda **kw: real_client(transport=httpx.MockTransport(respond), **kw),
    )

    qwen_round = {"n": 0}

    async def fake_local(system, data, schema, *, stage, max_tokens=2048):
        if stage.startswith("research_plan_"):
            qwen_round["n"] += 1
            if not data.get("focus_gaps"):
                return schema.model_validate({
                    "queries": [
                        {"kind": "project", "terms": "alpha agent orchestrator", "strategy": "首轮找项目"},
                        {"kind": "skill", "terms": "alpha SKILL.md", "strategy": "核查项目技能"},
                    ]
                }), {"stage": stage, "provider": "ollama"}
            return schema.model_validate({
                "queries": [{"kind": "project", "terms": "beta independent verification", "strategy": "按 Flash 缺口补第二项目"}]
            }), {"stage": stage, "provider": "ollama"}
        if stage.startswith("inspect_skill:"):
            return schema.model_validate({
                "purpose": "规划或校验任务",
                "limits": "仅只读参考",
                "required_tools": ["read_file"],
            }), {"stage": stage, "provider": "ollama"}
        if stage == "extract_facts":
            facts_out = []
            for sid, mat in data["materials"].items():
                if mat["kind"] == "project":
                    first_line = int(next(iter(mat["lines"])))
                    facts_out.append({
                        "source_id": int(sid),
                        "line": first_line,
                        "fact": f"来源 {mat['url'].rsplit('/', 1)[-1]} 的已读事实",
                        "relevance": "可参考",
                    })
            return schema.model_validate({"facts": facts_out, "gaps": []}), {"stage": stage, "provider": "ollama"}
        raise AssertionError(f"Unexpected local stage: {stage}")

    monkeypatch.setattr(research, "_ask_local_research", fake_local)

    flash_calls: list[dict] = []

    async def fake_flash(system, data, *, stage, model, schema, limit, idempotency_key=None):
        flash_calls.append(data)
        assert model == "deepseek-flash"
        if data["round"] == 1:
            return json.dumps({
                "accepted_ids": [1, 2],
                "comparison_dimensions": ["派工", "失败处理"],
                "comparisons": [{
                    "project": "org/repo-alpha",
                    "license": "MIT",
                    "dimensions": {
                        "派工": {"summary": "协调器分派给专职执行者", "evidence_ref": 1},
                        "失败处理": {"summary": "只读重试 2 次", "evidence_ref": 2},
                    },
                }],
                "recommendations": [{
                    "decision": "保持只读失败可重试、写失败停止",
                    "rationale": "与 Alpha 架构一致",
                    "verify_check": "运行单测确认写失败不自动重放",
                    "evidence_refs": [2],
                }],
                "inferences": ["Alpha 适合单机编排"],
                "covered_goals": ["G1"],
                "gaps": ["缺少第二个开源项目的独立验收对比，请补查 beta verification"],
                "defer": [],
                "question_for_user": "",
            }), {"stage": stage, "model": model, "upper_micro_cny": 1200}
        # Round 2: fact #3 from repo-beta is now present
        return json.dumps({
            "accepted_ids": [1, 2, 3],
            "comparison_dimensions": ["派工", "验收", "失败处理"],
            "comparisons": [
                {
                    "project": "org/repo-alpha",
                    "license": "MIT",
                    "dimensions": {
                        "派工": {"summary": "协调器分派给专职执行者", "evidence_ref": 1},
                        "验收": {"summary": "猜测有测试", "evidence_ref": 999},
                        "失败处理": {"summary": "只读重试 2 次", "evidence_ref": 2},
                    },
                },
                {
                    "project": "org/repo-beta",
                    "license": "Apache-2.0",
                    "dimensions": {
                        "派工": {"summary": "未知", "evidence_ref": None},
                        "验收": {"summary": "独立容器验证候选提交", "evidence_ref": 3},
                    },
                },
            ],
            "recommendations": [
                {
                    "decision": "派工与独立验收分离",
                    "rationale": "结合 Alpha 派工与 Beta 独立验收",
                    "verify_check": "独立工作树重跑验收命令",
                    "evidence_refs": [1, 3],
                },
                {
                    "decision": "无证据的臆造建议",
                    "rationale": "应被过滤",
                    "verify_check": "无",
                    "evidence_refs": [888],
                },
            ],
            "inferences": ["两项目互补"],
            "covered_goals": ["G1", "G3"],
            "gaps": [],
            "defer": ["分布式集群调度"],
            "question_for_user": "",
        }), {"stage": stage, "model": model, "upper_micro_cny": 1500}

    monkeypatch.setattr("agent.project_cloud.ask", fake_flash)

    draft = asyncio.run(research.collaborative_research(
        "个人 Agent 协调与独立验收",
        goal_items=["谁负责派工", "如何做并发锁", "谁负责独立验收"],
        allow_flash=True,
        max_rounds=3,
    ))
    report = research.render_collaborative_report(draft)

    # C5: Round 1 read 4 alpha docs; Round 2 NEVER re-fetched ANY of those 4 alpha docs;
    # Round 3 found 0 new evidence so Flash was NOT re-billed a 3rd time!
    alpha_fetches = [p for p in raw_fetches if "repo-alpha" in p]
    beta_fetches = [p for p in raw_fetches if "repo-beta" in p]
    assert len(alpha_fetches) == 4 and len(set(alpha_fetches)) == 4
    assert len(beta_fetches) == 1
    assert len(flash_calls) == 2
    assert draft.cost_micro_cny == 2700

    # C6: Side-by-side comparison grounded; invalid ref 999 forced to 未知
    assert len(draft.comparisons) == 2
    alpha_row, beta_row = draft.comparisons
    assert draft.comparison_dimensions == ["派工", "验收", "失败处理"]
    assert alpha_row.dimensions["派工"].url.endswith("repo-alpha/blob/aaaa111122223333/README.md")
    assert alpha_row.dimensions["验收"] == research.ComparisonCell()
    assert beta_row.dimensions["验收"].url.endswith("repo-beta/blob/bbbb444455556666/README.md")
    assert beta_row.dimensions["失败处理"] == research.ComparisonCell()

    # D3: Facts vs recommendations separated; ungrounded recommendation dropped
    assert all(f.source_type == "documented" for f in draft.accepted_facts.values())
    assert len(draft.recommendations) == 1
    assert "无证据的臆造建议" not in report
    assert "文档写了" in report and "霄的建议" in report

    # D1 & D5: Unified work records + G2 stays explicitly missing!
    assert len(draft.work_records) == 5  # qwen r1, flash r1, qwen r2, flash r2, qwen r3 (0 new -> skipped flash)
    assert draft.missing_goals == ["G2: 如何做并发锁"]
    assert draft.status == "partial"
    assert "| G2 | 如何做并发锁 | **缺失** |" in report


def test_omni_collaborative_research_persists_draft(monkeypatch, tmp_path):
    """Omni project_research with allow_flash / goal_items runs collaborative_research and persists event."""
    from agent import flash_budget
    from agent.service.contracts import EventStreamRequest, StartRunRequest
    from tests.test_ha_r1_harness import service_at

    fake_draft = research.CollaborativeResearchDraft(
        topic="个人知识库架构对比",
        status="partial",
        rounds_completed=2,
        goal_slots=[
            research.GoalSlotResult(goal_id="G1", goal="存储格式", status="covered", contributors=["qwen-researcher-r1"]),
            research.GoalSlotResult(goal_id="G2", goal="多端同步冲突", status="missing"),
        ],
        missing_goals=["G2: 多端同步冲突"],
        accepted_facts={
            1: research.EvidenceFact(
                fact="本地纯 Markdown 文件存储",
                quote="Plain local Markdown files",
                url="https://github.com/acme/kb/blob/1234567890ab/README.md",
                kind="project",
                version="1234567890ab",
                accessed_at="2026-12-23T00:00:00Z",
                source_type="documented",
                repo="acme/kb",
                license="MIT",
            ),
            2: research.EvidenceFact(
                fact="本地 SQLite 检索实测耗时 1.5ms",
                quote="5000 rows indexed query 1.54ms",
                url="local://benchmark/sqlite",
                kind="project",
                version="0b115012a",
                accessed_at="2026-12-23T00:00:00Z",
                source_type="verified_run",
            ),
        },
        comparison_dimensions=["存储方式", "多端同步"],
        comparisons=[
            research.ProjectComparisonRow(
                project="acme/kb",
                license="MIT",
                dimensions={
                    "存储方式": research.ComparisonCell(summary="Markdown 文件", evidence_ref=1, url="https://github.com/acme/kb/blob/1234567890ab/README.md"),
                    "多端同步": research.ComparisonCell(),
                },
            ),
        ],
        recommendations=[
            research.RecommendationItem(
                decision="采用本地 Markdown + SQLite 索引",
                rationale="兼顾可读性与查询速度",
                verify_check="验证离线重开后索引一致",
                evidence_refs=[1, 2],
            ),
        ],
        work_records=[
            research.WorkRecord(
                worker="deepseek-flash-reviewer-r2",
                role="reviewer",
                status="partial",
                did="完成两轮审查",
                confirmed=["本地纯 Markdown 文件存储"],
                gaps=["目标 G2 尚缺已核验证据：多端同步冲突"],
                covered_goals=["G1"],
                cost_micro_cny=900,
            ),
        ],
        gaps=["目标缺失：G2: 多端同步冲突"],
        cost_micro_cny=900,
    )

    async def fake_collab(topic, *, goal_items=(), allow_flash=False, max_rounds=3, checkpoint_path=None, fresh=False, query_kinds=(), on_round):
        assert fresh
        assert topic == "个人知识库架构对比" and allow_flash is True and list(goal_items) == ["存储格式", "多端同步冲突"]
        on_round({"round": 1, "max_rounds": max_rounds, "facts_count": 2, "gaps_count": 1})
        return fake_draft

    monkeypatch.setattr(research, "collaborative_research", fake_collab)

    async def scenario():
        service, store = service_at(tmp_path)
        try:
            item = store.create_work_item("t", "u", "kb-collab", "调研个人知识库")
            req = StartRunRequest(
                tenant_id="t", user_id="u", session_id="omni", request_id="collab-1",
                origin_planet="sun", user_utterance=True, request_text="协同调研个人知识库",
                metadata={"project_research": {
                    "task_id": item.task_id,
                    "public_topic": "个人知识库架构对比",
                    "fresh": True,
                    "allow_flash": True,
                    "goal_items": ["存储格式", "多端同步冲突"],
                }},
            )
            handle = await service.start_run(req)
            async for _ in service.stream_events(EventStreamRequest(
                tenant_id="t", user_id="u", session_id="omni", request_id="ev-c1", run_id=handle.run_id,
            )):
                pass
            snap = store.read_run_snapshot("t", handle.run_id, session_id="omni")
            assert snap.head.run_status == "COMPLETED"
            text = snap.output.text
            assert "文档写了" in text and "我们试过了" in text and "霄的建议" in text
            assert "| G2 | 多端同步冲突 | **缺失** |" in text
            events = store.read_events("t", handle.run_id, session_id="omni", after_sequence=0, limit=50)
            [milestone] = [e for e in events if e.event_type == "project.research_round"]
            assert json.loads(milestone.payload_json)["facts_count"] == 2
            res_events = [e for e in events if e.event_type == "project.research"]
            assert len(res_events) == 1
            payload = json.loads(res_events[0].payload_json)
            assert payload["cost_micro_cny"] == 900
            assert payload["missing_goals"] == ["G2: 多端同步冲突"]
            # G1: get_work_item projects the delivery card directly from durable facts
            from agent.service.contracts import WorkItemLookupRequest

            detail = await service.get_work_item(WorkItemLookupRequest("t", "u", "lk-1", item.task_id))
            assert detail.delivery is not None
            assert detail.delivery.run_id == handle.run_id
            assert detail.delivery.status == "partial"
            assert detail.delivery.facts_count == 2
            assert detail.delivery.cost_micro_cny == 900
            assert detail.delivery.gaps == ("目标缺失：G2: 多端同步冲突",)
            assert "文档写了" in detail.delivery.report_text
        finally:
            await service.close()

    asyncio.run(scenario())


def test_h1_monthly_budget_blocks_when_spent_plus_reserved_exceeds_100(tmp_path):
    """H1: 91 CNY spent + 6 CNY reserved -> requesting 4 CNY fails before any network call."""
    from agent import flash_budget

    ledger = tmp_path / "budget.sqlite"
    alloc = flash_budget.Allocation(month=flash_budget.month_now(), limit=100_000_000, ledger=ledger)

    # Spend 91 CNY (settled=1)
    t1 = flash_budget._hold("spent-91", "deepseek-flash", 91_000_000, alloc)
    import sqlite3
    with sqlite3.connect(ledger) as db:
        db.execute("UPDATE charges SET settled=1 WHERE id=?", (t1.ident,))
        db.commit()

    # Reserve 6 CNY (settled=0, in-flight)
    flash_budget._hold("reserved-6", "deepseek-flash", 6_000_000, alloc)

    snap = flash_budget.budget_snapshot(allocation=alloc)
    assert snap["spent_micro_cny"] == 91_000_000
    assert snap["reserved_micro_cny"] == 6_000_000
    assert snap["remaining_micro_cny"] == 3_000_000
    assert snap["unsettled_count"] == 1

    # Requesting 4 CNY must be refused (91 + 6 + 4 = 101 > 100)
    with pytest.raises(ValueError, match="额度不足"):
        flash_budget._hold("need-4", "deepseek-flash", 4_000_000, alloc)


def test_review_schema_and_output_limits(monkeypatch):
    from unittest.mock import AsyncMock

    flash = AsyncMock(return_value=("{}", {}))
    local = AsyncMock(return_value=(research.ReviewOutput(), {}))
    monkeypatch.setattr("agent.project_cloud.ask", flash)
    monkeypatch.setattr(research, "_ask_local_research", local)
    for allow_flash in (True, False):
        asyncio.run(research._review_research_round(
            "检索架构", round_index=3, is_final_round=True, facts={}, skills=[],
            goal_items=["比较方案"], local_gaps=[], allow_flash=allow_flash,
        ))
    assert flash.await_args.args[1]["verified_run_ids"] == []
    assert flash.await_args.kwargs["limit"] == 6144
    assert local.await_args.kwargs["max_tokens"] == 4096
    schema = flash.await_args.kwargs["schema"]
    assert schema["additionalProperties"] is False
    for name in ("RawComparisonCell", "RawComparisonRow", "RawRecommendation", "RawClaim"):
        assert schema["$defs"][name]["additionalProperties"] is False


def test_no_proxy_alone_preserves_macos_https_proxy(monkeypatch):
    from urllib import request
    from agent import project_cloud, llm

    for key in list(os.environ):
        if key.lower().endswith("_proxy"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setattr(request, "getproxies", request.getproxies_environment)
    proxy = "http://127.0.0.1:7890"
    monkeypatch.setattr(request, "getproxies_macosx_sysconf", lambda: {"https": proxy}, raising=False)
    assert research.public_proxy() == proxy
    monkeypatch.setattr(llm, "DEEPSEEK_BASE_URL", "https://api.deepseek.com")

    class ClientCreated(Exception):
        pass

    def capture_client(**kwargs):
        assert kwargs["proxy"] == proxy
        raise ClientCreated

    monkeypatch.setattr(httpx, "AsyncClient", capture_client)
    with pytest.raises(ClientCreated):
        asyncio.run(project_cloud.ask("review", {}, stage="review", model="deepseek-flash",
                                      schema={}, limit=100, api_key="offline"))


def test_truncated_review_settles_usage_without_caching_and_can_retry(monkeypatch, tmp_path):
    import sqlite3
    from agent import flash_budget, project_cloud

    ledger = tmp_path / "truncated.sqlite"
    allocation = flash_budget.Allocation(flash_budget.month_now(), 100_000_000, ledger)
    calls = []

    async def fake_post(self, url, *, headers, json):
        calls.append(json["max_tokens"])
        truncated = len(calls) == 1
        return httpx.Response(200, request=httpx.Request("POST", url), json={
            "model": "deepseek-flash",
            "usage": {"prompt_tokens": 500, "completion_tokens": 3072 if truncated else 200},
            "choices": [{"finish_reason": "length" if truncated else "stop",
                         "message": {"content": '{"accepted_ids":[' if truncated else '{"accepted_ids":[1]}'}}],
        })

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)

    def ask(limit):
        return asyncio.run(project_cloud.ask(
            "review", {}, stage="research_review_r3", model="deepseek-flash",
            schema={}, limit=limit, api_key="fake", allocation=allocation, idempotency_key="same-r3",
        ))

    with pytest.raises(ValueError, match="research_review_r3 response incomplete: length"):
        ask(3072)
    with sqlite3.connect(ledger) as db:
        assert db.execute("SELECT settled, amount FROM charges").fetchall() == [
            (1, flash_budget.amount("deepseek-flash", 500, 3072))
        ]
        assert db.execute("SELECT count(*) FROM receipts").fetchone() == (0,)

    text, receipt = ask(6144)
    assert text == '{"accepted_ids":[1]}' and not receipt["reused"]
    assert ask(6144)[1]["reused"]
    assert calls == [3072, 6144]
    with sqlite3.connect(ledger) as db:
        assert db.execute("SELECT count(*), count(DISTINCT request_digest) FROM charges WHERE settled=1").fetchone() == (2, 1)
        assert db.execute("SELECT charge_id, response_text FROM receipts").fetchall() == [(receipt["charge_id"], text)]


def test_h4_duplicate_review_reuses_paid_receipt_and_blocks_unsettled(monkeypatch, tmp_path):
    """H4: identical review packet pays once; unsettled reservation blocks double-billing."""
    from agent import flash_budget, project_cloud

    ledger = tmp_path / "h4.sqlite"
    alloc = flash_budget.Allocation(month=flash_budget.month_now(), limit=100_000_000, ledger=ledger)
    http_calls = {"n": 0}

    async def fake_post(self, url, *, headers, json):
        http_calls["n"] += 1
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "model": "deepseek-flash",
                "usage": {"prompt_tokens": 500, "completion_tokens": 200},
                "choices": [{"finish_reason": "stop", "message": {"content": '{"accepted_ids":[1]}'}}],
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)

    # First delivery calls HTTP and charges once
    raw1, rec1 = asyncio.run(project_cloud.ask(
        "review", {"packet": "p1"}, stage="review-r1", model="deepseek-flash",
        schema={"type": "object"}, limit=512, api_key="fake-key",
        allocation=alloc, idempotency_key="same-review-packet-1",
    ))
    assert http_calls["n"] == 1 and rec1["reused"] is False and rec1["upper_micro_cny"] > 0

    # A competing request that already missed the cache cannot reserve a second time.
    import hashlib
    paid = hashlib.sha256(b"deepseek-flash\0same-review-packet-1").hexdigest()
    with pytest.raises(ValueError):
        flash_budget.reserve("review-r1", 512, allocation=alloc, request_digest=paid)

    # Duplicate delivery hits receipt cache: ZERO HTTP calls, ZERO extra charge
    raw2, rec2 = asyncio.run(project_cloud.ask(
        "review", {"packet": "p1"}, stage="review-r1", model="deepseek-flash",
        schema={"type": "object"}, limit=512, api_key="fake-key",
        allocation=alloc, idempotency_key="same-review-packet-1",
    ))
    assert raw2 == raw1 and http_calls["n"] == 1 and rec2["reused"] is True and rec2["upper_micro_cny"] == 0

    # A failed receipt insert must also roll back settlement. A retry must not send another POST.
    import sqlite3
    with sqlite3.connect(ledger) as db:
        db.execute("CREATE TRIGGER fail_write BEFORE INSERT ON receipts BEGIN SELECT RAISE(ABORT, 'disk'); END")
    async def interrupted():
        return await project_cloud.ask("review", {}, stage="review", model="deepseek-flash",
            schema={}, limit=512, api_key="fake", allocation=alloc, idempotency_key="interrupted")
    with pytest.raises(sqlite3.IntegrityError, match="disk"):
        asyncio.run(interrupted())
    with pytest.raises(ValueError, match="未结算"):
        asyncio.run(interrupted())
    assert http_calls["n"] == 2
    with sqlite3.connect(ledger) as db:
        assert db.execute("SELECT settled FROM charges ORDER BY id").fetchall() == [(1,), (0,)]

    # Unsettled reservation (unknown usage) blocks retry before HTTP
    import hashlib
    unknown_key = "crashed-mid-call"
    req_digest = hashlib.sha256(f"deepseek-flash\0{unknown_key}".encode("utf-8")).hexdigest()
    flash_budget.reserve("review-r2", 512, allocation=alloc, request_digest=req_digest)
    with pytest.raises(ValueError, match="未结算"):
        asyncio.run(project_cloud.ask(
            "review", {"packet": "p2"}, stage="review-r2", model="deepseek-flash",
            schema={"type": "object"}, limit=512, api_key="fake-key",
            allocation=alloc, idempotency_key=unknown_key,
        ))
    assert http_calls["n"] == 2


def test_h3_collaborative_research_resumes_from_step3_checkpoint(monkeypatch, tmp_path):
    """H3: crash at step 3 (r2:research) -> restart skips r1:research & r1:review completely."""
    ckpt = tmp_path / "research-ckpt.json"
    collect_calls: list[int] = []
    review_calls: list[int] = []
    crash_once = {"armed": True}

    async def fake_collect(topic, *, max_retry_rounds=2, max_repos=4, max_web_docs=3,
                           exclude_urls=None, focus_gaps=None, previous_queries=None, query_kinds=()):
        round_no = 1 if not focus_gaps else 2
        collect_calls.append(round_no)
        if round_no == 2 and crash_once["armed"]:
            crash_once["armed"] = False
            raise ConnectionError("simulated power/network loss at step 3")
        url = f"https://github.com/org/repo-{round_no}/blob/sha{round_no}/README.md"
        return research.ResearchPacket(
            topic=topic,
            attempts=[{"round": 1, "source": "github", "kind": "project", "terms": f"q{round_no}", "strategy": "", "hits": 1}],
            facts=[research.EvidenceFact(
                fact=f"来自仓库 {round_no} 的已核验事实",
                quote=f"Verified line from repo {round_no}",
                url=url,
                kind="project",
                version=f"sha{round_no}",
                accessed_at="2026-12-23T00:00:00Z",
                repo=f"org/repo-{round_no}",
                license="MIT",
            )],
            read_urls=[url],
        )

    async def fake_review(topic, *, round_index, is_final_round, facts, skills, goal_items, local_gaps, allow_flash):
        review_calls.append(round_index)
        if round_index == 1:
            return research.ReviewOutput(
                accepted_ids=[1],
                covered_goals=["G1"],
                gaps=["需要补查第二个项目 repo-2"],
            ), {"stage": "review-r1", "upper_micro_cny": 1000}, "deepseek-flash-reviewer"
        return research.ReviewOutput(
            accepted_ids=[1, 2],
            covered_goals=["G1", "G2"],
            gaps=[],
        ), {"stage": "review-r2", "upper_micro_cny": 1100}, "deepseek-flash-reviewer"

    monkeypatch.setattr(research, "collect_topic_evidence", fake_collect)
    monkeypatch.setattr(research, "_review_research_round", fake_review)

    # First run crashes at step 3 (r2:research) after completing r1:research & r1:review
    with pytest.raises(ConnectionError, match="step 3"):
        asyncio.run(research.collaborative_research(
            "断点续跑课题", goal_items=["项目1", "项目2"], allow_flash=True, max_rounds=2, checkpoint_path=ckpt,
        ))
    assert collect_calls == [1, 2] and review_calls == [1] and ckpt.is_file()

    # Second run resumes from checkpoint: r1:research & r1:review are NOT re-called!
    collect_calls.clear()
    review_calls.clear()
    draft = asyncio.run(research.collaborative_research(
        "断点续跑课题", goal_items=["项目1", "项目2"], allow_flash=True, max_rounds=2, checkpoint_path=ckpt,
    ))
    assert collect_calls == [2]  # skipped round 1 research!
    assert review_calls == [2]   # skipped round 1 paid review!
    assert draft.resumed_from_checkpoint is True
    assert draft.completed_steps == ["r1:research", "r1:review", "r2:research", "r2:review"]
    assert draft.status == "completed"
    assert draft.cost_micro_cny == 2100


def test_round2_empty_hits_triggers_short_query_retry(monkeypatch):
    """Round 2 keeps max_retry_rounds=2 so overly long gap queries retry with concise terms."""
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.setattr(research.DuckDuckGoSearchProvider, "available", lambda self: False)
    monkeypatch.setattr(research, "public_proxy", lambda: None)

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.github.com" and request.url.path == "/search/repositories":
            q = request.url.params.get("q", "")
            # Long 8-word gap query returns 0 hits; concise 2-word retry hits repo-beta
            if len(q.split()) >= 6:
                return httpx.Response(200, json={"items": []})
            if "verifier" in q:
                return httpx.Response(200, json={"items": [{
                    "full_name": "org/repo-beta",
                    "default_branch": "main",
                    "license": {"spdx_id": "MIT"},
                    "description": "Independent verifier",
                    "pushed_at": "2026-12-10T00:00:00Z",
                    "html_url": "https://github.com/org/repo-beta",
                }]})
            return httpx.Response(200, json={"items": [{
                "full_name": "org/repo-alpha",
                "default_branch": "main",
                "license": {"spdx_id": "MIT"},
                "description": "Alpha coordinator",
                "pushed_at": "2026-12-01T00:00:00Z",
                "html_url": "https://github.com/org/repo-alpha",
            }]})
        if request.url.host == "api.github.com" and request.url.path == "/repos/org/repo-alpha/git/trees/main":
            return httpx.Response(200, json={"sha": "1111aaaa", "tree": [{"path": "README.md", "type": "blob"}]})
        if request.url.host == "api.github.com" and request.url.path == "/repos/org/repo-beta/git/trees/main":
            return httpx.Response(200, json={"sha": "2222bbbb", "tree": [{"path": "README.md", "type": "blob"}]})
        if request.url.host == "raw.githubusercontent.com":
            body = (
                "Alpha coordinates subagents cleanly.\n"
                if "repo-alpha" in request.url.path
                else "Beta runs independent verifier checks on candidate commits.\n"
            )
            return httpx.Response(200, text=body)
        pytest.fail(f"Unexpected request: {request.url}")

    real_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(respond), **kw))

    r2_plans: list[int] = []

    async def fake_local(system, data, schema, *, stage, max_tokens=2048):
        if stage.startswith("research_plan_"):
            if not data.get("focus_gaps"):
                return schema.model_validate({
                    "queries": [{"kind": "project", "terms": "alpha coordinator", "strategy": "首轮"}]
                }), {"stage": stage}
            r2_plans.append(data["round"])
            if data["round"] == 1:
                return schema.model_validate({
                    "queries": [{"kind": "mechanism", "terms": "independent reviewer agent acceptance criteria rework loop pipeline", "strategy": "过长首查"}]
                }), {"stage": stage}
            # Round 2 retry after hits=0 shortens to 2 words
            assert any(a["hits"] == 0 for a in data["previous_attempts"])
            return schema.model_validate({
                "queries": [{"kind": "project", "terms": "agent verifier", "strategy": "缩短为2个核心词"}]
            }), {"stage": stage}
        if stage == "extract_facts":
            facts_out = []
            for sid, mat in data["materials"].items():
                first_line = int(next(iter(mat["lines"])))
                facts_out.append({"source_id": int(sid), "line": first_line, "fact": f"已读 {mat['url'].rsplit('/', 1)[-1]}", "relevance": "相关"})
            return schema.model_validate({"facts": facts_out, "gaps": []}), {"stage": stage}
        if stage.startswith("research_review_"):
            fids = [int(k) for k in data["facts"]]
            return schema.model_validate({
                "accepted_ids": fids,
                "covered_goals": ["G1"] if data["round"] == 1 else ["G1", "G2"],
                "gaps": ["缺少独立验收实现"] if data["round"] == 1 else [],
            }), {"stage": stage}
        raise AssertionError(f"Unexpected stage: {stage}")

    monkeypatch.setattr(research, "_ask_local_research", fake_local)

    draft = asyncio.run(research.collaborative_research(
        "个人 Agent 协调与验收", goal_items=["派工", "独立验收"], allow_flash=False, max_rounds=2,
    ))
    assert r2_plans == [1, 2]
    assert len(draft.accepted_facts) == 2
    assert draft.status == "completed"


def test_llama_cpp_research_disables_thinking_and_isolates_single_skill_truncation(monkeypatch):
    """Root-cause regression: llama.cpp structured calls pass enable_thinking=False and a single
    truncated skill inspection does not abort the entire research run."""
    monkeypatch.setenv("TSAGENT_QWEN_PORT", "18084")
    seen_payloads: list[dict] = []

    def respond_llama(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_payloads.append(body)
        return httpx.Response(200, json={
            "model": "sc117-qwen4-35b",
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps({
                "purpose": "生成研究想法", "limits": "仅只读", "required_tools": ["read_file"],
            })}}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 30},
        })

    real_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(respond_llama), **kw))

    result, _ = asyncio.run(research._ask_local_research(
        "inspect", {"name": "s1"}, research.SkillInspection, stage="inspect_skill:s1", max_tokens=1536,
    ))
    assert result.purpose == "生成研究想法"
    assert seen_payloads[0]["chat_template_kwargs"] == {"enable_thinking": False}
    assert seen_payloads[0]["max_tokens"] == 1536

    # Also verify a single skill truncation during collect_topic_evidence does not abort facts/other skills
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.setattr(research.DuckDuckGoSearchProvider, "available", lambda self: False)
    monkeypatch.setattr(research, "public_proxy", lambda: None)

    def respond_gh(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.github.com" and request.url.path == "/search/repositories":
            return httpx.Response(200, json={"items": [{
                "full_name": "org/two-skills", "default_branch": "main",
                "license": {"spdx_id": "MIT"}, "description": "Two skills",
                "pushed_at": "2026-12-20T00:00:00Z", "html_url": "https://github.com/org/two-skills",
            }]})
        if request.url.host == "api.github.com" and request.url.path == "/repos/org/two-skills/git/trees/main":
            return httpx.Response(200, json={"sha": "abcd1234", "tree": [
                {"path": "README.md", "type": "blob"},
                {"path": "skills/broken/SKILL.md", "type": "blob"},
                {"path": "skills/good/SKILL.md", "type": "blob"},
            ]})
        if request.url.host == "raw.githubusercontent.com":
            if request.url.path.endswith("README.md"):
                return httpx.Response(200, text="Two-skills repo demonstrates isolated skill inspection.\n")
            if "broken" in request.url.path:
                return httpx.Response(200, text="---\nname: broken-skill\ndescription: huge\n---\n" + ("detailed instructions " * 10))
            return httpx.Response(200, text="---\nname: good-skill\ndescription: clean\n---\n" + ("clear instructions " * 10))
        pytest.fail(f"Unexpected URL: {request.url}")

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(respond_gh), **kw))

    async def fake_local(system, data, schema, *, stage, max_tokens=2048):
        if stage.startswith("research_plan_"):
            return schema.model_validate({"queries": [{"kind": "skill", "terms": "two skills", "strategy": "test"}]}), {"stage": stage}
        if stage == "inspect_skill:broken-skill":
            raise ValueError("inspect_skill:broken-skill response incomplete: length (limit=1536)")
        if stage == "inspect_skill:good-skill":
            assert max_tokens == 1536
            return schema.model_validate({"purpose": "正常技能", "limits": "无", "required_tools": []}), {"stage": stage}
        if stage == "extract_facts":
            sid = int(next(iter(data["materials"])))
            line = int(next(iter(data["materials"][sid]["lines"])))
            return schema.model_validate({"facts": [{"source_id": sid, "line": line, "fact": "提取成功", "relevance": "ok"}], "gaps": []}), {"stage": stage}
        raise AssertionError(stage)

    monkeypatch.setattr(research, "_ask_local_research", fake_local)
    packet = asyncio.run(research.collect_topic_evidence("测试技能截断容错", max_retry_rounds=1))
    assert [s.name for s in packet.skills] == ["good-skill"]
    assert len(packet.facts) == 1
    assert any("broken-skill" in n for n in packet.notes)


def test_live_research_path_dedup_conflict_dossier_and_cost(monkeypatch, tmp_path):
    """Step 2 live-path: WorkItemChat.research end-to-end with reposted quotes and conflicting claims.

    Drives the REAL collaborative_research through a direct WorkItemChat.research call, with only
    LLM/network stubbed, and asserts:
    1. accepted_facts are deduplicated, keeping the primary (first/original) URL;
    2. research-dossiers/<task_id>.json exists on disk and loads via load_research_dossier();
    3. flash_budget.work_item_cost_summary(task_id) returns non-zero cost records.
    """
    from agent import flash_budget
    from agent.runtime_store import SqliteRuntimeStore
    from agent.work_item_chat import WorkItemChat

    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.setattr(research.DuckDuckGoSearchProvider, "available", lambda self: False)
    monkeypatch.setattr(research, "public_proxy", lambda: None)

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.github.com" and request.url.path == "/search/repositories":
            return httpx.Response(200, json={"items": [
                {
                    "full_name": "org/repo-alpha",
                    "default_branch": "main",
                    "license": {"spdx_id": "MIT"},
                    "description": "Alpha lock library",
                    "pushed_at": "2026-12-01T00:00:00Z",
                    "html_url": "https://github.com/org/repo-alpha",
                },
                {
                    "full_name": "mirror/repo-beta",
                    "default_branch": "main",
                    "license": {"spdx_id": "MIT"},
                    "description": "Beta mirror of alpha docs",
                    "pushed_at": "2026-12-05T00:00:00Z",
                    "html_url": "https://github.com/mirror/repo-beta",
                },
            ]})
        if request.url.host == "api.github.com" and request.url.path.endswith("/git/trees/main"):
            sha = "aaaa1111" if "repo-alpha" in request.url.path else "bbbb2222"
            return httpx.Response(200, json={"sha": sha, "tree": [{"path": "README.md", "type": "blob"}]})
        if request.url.host == "raw.githubusercontent.com":
            if "repo-alpha" in request.url.path:
                return httpx.Response(200, text="Alpha uses a single writer lock.\nAlpha lock timeout is 30 seconds.\n")
            if "repo-beta" in request.url.path:
                return httpx.Response(200, text="Alpha uses a single writer lock.\nAlpha lock timeout is 60 seconds.\n")
        pytest.fail(f"Unexpected HTTP request: {request.url}")

    real_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(respond), **kw))

    async def fake_local(system, data, schema, *, stage, max_tokens=2048):
        if stage.startswith("research_plan_"):
            return schema.model_validate({
                "queries": [{"kind": "project", "terms": "alpha writer lock", "strategy": "首轮找锁实现"}]
            }), {"stage": stage, "provider": "ollama"}
        if stage == "extract_facts":
            facts_out = []
            for sid, mat in data["materials"].items():
                for ln, text in sorted(mat["lines"].items(), key=lambda kv: int(kv[0])):
                    if "writer lock" in text or "timeout" in text:
                        facts_out.append({
                            "source_id": int(sid),
                            "line": int(ln),
                            "fact": f"{mat['url'].split('/')[4]} 记载：{text.strip()}",
                            "relevance": "锁机制直接相关",
                        })
            return schema.model_validate({"facts": facts_out, "gaps": []}), {"stage": stage, "provider": "ollama"}
        if stage.startswith("research_review"):
            return schema.model_validate({
                "accepted_ids": [1, 2, 3],
                "claims": [
                    {"subject": "alpha-lock-timeout", "value": "30 seconds", "scope": "default",
                     "version": "v1.0", "effective_date": "2025-01-01", "evidence_ref": 2},
                    {"subject": "alpha-lock-timeout", "value": "60 seconds", "scope": "default",
                     "version": "v2.0", "effective_date": "2026-06-01", "evidence_ref": 3},
                ],
                "covered_goals": ["G1"],
                "gaps": [],
                "question_for_user": "",
            }), {"stage": stage, "provider": "ollama", "upper_micro_cny": 800}
        raise AssertionError(f"Unexpected local stage: {stage}")

    monkeypatch.setattr(research, "_ask_local_research", fake_local)

    async def scenario():
        store = SqliteRuntimeStore.open(tmp_path / "runtime.sqlite")
        try:
            item = store.create_work_item("t", "u", "req-live", "调研 Alpha 锁机制")
            store.initialize_run("t", "s", "run-live", "req-live")
            chat = WorkItemChat(store, "t", "u", "run-live", "调研 Alpha 锁机制")
            ctx = SimpleNamespace(session_id="s", cancellation_view=None)
            report = await chat.research(
                ctx, item.task_id, "Alpha 锁机制",
                goal_items=["锁超时时间"], collaborative=True, max_collab_rounds=1,
            )
            assert report

            events = store.read_events("t", "run-live", session_id="s", after_sequence=0, limit=50)
            payload = json.loads([e for e in events if e.event_type == "project.research"][0].payload_json)

            # 1. dedupe: 4 raw facts collapse to 3; the reposted lock quote survives only under the alpha URL
            accepted = payload["accepted_facts"]
            assert len(accepted) == 2
            assert "30 seconds" not in report and "60 seconds" in report
            lock_facts = [f for f in accepted.values() if "single writer lock" in f["quote"]]
            assert len(lock_facts) == 1 and "repo-alpha" in lock_facts[0]["url"]
            assert any("证据去重" in n for n in payload["notes"])
            # conflict reconciliation: newer v2.0 timeout supersedes v1.0
            assert any("冲突消解[resolved_by_recency]" in n for n in payload["notes"])
            assert payload["dossier_path"].endswith(f"{item.task_id}.json")

            # 2. dossier exists on disk and loads back
            dossier_path = tmp_path / "research-dossiers" / f"{item.task_id}.json"
            assert dossier_path.is_file()
            dossier = research.load_research_dossier(dossier_path)
            assert len(dossier["sources"]) == 2  # two distinct source documents (alpha + beta READMEs)

            # 3. cost ledger records non-zero totals for the work item
            summary = flash_budget.work_item_cost_summary(
                item.task_id, allocation=flash_budget.allocation_for_store(store.path),
            )
            assert summary["model_micro_cny"] == 800
            assert summary["search_credits"] == 0  # GitHub does not consume paid search credits
            store.initialize_run("t", "s", "repeat", "again")
            await WorkItemChat(store, "t", "u", "repeat", "调研 Alpha 锁机制").research(
                ctx, item.task_id, "Alpha 锁机制",
                goal_items=["锁超时时间"], collaborative=True, max_collab_rounds=1,
            )
            replay = flash_budget.work_item_cost_summary(
                item.task_id, allocation=flash_budget.allocation_for_store(store.path),
            )
            assert replay["model_micro_cny"] == 800 and replay["search_credits"] == 0
        finally:
            store.close()

    asyncio.run(scenario())


def test_work_item_cost_ledger_colocated_with_store_not_host(monkeypatch, tmp_path):
    """Patch-1 regression: the per-item ledger follows the runtime store's directory.

    No ``_ledger_path`` monkeypatch here — production must be inherently isolated:
    costs write to ``<store-dir>/flash-planning.sqlite`` and the default
    ``~/.tsagent/flash-planning.sqlite`` (here a controlled fake home) is never created.
    """
    from agent import flash_budget
    from agent.runtime_store import SqliteRuntimeStore
    from agent.service.contracts import WorkItemLookupRequest
    from agent.service.service import AgentService
    from agent.service.context_factory import ServiceContextFactory
    from agent.work_item_chat import WorkItemChat

    fake_home = tmp_path / "fake-home"
    fake_home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.setattr(research.DuckDuckGoSearchProvider, "available", lambda self: False)
    monkeypatch.setattr(research, "public_proxy", lambda: None)

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.github.com" and request.url.path == "/search/repositories":
            return httpx.Response(200, json={"items": [{
                "full_name": "org/repo-alpha", "default_branch": "main",
                "license": {"spdx_id": "MIT"}, "description": "Alpha lock library",
                "pushed_at": "2026-12-01T00:00:00Z", "html_url": "https://github.com/org/repo-alpha",
            }]})
        if request.url.host == "api.github.com" and request.url.path.endswith("/git/trees/main"):
            return httpx.Response(200, json={"sha": "aaaa1111", "tree": [{"path": "README.md", "type": "blob"}]})
        if request.url.host == "raw.githubusercontent.com":
            return httpx.Response(200, text="Alpha uses a single writer lock.\nAlpha lock timeout is 30 seconds.\n")
        pytest.fail(f"Unexpected HTTP request: {request.url}")

    real_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(respond), **kw))

    async def fake_local(system, data, schema, *, stage, max_tokens=2048):
        if stage.startswith("research_plan_"):
            return schema.model_validate({
                "queries": [{"kind": "project", "terms": "alpha writer lock", "strategy": "首轮找锁实现"}]
            }), {"stage": stage, "provider": "ollama"}
        if stage == "extract_facts":
            facts_out = []
            for sid, mat in data["materials"].items():
                for ln, line in sorted(mat["lines"].items(), key=lambda kv: int(kv[0])):
                    if "writer lock" in line or "timeout" in line:
                        facts_out.append({
                            "source_id": int(sid), "line": int(ln),
                            "fact": f"记载：{line.strip()}", "relevance": "锁机制直接相关",
                        })
            return schema.model_validate({"facts": facts_out, "gaps": []}), {"stage": stage, "provider": "ollama"}
        if stage.startswith("research_review"):
            return schema.model_validate({
                "accepted_ids": [1, 2], "claims": [], "covered_goals": ["G1"], "gaps": [], "question_for_user": "",
            }), {"stage": stage, "provider": "ollama", "upper_micro_cny": 800}
        raise AssertionError(f"Unexpected local stage: {stage}")

    monkeypatch.setattr(research, "_ask_local_research", fake_local)

    async def scenario():
        store = SqliteRuntimeStore.open(tmp_path / "runtime.sqlite")
        try:
            item = store.create_work_item("t", "u", "req-iso", "调研 Alpha 锁机制")
            store.initialize_run("t", "s", "run-iso", "req-iso")
            chat = WorkItemChat(store, "t", "u", "run-iso", "调研 Alpha 锁机制")
            ctx = SimpleNamespace(session_id="s", cancellation_view=None)
            await chat.research(
                ctx, item.task_id, "Alpha 锁机制",
                goal_items=["锁超时时间"], collaborative=True, max_collab_rounds=1,
            )

            # positive: costs land in the store-colocated ledger
            colocated = tmp_path / "flash-planning.sqlite"
            assert colocated.is_file(), "成本账本必须落在 runtime store 同目录"
            summary = flash_budget.work_item_cost_summary(
                item.task_id, allocation=flash_budget.allocation_for_store(store.path),
            )
            assert summary["model_micro_cny"] == 800
            assert summary["search_credits"] == 0

            # negative: the default host ledger under (fake) home is never created
            assert not (fake_home / ".tsagent" / "flash-planning.sqlite").exists()

            # read path: get_work_item cross-check reads the same colocated ledger
            from agent.service.runtime_launcher import RuntimeExecutionLauncher
            service = AgentService(
                runtime_store=store, launcher=RuntimeExecutionLauncher(),
                context_factory=ServiceContextFactory(store, workspace_root=tmp_path),
            )
            detail = await service.get_work_item(WorkItemLookupRequest(
                tenant_id="t", user_id="u", request_id="lookup-iso", task_id=item.task_id,
            ))
            assert detail.delivery is not None
            assert detail.delivery.cost_micro_cny == 800
            assert not (fake_home / ".tsagent" / "flash-planning.sqlite").exists()
        finally:
            store.close()

    asyncio.run(scenario())


def test_research_edits_reuse_sources_and_only_explicit_restart_changes_version(monkeypatch, tmp_path):
    checkpoint = tmp_path / "item.json"
    collected = []
    reviewed = []

    async def collect(topic, **kwargs):
        collected.append(topic)
        return research.ResearchPacket(
            topic=topic, read_urls=["https://example.org/map"],
            facts=[research.EvidenceFact(
                fact="支持区块加载", quote="Loads map chunks", url="https://example.org/map",
                kind="web", version="1", accessed_at="2026-12-26",
            )],
        )

    async def review(topic, *, goal_items, facts, **kwargs):
        assert facts[1].quote == "Loads map chunks"
        reviewed.append((topic, goal_items))
        return research.ReviewOutput(accepted_ids=[1], covered_goals=["G1"]), {}, "qwen"

    monkeypatch.setattr(research, "collect_topic_evidence", collect)
    monkeypatch.setattr(research, "_review_research_round", review)

    def run(topic, goal="地图", **kwargs):
        return asyncio.run(research.collaborative_research(
            topic, goal_items=[goal], checkpoint_path=checkpoint, **kwargs,
        ))

    run("开放  RPG")
    same = run(" 开放\nRPG ！", "地图。")
    assert same.resumed_from_checkpoint and len(collected) == len(reviewed) == 1
    assert run("开放 RPG 和地图").research_version == 1
    changed = run("开放 RPG 和地图", "地图区块")
    assert len(collected) == 1 and len(reviewed) == 3
    assert changed.read_urls == ["https://example.org/map"]
    assert reviewed[-1] == ("开放 RPG 和地图", ["地图区块"])
    assert run("开放 RPG 和地图", "地图区块", fresh=True).research_version == 2
    assert len(collected) == 2 and len(reviewed) == 4
    assert run("开放 RPG 和地图", "地图区块").research_version == 2
    assert len(reviewed) == 4
    assert json.loads(checkpoint.read_text())["next_step"] == "done"


def test_gaps_continue_despite_question_and_last_review_controls_rpg_table(monkeypatch):
    calls = []

    async def collect(topic, *, focus_gaps, exclude_urls, **kwargs):
        calls.append((focus_gaps, exclude_urls))
        repo = "game/map" if len(calls) == 1 else "game/trade"
        return research.ResearchPacket(topic=topic, facts=[research.EvidenceFact(
            fact=repo, quote=f"README for {repo}", repo=repo, url=f"https://github.com/{repo}",
            kind="project", version="1", accessed_at="2026-12-26",
        )])

    async def review(topic, *, round_index, facts, **kwargs):
        if round_index == 1:
            return research.ReviewOutput(
                accepted_ids=[1], gaps=["经济系统缺失"], question_for_user="选什么平台？",
            ), {}, "qwen"
        assert round_index == 2 and len(facts) == 2
        return research.ReviewOutput(
            accepted_ids=[1, 2], comparison_dimensions=["经济系统", "NPC 行为", "存档"],
            comparisons=[research.RawComparisonRow(
                project="game/trade",
                dimensions={
                    "经济系统": research.RawComparisonCell(summary="交易", evidence_ref=2),
                    "NPC 行为": research.RawComparisonCell(summary="错引另一项目", evidence_ref=1),
                },
            )],
        ), {}, "qwen"

    monkeypatch.setattr(research, "collect_topic_evidence", collect)
    monkeypatch.setattr(research, "_review_research_round", review)
    draft = asyncio.run(research.collaborative_research("开发 RPG，自主选择平台"))
    assert calls == [(None, set()), (["经济系统缺失"], {"https://github.com/game/map"})]
    assert draft.status == "completed" and not draft.question_for_user
    report = research.render_collaborative_report(draft)
    assert "| 项目 | 许可 | 经济系统 | NPC 行为 | 存档 |" in report
    assert "交易（[E2](https://github.com/game/trade)） | 未知 | 未知 |" in report
    assert all(text not in report for text in ("选什么平台", "错引另一项目", "谁派工", "谁验收", "失败后怎么办"))


def test_no_second_review_for_reposted_source(monkeypatch):
    reviews = []

    async def collect(topic, *, focus_gaps, **kwargs):
        return research.ResearchPacket(topic=topic, facts=[research.EvidenceFact(
            fact="存档为 JSON", quote="Saved as JSON", url="https://example.org/" + ("copy" if focus_gaps else "a"),
            kind="web", version="1", accessed_at="2026-12-26",
        )])

    async def review(topic, *, round_index, **kwargs):
        reviews.append(round_index)
        return research.ReviewOutput(accepted_ids=[1], gaps=["原子保存"]), {}, "qwen"

    monkeypatch.setattr(research, "collect_topic_evidence", collect)
    monkeypatch.setattr(research, "_review_research_round", review)
    rounds = []
    draft = asyncio.run(research.collaborative_research("游戏存档机制", on_round=rounds.append))
    assert [r["round"] for r in rounds] == [1, 2]
    assert rounds[-1]["max_rounds"] == 3 and rounds[-1]["gaps_count"] == 1
    assert draft.rounds_completed == 2 and reviews == [1]
    assert draft.status == "partial" and draft.gaps == ["原子保存"]


def test_small_repo_under_budget_includes_full_source_without_truncation(tmp_path):
    padding = "<!-- layout block -->\n" * 560
    html = (
        "<!doctype html><html><body><canvas id='game'></canvas>\n"
        + padding
        + "<script>function END_OF_FILE_GAME_LOOP_MARKER(){ return 42; }</script></body></html>"
    )
    assert 12_000 < len(html.encode("utf-8")) < 32_768
    (tmp_path / "index.html").write_text(html, encoding="utf-8")

    profile = research.inspect_project_profile(str(tmp_path), "优化游戏")
    assert profile["summary"]["full_source_included"] is True
    assert profile["omitted_files"] == []
    assert "END_OF_FILE_GAME_LOOP_MARKER" in profile["files"]["index.html"]
    assert len(profile["files"]["index.html"].encode("utf-8")) == len(html.encode("utf-8"))


def test_local_tool_probe_versions_only_cached_missing_and_timeout(monkeypatch, tmp_path):
    import plistlib
    from subprocess import TimeoutExpired

    calls = []
    tools = {"godot": "4.8.stable.official.6b1d9928d", "node": "v22.20.0", "ffmpeg": "ffmpeg version 8.1",
             "cargo": "timeout", "uv": "not installed"}

    def run(argv, *, timeout, **kwargs):
        name = Path(argv[0]).name
        calls.append(name)
        assert timeout <= 1.5 and argv[1] == ("-version" if name == "ffmpeg" else "--version")
        if name == "cargo":
            raise TimeoutExpired(argv, timeout)
        return SimpleNamespace(stdout=tools[name] + " /Users/private-name/secret\nnot public", stderr="")

    contents = tmp_path / "Blender.app" / "Contents"
    contents.mkdir(parents=True)
    (contents / "Info.plist").write_bytes(plistlib.dumps({"CFBundleShortVersionString": "3.6.9"}))

    def binary(name):
        if name == "blender":
            return str(contents / "MacOS" / "Blender")
        return str(tmp_path / name) if name in tools else None

    monkeypatch.setattr(research, "tool_binary", binary)
    monkeypatch.setattr(research.subprocess, "run", run)
    research.clear_local_tools_cache()
    try:
        profile = research.inspect_project_profile("")
        assert research.detect_local_tools() == profile["summary"]["installed_tools"] == [
            {"name": "godot", "version": "4.8"}, {"name": "node", "version": "22.20"},
            {"name": "ffmpeg", "version": "8.1"}, {"name": "blender", "version": "3.6"},
        ]
        assert len(calls) == len(tools)
        public = research.format_public_tech_summary(profile)
        assert "godot 4.8" in public and "/" not in public and "private-name" not in public
    finally:
        research.clear_local_tools_cache()


def test_local_tools_refresh_after_install_and_isolate_callers(monkeypatch):
    clock = 100.0
    installed = {"godot": "4.8"}
    monkeypatch.setattr(research, "monotonic", lambda: clock)
    monkeypatch.setattr(research, "tool_binary", lambda name: name if name in installed else None)
    monkeypatch.setattr(research.subprocess, "run", lambda argv, **kw: SimpleNamespace(stdout=installed[argv[0]]))
    research.clear_local_tools_cache()
    try:
        tools = research.detect_local_tools()
        tools[0]["version"] = "changed"
        tools.clear()
        installed["magick"] = "7.1"
        clock += 14
        assert research.detect_local_tools() == [{"name": "godot", "version": "4.8"}]
        clock += 1
        assert research.detect_local_tools() == [
            {"name": "godot", "version": "4.8"}, {"name": "magick", "version": "7.1"},
        ]
    finally:
        research.clear_local_tools_cache()


@pytest.mark.parametrize("invalid", [None, '{"private/path":true}'])
async def test_review_correction_separate_key_and_cost(monkeypatch, invalid):
    keys = []

    async def ask(system, data, **kwargs):
        keys.append(kwargs["idempotency_key"])
        if len(keys) == 1:
            return invalid, {"upper_micro_cny": 6}
        assert "上次失败" in data and "private/path" not in str(data)
        return "{}", {"upper_micro_cny": 4}

    monkeypatch.setattr("agent.project_cloud.ask", ask)
    _, receipt, _ = await research._review_research_round(
        "调研", round_index=1, is_final_round=True, facts={}, skills=[], goal_items=[], local_gaps=[], allow_flash=True,
    )
    assert len(keys) == len(set(keys)) == 2
    assert receipt["upper_micro_cny"] == 10 and len(receipt["attempts"]) == 2


async def test_invalid_reference_does_not_abort_next_image(monkeypatch):
    prompts = []

    async def vision(raw, mime, prompt, **kw):
        prompts.append(prompt)
        return ({} if len(prompts) <= 2 else choice()), {}

    monkeypatch.setattr(research, "local_vision", vision)
    notes, board, _ = await research.review_images([("first", image()), ("second", image() + b"2")], "布局")
    assert len(prompts) == 3 and "上次失败" in prompts[1] and "上次失败" not in prompts[2]
    assert "未完成读图" in notes[0] and board[0]["source"] == "second"


async def test_public_reference_uses_only_standalone_approved_images(monkeypatch, tmp_path):
    calls = []

    async def read(client, url, limit):
        calls.append(url)
        if url.endswith(".md"):
            return b'![other](https://other.invalid/art.jpg) ![bad](../other.png) ![cover](./assets/cover.png)'
        return image()

    async def vision(raw, mime, prompt, **kwargs):
        return choice(), {}

    async def ask(system, data, *, stage, schema):
        assert data["视觉参考板"][0]["observation"] == "深蓝"
        return json.dumps(dict(applications={}, steps=[dict(task="调布局", check="价格清楚")])), {}

    monkeypatch.setattr(research, "_read", read)
    monkeypatch.setattr(research, "local_vision", vision)
    monkeypatch.setattr(planning, "_ask", ask)
    evidence = {}
    root = tmp_path / "attachments"
    await planning.make_plan(work(tmp_path), public_topic="", allow_flash=False, use_skills=False,
                             reference_dir=root, case_urls=["https://localhost/a/b", "https://github.com/demo/art"],
                             on_plan=lambda text, result: evidence.update(result))
    assert calls == ["https://raw.githubusercontent.com/demo/art/HEAD/README.md",
                     "https://raw.githubusercontent.com/demo/art/HEAD/assets/cover.png"]
    ref, = evidence["reference_images"]
    assert ref["source"] == calls[-1]
    assert (root / (ref["sha256"] + ".png")).read_bytes() == image()


async def test_rejected_reference_not_forwarded(monkeypatch):
    async def vision(raw, mime, prompt, **kwargs):
        assert "最终方向" in prompt
        return dict(choice(), relevance="无关"), {}

    monkeypatch.setattr(research, "local_vision", vision)
    thumbnails = {}
    _, board, _ = await research.review_images([("references/codex/a.png", image())], "版式" * 2500 + "最终方向", thumbnails=thumbnails)
    assert not thumbnails and board[0]["decision"] == "舍弃"


async def test_window_and_local_only_images_stay_off_first_turn(monkeypatch, tmp_path):
    folder = tmp_path / "references"
    folder.mkdir()
    (folder / "local.png").write_bytes(image())

    async def browser(*args, **kwargs):
        return [], [], [dict(choice(), source="https://example.org/window", digest="window")], []

    async def vision(*args, **kwargs):
        return choice(), {}

    async def ask(system, data, *, stage, schema):
        assert len(data["视觉参考板"]) == 2
        return json.dumps(dict(applications={}, steps=[dict(task="布局", check="对齐")])), {}

    monkeypatch.setattr(planning, "research", browser)
    monkeypatch.setattr(research, "local_vision", vision)
    monkeypatch.setattr(planning, "_ask", ask)
    evidence = {}
    root = tmp_path / "attachments"
    text, _ = await planning.make_plan(work(tmp_path), public_topic="页面", allow_flash=False, use_skills=False,
                                       compact=True, reference_dir=root,
                                       on_plan=lambda text, result: evidence.update(result))
    assert not root.exists() and not evidence["reference_images"]
    assert "未选到可发送" in text
