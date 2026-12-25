"""Reproducible live wiring E2E evaluation — real Ollama, real RPC, zero cloud quota.

Every case enters through the real JSON-RPC protocol (SidecarDispatcher) or the real
``AgentService.start_run`` natural-language entry. External boundaries that are genuinely
infrastructure (the web search index, the codex CLI binary) are controlled fixtures at the
boundary — everything between them (intent, planning, dedupe, dossier, failure triage,
memory gates) is production code driven by the real local model.

Usage:
    OPENAI_API_KEY= LLM_API_KEY= P2_SECONDARY_API_KEY= TSAGENT_LLM_PROVIDER=ollama \
      PYTHONPATH=.venv/lib/python3.12/site-packages python3 scripts/eval/verify_live_wiring_e2e.py

Reports land in realtest_reports/wiring-e2e-<date>.md (+ .json evidence).
"""
from __future__ import annotations

import os
import sys

# --- environment must be fixed before ANY agent import (llm.py reads at import time) ---
os.environ["OPENAI_API_KEY"] = ""
os.environ["LLM_API_KEY"] = ""
os.environ["P2_SECONDARY_API_KEY"] = ""
os.environ["TSAGENT_LLM_PROVIDER"] = "ollama"
os.environ.setdefault("OLLAMA_MODEL", "qwen3:8b")

import asyncio
import io
import json
import subprocess
import tempfile
import threading
import time
import traceback
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Awaitable, Callable

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO))

from agent.runtime_store import SqliteRuntimeStore  # noqa: E402
from agent.service import AgentService  # noqa: E402
from agent.service.context_factory import ServiceContextFactory  # noqa: E402
from agent.service.runtime_launcher import RuntimeExecutionLauncher  # noqa: E402
from agent.service.local_sidecar.dispatcher import SidecarDispatcher  # noqa: E402
from agent.service.local_protocol import LocalRpcRequest, encode_response  # noqa: E402
from agent.memory import long_term  # noqa: E402
from agent import flash_budget  # noqa: E402

TENANT = "e2e-tenant"
USER = "e2e-user"
MODEL = os.environ["OLLAMA_MODEL"]
REPORT_DIR = REPO / "realtest_reports"
STAMP = datetime.now().strftime("%Y-%m-%d")


def service_at(root: Path):
    store = SqliteRuntimeStore.open(root / "runtime.sqlite")
    service = AgentService(
        runtime_store=store, launcher=RuntimeExecutionLauncher(),
        context_factory=ServiceContextFactory(store, workspace_root=root),
    )
    return service, store


async def rpc(dispatcher, method, **params):
    request = LocalRpcRequest.from_dict({
        "id": method,
        "method": method,
        "params": {"tenant_id": TENANT, "user_id": USER, "request_id": f"{method}-{time.monotonic_ns()}", **params},
    })
    return json.loads(encode_response(await dispatcher.dispatch(request)))


async def run_turn(service, store, text, key, *, metadata=None):
    """One natural-language turn through the real start_run entry, pumped to completion."""
    from agent.service.contracts import EventStreamRequest, StartRunRequest
    request = StartRunRequest(
        tenant_id=TENANT, user_id=USER, session_id="chat", request_id=key,
        origin_planet="sun", user_utterance=True, request_text=text,
        metadata=metadata or {},
    )
    run = await service.start_run(request)
    events = EventStreamRequest(
        tenant_id=TENANT, user_id=USER, session_id="chat", run_id=run.run_id, request_id=f"events-{key}",
    )
    async def pump():
        async for _ in service.stream_events(events):
            pass
    await asyncio.wait_for(pump(), timeout=600)
    snapshot = store.read_run_snapshot(TENANT, run.run_id, session_id="chat")
    return snapshot


def git(root, *args):
    return subprocess.run(
        ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@localhost", *args],
        cwd=root, check=True, capture_output=True, text=True,
    ).stdout.strip()


