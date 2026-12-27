"""Omni chat through the real planner and service with scripted intent decisions."""
import asyncio

from agent.service.contracts import CreateSessionRequest, EventStreamRequest, StartRunRequest
from tests.test_ha_r1_harness import intent, service_at, setup_provider


async def turn(service, store, text, key, *, planet="sun", human=True):
    request = StartRunRequest(
        tenant_id="t", user_id="u", session_id="chat", request_id=key,
        origin_planet=planet, user_utterance=human, request_text=text,
    )
    run = await service.start_run(request)
    events = EventStreamRequest(
        tenant_id="t", user_id="u", session_id="chat", run_id=run.run_id, request_id=f"events-{key}",
    )
    async for _ in service.stream_events(events):
        pass
    snapshot = store.read_run_snapshot("t", run.run_id, session_id="chat")
    assert snapshot.head.run_status == "COMPLETED", snapshot
    return snapshot.output.text


def decision(text, action, task_id=""):
    return text, dict(intent(text), action=f"item.{action}", work_item_id=task_id)


def test_omni_association_and_scope(monkeypatch, tmp_path):
    monkeypatch.setenv("TSAGENT_QWEN_PORT", "1")
    async def scenario():
        service, store = service_at(tmp_path)
        try:
            item = store.create_work_item("t", "u", "badge", "设计一枚行星徽章")
            store.update_work_item("t", "u", item.task_id, goal="设计徽章", next_step="先画小样")
            other = store.create_work_item("t", "u", "other", "整理任务列表")
            foreign = store.create_work_item("t", "bob", "f", "其他人的秘密")
            note = "先记一下，外环再加宽一点"
            provider = setup_provider(monkeypatch, [
                decision(note, "note", item.task_id),
                decision("开始徽章项目", "start", item.task_id),
                decision("徽章进展呢", "status", item.task_id),
                decision("继续那个", "continue", foreign.task_id),
                decision("暂停徽章", "pause", item.task_id),
            ])
            assert item.task_id in await turn(service, store, note, "n")
            assert "其他人的秘密" not in provider.calls[0]
            assert item.task_id in provider.calls[0] and other.task_id in provider.calls[0]
            template = provider.calls[0].split("输出 JSON:")[1].split("Domain 说明")[0]
            assert '"work_item_action"' not in template and '"work_item_id"' in template
            current = store.get_work_item("t", "u", item.task_id)
            assert current.next_step == "先画小样\n" + note
            assert current.goal == "设计徽章" and not current.scope_requested
            assert "等待你确认" in await turn(service, store, "开始徽章项目", "s")
            assert store.get_work_item("t", "u", item.task_id).scope_requested
            assert not store.work_item_plan("t", "u", item.task_id)
            assert note in await turn(service, store, "徽章进展呢", "p")
            assert "还没确定" in await turn(service, store, "继续那个", "c")
            assert "没有取消" in await turn(service, store, "暂停徽章", "pause")
            assert not store.list_work_item_runs("t", item.task_id)
            assert store.get_work_item("t", "u", other.task_id) == other
            assert len(provider.calls) == 5
        finally:
            await service.close()
    asyncio.run(scenario())


def test_capture_does_not_start_and_replay_is_safe(monkeypatch, tmp_path):
    text = "记一下想做个灵感页"
    provider = setup_provider(monkeypatch, [decision(text, "capture")])

    async def scenario():
        service, store = service_at(tmp_path)
        try:
            for _ in range(2):
                assert "已记入收集箱" in await turn(service, store, text, "capture")
            item, = store.list_work_items("t", "u")
            assert item.original_text == text and not item.scope_requested
            assert not store.list_pending_work_item_actions("t", "u", 10)
            assert len(provider.calls) == 1
        finally:
            await service.close()
    asyncio.run(scenario())


