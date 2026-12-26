"""Capture raw Omni responses in one conversation for human fidelity review."""
import asyncio
import json
import os
from pathlib import Path
import tempfile
import time

from agent import local_qwen
from scripts import real_eval_mars as harness


SAMPLES = (
    "帮我把这段会议通知总结一下：各位同事，下周三下午三点在第二会议室进行季度复盘，请提前准备各自的项目进展和数据，会议预计一小时。",
    "用一句话概括通知：点击按钮即可查看松鼠会议安排。会议从周二改到周四，地点改在西楼609室。",
    "把这句改得稍微正式些，只给改写稿：明早先别发货，等我消息。",
    "提取两条要点：\n美术组已交初稿，配色还没定。\n\n测试组预计下周给反馈，正式上线时间待定。",
    "把下面文字改成简短群通知：周五晚读书会照常。主持人待定，地点另行通知。",
    "从值班记录中只摘出已完成的事项：\n上午：小林清点了 12 台设备。另有两台可能需要维修。\n下午：备份已结束，恢复演练还没开始。",
)


async def main():
    if os.environ["TSAGENT_LLM_PROVIDER"] != "llama_cpp":
        raise ValueError("Use the local llama.cpp endpoint")
    harness.EVAL_ROOT = Path(tempfile.mkdtemp(prefix="aelia-fidelity-"))
    side = await harness.Sidecar.spawn(harness.EVAL_ROOT / "eval.db")
    scope = dict(tenant_id="demo", user_id="tester", session_id="fidelity")
    try:
        await side.call("create_session", dict(scope, request_id="session", planet="sun"))
        for i, text in enumerate(SAMPLES, 1):
            req = dict(scope, request_id=f"case-{i}")
            start = time.monotonic()
            handle = await side.call("start_run", dict(req, origin_planet="sun", user_utterance=True, request_text=text))
            run = await harness.wait_terminal(side, req, handle["run_id"])
            print(json.dumps(dict(case=i, model=local_qwen.MODEL, input=text, status=run["status"],
                                  output=(run["output"] or {}).get("text", ""),
                                  seconds=round(time.monotonic()-start, 2)), ensure_ascii=False), flush=True)
    finally:
        await side.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