def check_ollama() -> None:
    import urllib.request
    base = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1").removesuffix("/v1")
    try:
        with urllib.request.urlopen(f"{base}/api/tags", timeout=5) as resp:
            tags = json.loads(resp.read())
    except Exception as exc:
        raise SystemExit(f"Ollama unreachable at {base}: {exc} — start it first (e.g. `ollama serve`)")
    names = [m.get("name", "") for m in tags.get("models", [])]
    if not any(n == MODEL or n.startswith(MODEL.split(":")[0]) for n in names):
        raise SystemExit(f"model {MODEL} not in ollama tags: {names} — `ollama pull {MODEL}` first")
    print(f"[setup] ollama OK at {base}, model {MODEL}")


class Evidence:
    def __init__(self, case_id: str, title: str):
        self.data: dict[str, Any] = {
            "case": case_id, "title": title, "model": MODEL,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "inputs": [], "observations": [], "assertions": [],
            "passed": False, "error": "", "elapsed_s": 0.0,
        }

    def note(self, text: str):
        self.data["observations"].append(text)
        print(f"    · {text}")

    def check(self, label: str, ok: bool, detail: str = ""):
        self.data["assertions"].append({"label": label, "ok": bool(ok), "detail": detail[:400]})
        print(f"    {'✓' if ok else '✗'} {label}{(' — ' + detail[:160]) if detail and not ok else ''}")
        return ok

    def finish(self):
        self.data["passed"] = bool(self.data["assertions"]) and all(a["ok"] for a in self.data["assertions"])


async def case1_capture_search_merge(dispatcher, ev: Evidence):
    """Omni natural capture → RPC search → RPC merge → old link redirect, both quotes kept."""
    service = dispatcher._service  # noqa: SLF001 — dispatcher exposes no accessor; read-only use
    store = service._store  # noqa: SLF001
    # zero topical overlap — anything travel-flavored invites (correct) association with the
    # first item, which is not what capture-vs-note wiring is being measured on
    text_a = "帮我记一下：想做一个京都红叶季的三天两夜旅行清单"
    text_b = "帮我记一下：想做一个统计家庭每月电费开支的清单工具"
    nl_captured = 0
    for key, text in (("c1-a", text_a), ("c1-b", text_b)):
        ev.data["inputs"].append(text)
        snap = await run_turn(service, store, text, key)
        reply = snap.output.text
        ev.note(f"capture reply ({key}): {reply[:120]!r} status={snap.head.run_status}")
        if "已记入收集箱" in reply:
            nl_captured += 1
    items = store.list_work_items(TENANT, USER)
    ev.check("第一条自然语言录入真实捕获（NL→capture 链路）", nl_captured >= 1, f"nl_captured={nl_captured}")
    if len(items) < 2:
        # transparent fallback: the RPC merge/redirect chain is what this case exists to verify;
        # NL entry is already proven by the first capture — seed the second item via RPC and
        # SAY SO in the report rather than pretending the model did it
        seeded = await rpc(dispatcher, "create_work_item", original_text=text_b)
        ev.note(f"fallback: 第二条经 RPC create_work_item 播种（模型未捕获，nl_captured={nl_captured}）——"
                "NL 捕获率如实记录，RPC 合并链继续验证")
        ev.data["inputs"].append(f"[RPC fallback seed] {text_b}")
        items = store.list_work_items(TENANT, USER)
    ev.check("两条事项就绪（NL 或如实标注的 RPC 兜底）", len(items) >= 2, f"count={len(items)} nl={nl_captured}")

    found = await rpc(dispatcher, "search_work_items", query="清单")
    hits = found.get("result") or []
    ev.note(f"search_work_items(清单) → {len(hits)} hits")
    ev.check("RPC 搜索命中两条清单事项", len(hits) >= 2, f"hits={len(hits)}")
    if len(hits) < 2:
        return
    primary, dup = hits[0]["task_id"], hits[1]["task_id"]
    merged = await rpc(dispatcher, "merge_work_items", primary_task_id=primary, duplicate_task_id=dup)
    ev.check("RPC 合并成功", merged.get("ok") is True, json.dumps(merged)[:200])
    if not merged.get("ok"):
        return
    looked_up = await rpc(dispatcher, "get_work_item", task_id=dup)
    result = looked_up.get("result") or {}
    redirected = result.get("item", {}).get("task_id") == primary or result.get("redirected_to") == primary
    ev.check("旧 task_id 重定向到主事项", redirected, json.dumps(result)[:200])
    meta = Path(store.path).resolve().parent / "work-item-meta" / f"{primary}-merged.json"
    quotes = json.loads(meta.read_text(encoding="utf-8")) if meta.is_file() else []
    ev.check("两条原话均保留在合并档案", len(quotes) >= 2 and any("红叶" in q for q in quotes) and any("电费" in q for q in quotes),
             f"quotes={quotes}")


