"""Cheap-chat intent shortcut: greetings bypass the intent LLM call."""
import pytest
from agent.cognition.intent_engine import IntentEngine, _cheap_chat_intent


class _Ctx:
    def __init__(self, query):
        self.query = query
        self.current_file = ""
        self.resolved_references = ()
        self.run_results = ()


@pytest.mark.parametrize("text", ["你好", "hi", "谢谢", "在吗", "who are you", "拜拜"])
def test_cheap_chat_matches_greetings(text):
    r = _cheap_chat_intent(_Ctx(text))
    assert r is not None and r.domain == "chat" and not r.requires_execution


@pytest.mark.parametrize("text", [
    "帮我写个脚本", "你好帮我改下文件", "分析 output/x.py",
    "你好" * 20, "hi, can you refactor this",
])
def test_cheap_chat_rejects_real_requests(text):
    assert _cheap_chat_intent(_Ctx(text)) is None


@pytest.mark.asyncio
async def test_analyze_async_short_circuits_llm(monkeypatch):
    engine = IntentEngine()

    async def _boom(*a, **k):
        raise AssertionError("LLM must not be called for greetings")

    monkeypatch.setattr(engine, "_llm_analyze_async", _boom)
    ctx = _Ctx("你好")
    intent = await engine.analyze_async(ctx)
    assert intent.domain == "chat" and not intent.requires_execution


def test_intent_llm_defaults_to_router(monkeypatch):
    from agent.cognition import intent_engine as ie
    monkeypatch.delenv(ie.INTENT_MODEL_ENV, raising=False)
    assert ie._build_intent_llm() is ie.default_llm


def test_intent_llm_env_builds_dedicated_with_fallback(monkeypatch):
    """TSAGENT_INTENT_MODEL 设置时构建专用 provider，失败回落 router。"""
    from agent.cognition import intent_engine as ie

    calls = []

    class _FakeChat:
        def __init__(self, **kw):
            calls.append(("init", kw.get("model")))
        def invoke(self, msgs, **kw):
            raise RuntimeError("dedicated down")
        async def ainvoke(self, msgs, **kw):
            raise RuntimeError("dedicated down")

    class _Router:
        def invoke(self, msgs, **kw): return "router-answer"
        async def ainvoke(self, msgs, **kw): return "router-answer"

    monkeypatch.setenv(ie.INTENT_MODEL_ENV, "cheap-model")
    monkeypatch.setattr(
        "langchain_openai.ChatOpenAI", _FakeChat, raising=False
    ) if False else None
    # patch the import inside _build_intent_llm via module attribute
    import langchain_openai
    monkeypatch.setattr(langchain_openai, "ChatOpenAI", _FakeChat)
    monkeypatch.setattr(ie, "default_llm", _Router())

    llm = ie._build_intent_llm()
    assert calls == [("init", "cheap-model")]
    assert llm.invoke([]) == "router-answer"


def test_set_and_reset_llm():
    engine = IntentEngine()
    sentinel = object()
    engine.set_llm(sentinel)
    assert engine._llm is sentinel
    engine.reset_llm()
    assert engine._llm is not sentinel


def _ctx(query):
    from agent.cognition.cognitive_context import CognitiveContext
    return CognitiveContext(query=query)


def _chat_only_result():
    """What qwen actually returned for '点击页面上的按钮': a chat answer."""
    from agent.cognition.execution_need import RequestedOutcome
    from agent.cognition.intent_schema import IntentResult
    return IntentResult(
        domain="web",
        requires_execution=False,
        requested_outcomes=(RequestedOutcome.USER_VISIBLE_OUTPUT,),
    )


@pytest.mark.parametrize("text", [
    "点击页面上的按钮",
    "打开 http://localhost:8890 然后点击 Click me 按钮",
    "调用 browser_click 工具点击提交按钮",
    "在输入框中填入我的邮箱地址",
    "填入我的邮箱地址",
    "打开这个网页给我看",
    "滚动页面到底部",
    "click the submit button",
])
def test_browser_action_demand_repairs_missing_outcome(text):
    """Classifier gap: an imperative browser action judged chat-only must
    still enter execution — the user's plain '点击按钮' run was completing
    with task_count=0."""
    from agent.cognition.execution_need import RequestedOutcome

    merged = IntentEngine._merge_llm_analysis(
        _chat_only_result(), _ctx(text),
    )
    assert RequestedOutcome.REMOTE_INTERACTION in merged.requested_outcomes
    assert merged.requires_execution is True


@pytest.mark.parametrize("text", [
    "如何在网页上点击按钮？",
    "不要点击那个按钮",
    "什么是点击事件",
    "please do not click the link",
    "帮我看看这个网页写了什么",
    "搜索最新的行星探测新闻",
])
def test_browser_action_repair_skips_questions_and_negations(text):
    from agent.cognition.execution_need import RequestedOutcome

    merged = IntentEngine._merge_llm_analysis(
        _chat_only_result(), _ctx(text),
    )
    assert RequestedOutcome.REMOTE_INTERACTION not in merged.requested_outcomes
    assert merged.requires_execution is False
