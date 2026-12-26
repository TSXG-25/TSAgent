"""Live Omni smoke. Check durable effects across a sidecar restart, not self-reports."""
import asyncio
import json
import os
from pathlib import Path
import tempfile

from scripts import real_eval_mars as harness


async def main():
    if os.environ["TSAGENT_LLM_PROVIDER"] not in {"ollama", "llama_cpp"}:
        raise ValueError("Run this check with a local model")
    harness.EVAL_ROOT = Path(tempfile.mkdtemp(prefix="aelia-omni-"))
    db = harness.EVAL_ROOT / "eval.db"
    print(db)
    identity = dict(tenant_id="demo", user_id="tester", request_id="lookup")
    idea = "以后想做个旅行相册"
    other = ["下次研究咖啡烘焙", "整理露营清单"]
    results = {}

    async def turn(key, text):
        scope = dict(identity, session_id=key, request_id=key)
        await side.call("create_session", dict(scope, planet="sun"))
        handle = await side.call("start_run", dict(scope, origin_planet="sun", user_utterance=True, request_text=text))
        run = await harness.wait_terminal(side, scope, handle["run_id"])
        answer = (run["output"] or {}).get("text", "")
        print(json.dumps(dict(case=key, request=text, status=run["status"], answer=answer), ensure_ascii=False))
        return answer if run["status"] == "COMPLETED" else ""

    side = await harness.Sidecar.spawn(db)
    try:
        captured = await turn("idea", idea)
        for i, text in enumerate(other):
            await side.call("create_work_item", dict(identity, request_id=f"note-{i}", original_text=text))
    finally:
        await side.shutdown()

    side = await harness.Sidecar.spawn(db)
    try:
        items = await side.call("list_work_items", identity)
        by_text = {row["original_text"]: row for row in items}
        results["A1"] = (bool(captured) and len(items) == 3 and idea in by_text
                         and not any(row["scope_requested"] for row in items))
        selected = by_text[other[0]]["task_id"]
        await side.call("request_work_item_scope", dict(identity, task_id=selected, request_id="begin"))
        before = await side.call("list_work_items", identity)
        results["A2"] = (len(before) == 3 and [row["task_id"] for row in before if row["scope_requested"]] == [selected])
        summary = await turn("summary", "用一句话概括通知：点击按钮即可查看松鼠会议安排。会议从周二改到周四，地点改在西楼609室。")
        results["A4"] = ("周四" in summary and "609" in summary and len(summary) <= 90
                         and before == await side.call("list_work_items", identity))
        for row in before:
            detail = await side.call("get_work_item", dict(identity, task_id=row["task_id"]))
            if detail["runs"] or detail["plan_run_id"]:
                results["A2"] = False
    finally:
        await side.shutdown()
    print(json.dumps(results), sum(results.values()), "/", len(results))
    if not all(results.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