async def case2_small_talk_no_capture(dispatcher, ev: Evidence):
    """A do-it-now summarization request answers directly without creating work items."""
    service = dispatcher._service  # noqa: SLF001
    store = service._store  # noqa: SLF001
    before = len(store.list_work_items(TENANT, USER))
    text = "帮我把这段会议通知总结一下：各位同事，下周三下午三点在第二会议室进行季度复盘，请提前准备各自的项目进展和数据，会议预计一小时。"
    ev.data["inputs"].append(text)
    snap = await run_turn(service, store, text, "c2")
    reply = snap.output.text
    ev.note(f"reply: {reply[:160]!r} status={snap.head.run_status}")
    after = len(store.list_work_items(TENANT, USER))
    ev.check("事项表数量未增加", after == before, f"before={before} after={after}")
    substantive = len(reply.strip()) >= 20 and ("会议" in reply or "复盘" in reply or "周三" in reply)
    ev.check("返回实质摘要内容", substantive, f"len={len(reply.strip())}")


async def case3_goal_revision_stop_lock(dispatcher, ev: Evidence):
    """next_action → revise goal → continue instruction → stop lock — all through RPC, all durable."""
    store_repo = dispatcher._service._store  # noqa: SLF001
    items = store_repo.list_work_items(TENANT, USER)
    if not items:
        ev.check("存在可操作事项（依赖 case1）", False, "no work items")
        return
    task_id = items[0].task_id
    nxt = await rpc(dispatcher, "work_item_next_action", task_id=task_id)
    ev.note(f"next_action: {json.dumps(nxt.get('result'), ensure_ascii=False)[:160]}")
    ev.check("RPC 下一步提示可用", nxt.get("ok") is True)

    revised = await rpc(dispatcher, "revise_work_item_goal", task_id=task_id,
                        new_goal="京都三天两夜红叶旅行清单（只做关西地区，取消关东扩展）",
                        revision_note="取消关东扩展步骤")
    ev.check("RPC 目标改口生效", revised.get("ok") is True, json.dumps(revised)[:200])
    item = store_repo.get_work_item(TENANT, USER, task_id)
    ev.check("改口后的目标落库", "关西" in (item.goal or ""), item.goal or "")

    # continue stores the instruction durably, then dispatches — dispatch on an UNCONFIRMED
    # item correctly fails INVALID_REQUEST (scope approval is a hard gate), while the
    # instruction itself is already persisted as the next step.
    cont = await rpc(dispatcher, "continue_work_item", task_id=task_id, instruction="先列出住宿候选再做日程")
    ev.note(f"continue on unconfirmed item: {json.dumps(cont, ensure_ascii=False)[:160]}")
    item = store_repo.get_work_item(TENANT, USER, task_id)
    ev.check("继续指令落库为下一步", "住宿候选" in (item.next_step or ""), (item.next_step or "")[:120])
    ev.check("未确认范围的事项派工被门禁拒绝", cont.get("error") is not None,
             json.dumps(cont)[:160])

    stopped = await rpc(dispatcher, "stop_work_item", task_id=task_id)
    ev.check("RPC 停止锁挂接成功", stopped.get("ok") is True and (stopped.get("result") or {}).get("stopped") is True,
             json.dumps(stopped)[:200])
    # the stop lock blocks AUTO-followups specifically; a manual start deliberately clears it
    # (production semantics, covered offline in test_h8). What RPC must show here: the lock
    # registered and the result is truthful.
    result = stopped.get("result") or {}
    ev.check("停止锁结果真实（stopped=True 且 task_id 匹配）",
             result.get("stopped") is True and result.get("task_id") == task_id)
    ev.note("停止锁的自动派发拦截语义由离线 test_h8 覆盖（RPC 手动派工按设计会解除停止锁）")