def test_continue_reports_adopted_commit_despite_newer_failure(monkeypatch, tmp_path):
    async def scenario():
        service, store = service_at(tmp_path)
        try:
            item = store.create_work_item("t", "u", "idea", "编辑器")
            for run_id, status, digit, code in [("v2", "COMPLETED", "2", 0), ("v3", "FAILED_TERMINAL", "3", 1)]:
                store.initialize_run("t", item.session_id, run_id, request_id=run_id, task_id=item.task_id, run_status=status)
                store.record_work_item_verification(
                    "t", item.task_id, run_id, base_commit="1"*40, candidate_commit=digit*40,
                    command="pytest", exit_code=code,
                )
                if code == 0:
                    store.adopt_work_item_version("t", "u", item.task_id, run_id)
            text = "从上次采用的编辑器继续"
            setup_provider(monkeypatch, [decision(text, "continue", item.task_id)])
            answer = await turn(service, store, text, "next")
            assert "222222222222" in answer and "333333333333" not in answer
            assert "FAILED_TERMINAL" in answer
            assert len(store.list_work_item_runs("t", item.task_id)) == 2
        finally:
            await service.close()
    asyncio.run(scenario())


def test_no_item_context_for_machine_or_other_workstation(monkeypatch, tmp_path):
    async def scenario():
        service, store = service_at(tmp_path)
        try:
            store.create_work_item("t", "u", "idea", "这是私有的项目标题")
            text = "为什么日出时天空会变红"
            provider = setup_provider(monkeypatch, [
                entry for _ in range(2)
                for entry in [decision(text, "capture"), (text, "因为散射")]
            ])
            for i, (planet, human) in enumerate([("sun", False), ("mars", True)]):
                assert "散射" in await turn(service, store, text, f"k{i}", planet=planet, human=human)
            assert all("这是私有的项目标题" not in call for call in provider.calls)
            assert len(store.list_work_items("t", "u")) == 1
        finally:
            await service.close()
    asyncio.run(scenario())


def test_ordinary_omni_question_does_not_manage_items(monkeypatch, tmp_path):
    async def scenario():
        service, store = service_at(tmp_path)
        try:
            item = store.create_work_item("t", "u", "idea", "备忘示例 api_key=synthetic-secret")
            text = "你觉得这个配色合适吗"
            provider = setup_provider(monkeypatch, [(text, intent(text)), (text, "可以试试暖色")])
            assert "暖色" in await turn(service, store, text, "opinion")
            assert "备忘示例" in provider.calls[0]
            assert "备忘示例" not in provider.calls[1]
            assert all("synthetic-secret" not in call for call in provider.calls)
            assert store.list_work_items("t", "u") == [item]
        finally:
            await service.close()
    asyncio.run(scenario())


