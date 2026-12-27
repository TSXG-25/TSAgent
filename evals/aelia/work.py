"""Live, local-only Chat + Work smoke in an isolated sidecar. Stops before paid dispatch."""
import asyncio
import json
import os
from pathlib import Path
import tempfile

from scripts import real_eval_mars as harness


async def main() -> None:
    if os.environ["TSAGENT_LLM_PROVIDER"] not in {"llama_cpp", "ollama"}:
        raise ValueError("Use a local provider")
    harness.EVAL_ROOT = Path(tempfile.mkdtemp(prefix="aelia-work-"))
    print(harness.EVAL_ROOT)
    project = harness.EVAL_ROOT / "project"
    project.mkdir()
    side = await harness.Sidecar.spawn(harness.EVAL_ROOT / "eval.db")
    identity = dict(tenant_id="workdemo", user_id="tester", request_id="lookup")
    chat = dict(identity, session_id="light", request_id="chat")
    checks = {}
    try:
        await side.call("create_session", dict(chat, planet="sun"))
        question = "请把这段话压缩成一句通知，保留时间和地点。读书交流会由周一改到周五，地点在东楼306室。"

        async def say(scope, prompt):
            run = await side.call("start_run", dict(scope, origin_planet="sun", metadata={"chat_only": True},
                                                     user_utterance=True, request_text=prompt))
            final = await harness.wait_terminal(side, scope, run["run_id"])
            answer = (final["output"] or {}).get("text", "")
            print(prompt, final["status"], answer, final.get("failure"))
            return run["run_id"], answer if final["status"] == "COMPLETED" else ""

        _, text = await say(chat, question)
        checks["Chat"] = "周五" in text and "306" in text and not await side.call("list_work_items", identity)
        edited_id, changed = await say(dict(chat, request_id="change"), "现在地点改为南楼915室，请更新通知。")
        fork = dict(identity, session_id="branch", request_id="retry")
        await side.call("create_session", dict(fork, planet="sun", fork_before_run_id=edited_id))
        _, answer = await say(fork, "刚才通知里的读书交流会在哪里举行？只说楼名和房间号。")
        checks["Chat edit"] = "915" in changed and "东楼" in answer and "306" in answer and "915" not in answer
        await side.call("upsert_workspace", dict(chat, workspace_id="project", path=str(project)))
        prompt = "在空的 Git 项目里用 Python 写一个摄氏温度转华氏温度的命令行工具，加离线单元测试覆盖冰点和沸点。只用标准库。"
        item = await side.call("create_work_item", dict(identity, request_id="idea", original_text=prompt,
                                                       workspace_id="project", initialize_git=True))
        spec = dict(task_id=item["task_id"], research=False, skills=False, examples=False)
        work = dict(identity, session_id=item["session_id"], request_id="plan")
        handle = await side.call("start_run", dict(work, origin_planet="sun", metadata={"project_plan": spec},
                                                  user_utterance=True, request_text=prompt))
        run = await harness.wait_terminal(side, work, handle["run_id"])
        result = await side.call("get_work_item", dict(identity, task_id=item["task_id"]))
        print(run["status"], run.get("failure"), json.dumps(result, ensure_ascii=False))
        checks["Work"] = bool(result["plan_status"] == "COMPLETED" and result["plan_prompt"] == prompt
                              and result["plan_paths"] and result["plan_command"] and "温度" in result["plan_text"]
                              and item["baseline_commit"] and not result["runs"] and not item["verification_command"])
        if checks["Work"]:
            await side.call("confirm_work_item", dict(identity, task_id=item["task_id"], plan_run_id=handle["run_id"],
                            workspace_id="project", goal=result["plan_text"], allowed_paths=result["plan_paths"],
                            verification_command=result["plan_command"]))
    finally:
        await side.shutdown()
    print(checks, sum(checks.values()), "/", len(checks))
    if not all(checks.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