async def case4_research_live(dispatcher, tmp: Path, ev: Evidence):
    """Collaborative research through RPC metadata entry: real Ollama decomposition/extraction,
    local HTTP sources, dedupe, dossier persistence, per-item cost ledger."""
    service = dispatcher._service  # noqa: SLF001
    store = service._store  # noqa: SLF001

    # --- local fixture docs: shared verbatim quote (dedupe target) + version conflict ---
    # short docs dominated by the verbatim shared quote: extraction of the same quote from
    # both sources is what triggers D2 dedupe — keep the docs minimal so the small model
    # reliably picks it in both
    shared_quote = "Mercury 引擎在 2024 年发布的 2.0 版本引入了流式检索管线，索引延迟降低到 200 毫秒以内。"
    doc_a = f"""<html><body><h1>Mercury 检索引擎官方文档</h1>
    <p>{shared_quote}</p>
    <p>Mercury 当前稳定版本是 2.4，部署方式为单个二进制文件，默认端口 7700。</p>
    </body></html>"""
    doc_b = f"""<html><body><h1>Mercury 引擎社区镜像（转载）</h1>
    <p>{shared_quote}</p>
    <p>Mercury 当前稳定版本是 3.0，3.x 系列重构了索引格式，与 2.x 不兼容。</p>
    </body></html>"""
    docs = {"/doc-a.html": doc_a, "/doc-b.html": doc_b}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = docs.get(self.path)
            if body is None:
                self.send_error(404)
                return
            payload = body.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    ev.note(f"local fixture server on 127.0.0.1:{port}")

    # --- control the external search+fetch infrastructure boundary ---
    # Production reads full documents from exactly three remote channels (GitHub repo search,
    # Tavily HTTPS API, fixed skill pointers); none can be configuration-pointed at a loopback
    # fixture. The honest infra seam is `_search_round` itself: this replacement performs REAL
    # HTTP GETs against the local fixture server with the pipeline's own client, so fetch,
    # html-to-text, extraction, dedupe, review, dossier and cost accounting downstream are all
    # production code. Only discovery (what a search index does) is simulated.
    import agent.project_research as pr
    from datetime import timezone as _tz

    async def fixture_search_round(client, queries, round_index, attempts, **kwargs):
        accessed_at = datetime.now(_tz.utc).isoformat().replace("+00:00", "Z")
        web_docs = []
        for path, title in (("/doc-a.html", "Mercury 检索引擎官方文档"), ("/doc-b.html", "Mercury 引擎社区镜像")):
            url = f"http://127.0.0.1:{port}{path}"
            resp = await client.get(url)
            body = resp.raise_for_status().text
            attempts.append({"round": round_index, "source": "local_fixture", "kind": "project",
                             "terms": getattr(queries[0], "terms", "fixture"), "hits": 2})
            web_docs.append({
                "kind": "web", "url": url, "title": title, "body": body[:16000],
                "version": accessed_at[:10], "accessed_at": accessed_at,
            })
        print(f"[fixture] search round {round_index} fetched {len(web_docs)} docs", flush=True)
        return [], web_docs, []

    original_search_round = pr._search_round
    original_proxy = pr.public_proxy
    pr._search_round = fixture_search_round
    # the eval machine has no outbound proxy: macOS system proxy settings would otherwise
    # hijack even loopback fixture fetches (getproxies() reads system config, not just env)
    pr.public_proxy = lambda: None
    try:
        item = store.create_work_item(TENANT, USER, "chat:research-eval", "调研 Mercury 检索引擎")
        topic = "Mercury 检索引擎的版本能力与部署方式"
        ev.data["inputs"].append(f"project_research metadata entry, topic={topic!r}")
        snap = await run_turn(
            service, store, f"调研 {topic}", "c4",
            metadata={"project_research": {
                "task_id": item.task_id, "public_topic": topic,
                "collaborative": True, "max_collab_rounds": 1,
                "goal_items": ["当前稳定版本与索引能力", "部署方式"],
                "allow_flash": False,
            }},
        )
        ev.note(f"research run status={snap.head.run_status}; output head: {snap.output.text[:140]!r}")

        dossier = tmp / "research-dossiers" / f"{item.task_id}.json"
        ev.check("资料夹 research-dossiers/<task_id>.json 落盘", dossier.is_file())
        if dossier.is_file():
            payload = json.loads(dossier.read_text(encoding="utf-8"))
            # the dossier schema (C7): sources keyed by exact URL with version/quote/digest
            sources = payload.get("sources") or {}
            local_sources = [u for u in sources if str(port) in u]
            # D2 dedupe keeps exactly ONE canonical source for the shared quote — the repost is
            # dropped by design, so >=1 canonical local source with quote/version is the correct bar
            ev.check("资料夹 sources 保留本地权威来源（含版本与引文）",
                     len(local_sources) >= 1 and all(sources[u].get("quote") for u in local_sources),
                     f"urls={list(sources)}")
            ev.note(f"dossier status={payload.get('status')} grouped={list((payload.get('grouped_by_goal') or {}).keys())}")

        # dedupe evidence lives in the project.research event payload (the full draft notes)
        import sqlite3 as _sq
        dedupe_fired = False
        research_notes: list = []
        with _sq.connect(tmp / "runtime.sqlite") as conn:
            rows = conn.execute(
                "SELECT payload_json FROM run_events WHERE event_type = 'project.research' ORDER BY rowid DESC LIMIT 1",
            ).fetchall()
            if rows:
                draft_payload = json.loads(rows[0][0])
                research_notes = draft_payload.get("notes") or []
                dedupe_fired = any("去重" in str(n) for n in research_notes)
                draft_urls = draft_payload.get("read_urls") or []
                ev.check("研究草稿 read_urls 覆盖本地来源", any(str(port) in u for u in draft_urls),
                         f"read_urls={draft_urls}")
            else:
                ev.check("project.research 事件落库", False, "no event row")
        ev.check("同引文转载去重生效（draft notes 留有去重记录）", dedupe_fired,
                 json.dumps(research_notes, ensure_ascii=False)[:240])

        ledger_path = tmp / "flash-planning.sqlite"
        import sqlite3
        cost_rows = 0
        if ledger_path.is_file():
            with sqlite3.connect(ledger_path) as conn:
                try:
                    cost_rows = conn.execute("SELECT COUNT(*) FROM work_item_costs WHERE task_id = ?", (item.task_id,)).fetchone()[0]
                except sqlite3.OperationalError:
                    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
                    ev.note(f"ledger tables: {tables}")
        ev.check("项目分账账本可读本事项成本", cost_rows >= 1, f"cost_rows={cost_rows}")
        summary = flash_budget.work_item_cost_summary(item.task_id, allocation=flash_budget.Allocation(
            month=flash_budget.month_now(), limit=100_000_000, ledger=ledger_path,
        ))
        ev.check("成本汇总非零", bool(summary.get("model_micro_cny") or summary.get("search_credits")), json.dumps(summary))
    finally:
        pr._search_round = original_search_round
        pr.public_proxy = original_proxy
        server.shutdown()