def test_omni_continue_hands_authorized_item_to_aelia(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    async def scenario():
        service, store = service_at(tmp_path)
        try:
            item = store.create_work_item("t", "u", "lamp", "灯下异闻录")
            store.upsert_workspace("t", "game", path=str(tmp_path))
            store.confirm_work_item(
                "t", "u", item.task_id, workspace_id="game", registered_path=str(tmp_path),
                repository_root=str(tmp_path), baseline_commit="abc", goal="修正利息",
                allowed_paths=("index.html",), verification_command="python verify.py", aelia_managed=True,
            )
            dispatch = AsyncMock(return_value=SimpleNamespace(run_id="managed-run"))
            monkeypatch.setattr(service, "start_work_item", dispatch)
            text = "继续灯下异闻录"
            setup_provider(monkeypatch, [decision(text, "continue", item.task_id)])
            assert "managed-run" in await turn(service, store, text, "go")
            dispatch.assert_awaited_once()
            request, = dispatch.await_args.args
            assert request.task_id == item.task_id and request.approved_model == "aelia"
        finally:
            await service.close()
            store.close()

    asyncio.run(scenario())


def test_user_omni_stays_local_with_cloud_default(monkeypatch, tmp_path):
    from agent.llm import application_llm
    from agent.service.run_projector import request_model_configuration

    monkeypatch.setattr(application_llm, "_provider_mode", "deepseek")
    monkeypatch.delenv("TSAGENT_QWEN_PORT", raising=False)
    text = "记下一个新想法"
    setup_provider(monkeypatch, [decision(text, "capture"), decision(text, "capture")])

    async def scenario():
        service, store = service_at(tmp_path)
        try:
            for key, expected in (("local", "ollama"), ("mini", "llama_cpp")):
                if key == "mini":
                    monkeypatch.setenv("TSAGENT_QWEN_PORT", "18084")
                handle = await service.start_run(StartRunRequest(
                    tenant_id="t", user_id="u", session_id="chat", request_id=key,
                    origin_planet="sun", request_text=text,
                ))
                async for _ in service.stream_events(EventStreamRequest(
                    tenant_id="t", user_id="u", session_id="chat", request_id=key, run_id=handle.run_id,
                )):
                    pass
                snap = store.read_run_snapshot("t", handle.run_id, session_id="chat")
                assert request_model_configuration(snap).provider_mode == expected
            assert application_llm.provider_mode == "deepseek"
        finally:
            await service.close()
    asyncio.run(scenario())


def test_rpg_research_resumes_on_punctuation_and_supplies_planning_context(tmp_path, monkeypatch):
    from contextlib import closing
    from types import SimpleNamespace

    from agent import project_planning, project_research as research
    from agent.memory import long_term
    from agent.runtime_store import SqliteRuntimeStore
    from agent.work_item_chat import WorkItemChat

    monkeypatch.setattr(long_term, "FACTS_DB_PATH", tmp_path / "facts.db")
    topic = "开发开放式 RPG，直到达到可玩标准"
    calls = []
    prompts = {}

    async def collect(text, **kwargs):
        calls.append("collect")
        return research.ResearchPacket(topic=text, facts=[research.EvidenceFact(
            fact="文档描述库存驱动价格", quote="Private quote omitted from brief",
            url="https://github.com/org/rpg/blob/123/README.md", repo="org/rpg",
            kind="project", version="123", accessed_at="2026-12-26",
        )])

    async def review(text, **kwargs):
        calls.append("review")
        return research.ReviewOutput(
            accepted_ids=[1], covered_goals=["G1"], gaps=["存档资料不足"],
            recommendations=[research.RawRecommendation(
                decision="先做交易原型", rationale="库存影响价格", verify_check="运行交易测试", evidence_refs=[1],
            )],
        ), {}, "qwen"

    async def ask(system, data, *, stage, schema):
        prompts[stage] = data
        if stage == "skills":
            return '{"skills":[],"public_skill":"","facts":[]}', {}
        assert stage == "plan" and "未验证" in system
        return '{"applications":{},"steps":[{"task":"实现交易","check":"减少库存"}],"trial":"购买"}', {}

    monkeypatch.setattr(research, "collect_topic_evidence", collect)
    monkeypatch.setattr(research, "_review_research_round", review)
    monkeypatch.setattr(project_planning, "_ask", ask)

    async def scenario(store):
        item = store.create_work_item("t", "u", "capture", "游戏测试")
        store.append_work_item_note("t", "u", item.task_id, "保留备忘")
        ctx = SimpleNamespace(session_id="chat", cancellation_view=None)
        for run, public_topic in (("r1", topic), ("r2", topic + "。")):
            store.initialize_run("t", "chat", run, run)
            chat = WorkItemChat(store, "t", "u", run, "调研")
            await chat.research(ctx, item.task_id, public_topic, goal_items=["经济系统", "存档"], max_collab_rounds=1)
        assert calls == ["collect", "review"]
        assert [p.name for p in (tmp_path / "research-checkpoints").iterdir()] == [f"{item.task_id}.json"]
        assert (tmp_path / "research-dossiers" / f"{item.task_id}.json").is_file()
        event = store.latest_work_item_research("t", item.task_id)["payload"]
        assert event["resumed_from_checkpoint"] and event["research_version"] == 1
        current = store.get_work_item("t", "u", item.task_id)
        assert current.original_text == "游戏测试" and current.goal == topic + "\n经济系统\n存档"
        assert current.next_step == "保留备忘" and not current.scope_requested
        store.initialize_run("t", "chat", "plan", "plan")
        plan = await WorkItemChat(store, "t", "u", "plan", "请规划").plan(ctx, item.task_id)
        assert "实现交易" in plan
        for stage in ("skills", "plan"):
            brief = prompts[stage]
            assert brief["原始想法"] == "游戏测试" and brief["目标"] == current.goal
            prior = brief["已有调研"]
            assert prior["accepted_facts"][0]["fact"] == "文档描述库存驱动价格"
            assert prior["recommendations"][0]["decision"] == "先做交易原型"
            assert "存档资料不足" in prior["gaps"] and prior["goal_slots"][1]["status"] == "missing"
            assert "Private quote" not in str(prior)

        store.update_work_item("t", "u", item.task_id, goal="用户亲自改的目标", next_step="不动")
        store.initialize_run("t", "chat", "r3", "r3")
        await WorkItemChat(store, "t", "u", "r3", "调研").research(ctx, item.task_id, "完全不同的课题")
        unchanged = store.get_work_item("t", "u", item.task_id)
        assert unchanged.goal == "用户亲自改的目标" and unchanged.next_step == "不动"
        latest = project_planning.prior_research_for_item(store, "t", item.task_id)
        assert latest["topic"] == "完全不同的课题" and not latest["recommendations"]

    with closing(SqliteRuntimeStore.open(tmp_path / "runtime.db")) as store:
        asyncio.run(scenario(store))


def test_chat_has_no_workspace_or_work_item_commands(monkeypatch, tmp_path):
    """Even a session with an old project binding must open a workspace-free chat."""
    from agent.service.run_projector import request_workspace_root

    async def scenario():
        service, store = service_at(tmp_path)
        try:
            (tmp_path / "AGENTS.md").write_text("PRIVATE_PROJECT_NOTE")
            store.create_work_item("t", "u", "idea", "PRIVATE_ITEM")
            provider = setup_provider(monkeypatch, [
                ("第一问", intent("第一问", domain="聊天", action="chat")),
                ("第一问", "答复一"),
                ("第二问", intent("第二问", domain="聊天", action="chat", context_needs={"repository": True})),
                ("第二问", "答复二"),
                ("第三问", intent("第三问", domain="聊天", action="chat")),
                ("第三问", "答复三"),
            ])
            for key, text, expected in [("one", "第一问", "答复一"), ("two", "第二问", "答复二"), ("three", "第三问", "答复三")]:
                request = StartRunRequest(tenant_id="t", user_id="u", session_id="light", request_id=key,
                                          origin_planet="sun", metadata={"chat_only": True}, request_text=text)
                run = await service.start_run(request)
                async for _ in service.stream_events(EventStreamRequest(
                    tenant_id="t", user_id="u", session_id="light", run_id=run.run_id, request_id="events-" + key,
                )):
                    pass
                snapshot = store.read_run_snapshot("t", run.run_id, session_id="light")
                assert snapshot.head.run_status == "COMPLETED" and snapshot.output.text == expected, snapshot
                assert request_workspace_root(snapshot) == ""
                if key == "two":
                    edit_id = run.run_id
                if key == "one":
                    assert not store.session_workspace_id("t", "light")
                    store.upsert_workspace("t", "old-project", path=str(tmp_path))
                    store.assign_session_workspace("t", "light", "old-project")
            assert store.session_workspace_id("t", "light") == "old-project"
            assert "当前是 Chat" in provider.calls[-1]
            assert all("PRIVATE_ITEM" not in prompt and "PRIVATE_PROJECT_NOTE" not in prompt for prompt in provider.calls)
            # Editing the middle message must not import its answer or any later history,
            # even if the original conversation was compacted after that turn.
            store.write_session_summary("t", "light", through_run_id=run.run_id,
                                        through_updated_at=snapshot.head.updated_at, summary="包含后续信息")
            branch = CreateSessionRequest("t", "u", "edited", "fork", planet="sun", fork_before_run_id=edit_id)
            await service.create_session(branch)
            assert store.read_session_summary("t", "edited")["summary"] == "用户: 第一问\n助手: 答复一"
            assert not store.session_workspace_id("t", "edited")
            assert len(store.list_run_heads("t", "light")) == 3
        finally:
            await service.close()

    asyncio.run(scenario())