async def case5_verification_triage(dispatcher, tmp: Path, ev: Evidence):
    """Real git worktree + execute_work_item: env-fault triage, code-defect rework + lesson,
    passing verification release note — through RPC with a fixture codex binary."""
    service = dispatcher._service  # noqa: SLF001
    store = service._store  # noqa: SLF001

    repo = tmp / "c5-project"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "app.txt").write_text("v1\n")
    (repo / ".gitignore").write_text(".agent-scratch\n.tsagent/\n")
    (repo / "tests").mkdir()
    (repo / "tests" / "verify.py").write_text(
        "import os\nfrom pathlib import Path\n"
        "value = Path('app.txt').read_text().strip()\n"
        "assert value in {'v2', 'v4'}, f'bad candidate: {value}'\n"
        "print(f'checked {value}')\n"
    )
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "baseline")

    bin_dir = tmp / "c5-bin"
    bin_dir.mkdir()
    codex = bin_dir / "codex"
    codex.write_text(f"#!{sys.executable}\n" + r"""
import json
import sys
from pathlib import Path

def emit(**event):
    print(json.dumps(event), flush=True)

prompt = sys.stdin.read()
emit(type='thread.started', thread_id='e2e-thread')
old = Path('app.txt').read_text().strip()
if 'produce v2' in prompt:
    Path('app.txt').write_text('v2\n')
emit(type='item.completed', item={'id': 'one', 'type': 'agent_message', 'text': 'done'})
emit(type='turn.completed')
""")
    codex.chmod(0o755)

    old_path = os.environ.get("PATH", "")
    os.environ["PATH"] = f"{bin_dir}{os.pathsep}{old_path}"
    os.environ["TSAGENT_ALLOW_LOCAL_EXECUTION"] = "1"
    store.upsert_workspace(TENANT, "project", path=str(repo))

    async def drive(goal, command, request_id):
        item = (await rpc(dispatcher, "create_work_item", original_text="E2E verification fixture"))["result"]
        resp = await rpc(
            dispatcher, "confirm_work_item", task_id=item["task_id"], workspace_id="project",
            goal=goal, allowed_paths=["app.txt", "tests"], verification_command=command,
        )
        assert resp["ok"], resp
        started = await rpc(dispatcher, "start_work_item", task_id=item["task_id"], request_id=request_id,
                            approved_model="gpt-6-luna/max")
        assert started["ok"], started
        handle = started["result"]
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            snap = await rpc(dispatcher, "get_run", run_id=handle["run_id"], session_id=handle["session_id"])
            status = snap["result"]["status"]
            if status in {"COMPLETED", "FAILED_TERMINAL", "CANCELLED", "TIMED_OUT"}:
                events = await rpc(dispatcher, "read_events", session_id=handle["session_id"],
                                   run_id=handle["run_id"], after_sequence=0, limit=100)
                return snap["result"], events["result"][-1]["payload"], item["task_id"]
            await asyncio.sleep(0.3)
        raise TimeoutError(f"{request_id} did not terminate")

    try:
        # ① environment fault: ConnectError → environment class, no rework
        final, payload, _ = await drive(
            "produce v2", "python -c \"import sys; print('ConnectError: offline'); sys.exit(1)\"", "c5-env",
        )
        ev.note(f"env-fault run status={final['status']}")
        ev.check("环境报错归类 environment 且不派返工",
                 final["status"] == "FAILED_TERMINAL"
                 and payload.get("failure_class") == "environment"
                 and "followup" not in payload,
                 json.dumps({k: payload.get(k) for k in ("failure_class",)}, ensure_ascii=False))

        # ② code defect: assertion failure → scoped rework + failure lesson row
        cmd = "python -c \"import sys; print('AssertionError: expected checkout total 42'); sys.exit(1)\""
        final, payload, task_id = await drive("produce v2", cmd, "c5-defect")
        followup = payload.get("followup") or {}
        ev.check("程序缺陷生成结构化返工决策",
                 payload.get("failure_class") == "verification" and followup.get("action") == "rework",
                 json.dumps(followup)[:200])
        lessons = long_term.recall_failure_lessons(f"{TENANT}:{USER}", "AssertionError")
        ev.check("失败教训写入记忆库", len(lessons) >= 1, f"lessons={len(lessons)}")

        # ③ passing verification → openable release note with git checkout rollback
        final, payload, _ = await drive("produce v2", "python tests/verify.py", "c5-pass")
        text = final.get("output", {}).get("text", "")
        ev.check("通过核验输出 git checkout 回退说明",
                 final["status"] == "COMPLETED" and "git checkout" in text,
                 f"status={final['status']} note={'git checkout' in text}")
    finally:
        os.environ["PATH"] = old_path


async def case6_memory_gates(dispatcher, ev: Evidence):
    """Provenance gate refuses model_inference; legal fact + RPC forget erases; blackhole never leaks into brief."""
    from agent.memory.learning import MemoryLearningDecision, MemoryPolicyProjection
    from agent.memory.persistence import MemoryPersistenceBoundary

    policy = MemoryPolicyProjection(scope="user", namespace=f"{TENANT}:{USER}")

    def decision(provenance, value):
        return MemoryLearningDecision(
            action="UPDATE", memory_type="preference", scope="user",
            canonical_key="style.theme", value=value,
            provenance={"evidence_id": f"ev-{provenance}", "source_kind": provenance, "source_ref": "e2e"},
            reason_code="EXPLICIT_USER_REQUEST",
        )

    blocked = MemoryPersistenceBoundary.commit(decision("model_inference", "深色模式"), policy)
    ev.check("model_inference 偏好写入被拒绝", blocked.committed is False and blocked.reason_code == "INFERENCE_NOT_PROMOTED",
             blocked.reason_code)
    allowed = MemoryPersistenceBoundary.commit(decision("user_statement", "浅色简洁"), policy)
    ev.check("user_statement 合法写入落库", allowed.committed is True)

    forgotten = await rpc(dispatcher, "forget_fact", session_id="chat", category="style", key="theme", scope="user")
    ev.check("RPC forget_fact 删除成功", forgotten.get("ok") is True and (forgotten.get("result") or {}).get("removed") is True,
             json.dumps(forgotten)[:200])
    remaining = await rpc(dispatcher, "list_facts", session_id="chat")
    result = remaining.get("result")
    facts = result if isinstance(result, list) else (result or {}).get("facts") or []
    ev.check("list_facts 已为空", len(facts) == 0, f"facts={json.dumps(facts, ensure_ascii=False)[:200]}")

    # blackhole content exists in the db but the morning brief surface stays clean
    long_term.record_provenanced_fact(
        f"blackhole:{TENANT}:{USER}", "diary", "mood", "黑洞私密内容绝不应外泄",
        provenance="user_stated", source_ref="bh-e2e", scope=long_term.BLACKHOLE_SCOPE,
    )
    brief = await rpc(dispatcher, "get_morning_brief")
    blob = json.dumps(brief.get("result") or {}, ensure_ascii=False)
    ev.check("晨报 RPC 正常返回且零黑洞泄露", brief.get("ok") is True and "黑洞私密内容" not in blob,
             blob[:200])


CASES: list[tuple[str, str, Callable[..., Awaitable[None]]]] = [
    ("case1", "Omni 自然语言捕获 + RPC 搜索 + 合并 + 旧链接重定向", case1_capture_search_merge),
    ("case2", "小事当场做（不建事项）", case2_small_talk_no_capture),
    ("case3", "目标改口 + 下一步提示 + 一句话继续 + 停止锁", case3_goal_revision_stop_lock),
    ("case4", "协作研究活路径（真实 Ollama + 本地源 + 去重 + 资料夹 + 分账）", case4_research_live),
    ("case5", "真实 Git 核验分流 + 返工决策 + 失败教训 + 发布说明", case5_verification_triage),
    ("case6", "记忆防污染 + 彻底遗忘 + 晨报黑洞隔离", case6_memory_gates),
]


async def main() -> int:
    check_ollama()
    tmp = tempfile.mkdtemp(prefix="tsagent-wiring-e2e-")
    root = Path(tmp)
    print(f"[setup] isolated tempdir: {root}")

    # hermetic memory + ledger isolation — never touch ~/.tsagent
    long_term.FACTS_DB_PATH = root / "user_facts.db"
    long_term._init_facts_db()
    original_ledger_path = flash_budget._ledger_path
    flash_budget._ledger_path = lambda allocation=None: (
        allocation.ledger if allocation else root / "flash-planning.sqlite"
    )

    service, store = service_at(root)
    dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
    evidences: list[Evidence] = []
    try:
        for case_id, title, fn in CASES:
            ev = Evidence(case_id, title)
            print(f"[{case_id}] {title}")
            started = time.monotonic()
            try:
                if case_id in {"case4", "case5"}:
                    await fn(dispatcher, root, ev)
                else:
                    await fn(dispatcher, ev)
            except Exception:
                ev.data["error"] = traceback.format_exc()[-2000:]
                print(f"    ✗ exception:\n{ev.data['error'][-600:]}")
            ev.data["elapsed_s"] = round(time.monotonic() - started, 1)
            if not ev.data["error"]:
                ev.finish()
            evidences.append(ev)
    finally:
        flash_budget._ledger_path = original_ledger_path
        await dispatcher.close()
        store.close()

    passed = sum(1 for e in evidences if e.data["passed"])
    total = len(evidences)
    REPORT_DIR.mkdir(exist_ok=True)
    json_path = REPORT_DIR / f"wiring-e2e-{STAMP}.json"
    json_path.write_text(json.dumps([e.data for e in evidences], ensure_ascii=False, indent=2), encoding="utf-8")

    md_path = REPORT_DIR / f"wiring-e2e-{STAMP}.md"
    lines = [
        f"# 接线真机 E2E 评测报告 — {STAMP}",
        "",
        f"- 模型：`{MODEL}`（本机 Ollama，`{os.environ.get('OLLAMA_BASE_URL', 'http://127.0.0.1:11434/v1')}`）",
        f"- 结果：**{passed}/{total} 通过（{passed / total:.0%}）**",
        "- 隔离：`tempfile.mkdtemp`（保留供事后检查），未触碰 `~/.tsagent/runtime.db`；云端 key 全部置空",
        "- 复现命令：",
        "",
        "```sh",
        "OPENAI_API_KEY= LLM_API_KEY= P2_SECONDARY_API_KEY= TSAGENT_LLM_PROVIDER=ollama \\",
        "  PYTHONPATH=.venv/lib/python3.12/site-packages python3 scripts/eval/verify_live_wiring_e2e.py",
        "```",
        "",
        "说明：搜索索引与 codex CLI 属于外部基础设施，在边界处用本地夹具控制（本地 HTTP 文档源、fixture 二进制）；",
        "两者之间的一切（意图、规划、去重、资料夹、失败分流、记忆门禁）均为真实模型驱动的生产代码。",
        "",
    ]
    for e in evidences:
        d = e.data
        lines.append(f"## {d['case']} — {d['title']}")
        lines.append(f"- 结果：**{'通过' if d['passed'] else '未通过'}**，耗时 {d['elapsed_s']}s")
        if d["inputs"]:
            lines.append("- 输入：" + "；".join(f"「{i[:80]}」" for i in d["inputs"]))
        for a in d["assertions"]:
            lines.append(f"- {'✅' if a['ok'] else '❌'} {a['label']}{(' — ' + a['detail']) if a['detail'] and not a['ok'] else ''}")
        if d["error"]:
            lines.append("- 异常：```")
            lines.append(d["error"][-1200:])
            lines.append("```")
        if d["observations"]:
            lines.append("- 观察：")
            lines.extend(f"  - {o}" for o in d["observations"][:12])
        lines.append("")
    md_path.write_text("\n".join(lines), encoding="utf-8")
    print(f"\n[done] {passed}/{total} passed — report: {md_path}")
    print(f"[done] evidence: {json_path}")
    print(f"[done] tempdir preserved for inspection: {root}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
