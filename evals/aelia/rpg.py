"""Run live public RPG research, checkpoint replay and planning with Mini Qwen.

python -m evals.aelia.rpg --output /tmp/rpg
Requires the loopback SSH tunnel on port 18084. All task state is temporary.
"""
import argparse
import asyncio
from contextlib import closing
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from agent import local_qwen, project_planning, project_research
from agent.memory import long_term
from agent.runtime_store import SqliteRuntimeStore
from agent.skills import load_project_skills
from agent.work_item_chat import WorkItemChat


IDEA = "游戏测试"
TOPIC = "开发一款带独立世界观、经济系统、NPC 行为、战斗和存档的开放式 RPG，技术栈与平台由你自主决定"
GOALS = ("独立世界观", "经济系统", "NPC 行为", "战斗", "存档")


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


async def evaluate(store, output):
    item = store.create_work_item("eval", "u", "capture", IDEA)
    ctx = SimpleNamespace(session_id="omni", cancellation_view=None)
    checkpoint = Path(store.path).parent / "research-checkpoints" / f"{item.task_id}.json"
    phase = "research"
    calls = []
    record = local_qwen.record_response

    def capture(result, stage, limit, started):
        choice = result["choices"][0]
        calls.append(dict(phase=phase, stage=stage, model=result["model"], usage=result.get("usage"),
                          finish_reason=choice["finish_reason"], output=choice["message"]["content"]))
        save(output / "responses.json", calls)
        print(phase, stage, choice["finish_reason"], flush=True)
        return record(result, stage, limit, started)

    async def research(topic):
        store.initialize_run("eval", ctx.session_id, phase, phase)
        chat = WorkItemChat(store, "eval", "u", phase, "公开调研")
        report = await chat.research(ctx, item.task_id, topic, collaborative=True, goal_items=GOALS)
        event = store.latest_work_item_research("eval", item.task_id)
        assert event["run_id"] == phase
        payload = event["payload"]
        for key in ("checkpoint_path", "dossier_path"):
            payload[key] = Path(payload[key]).name
        return report, payload

    with patch.object(local_qwen, "record_response", capture):
        try:
            report, draft = await research(TOPIC)
        finally:
            if checkpoint.is_file():
                saved = json.loads(checkpoint.read_text(encoding="utf-8"))
                save(output / "checkpoint.json", saved)
        (output / "report.md").write_text(report, encoding="utf-8")
        save(output / "draft.json", draft)
        save(output / "dossier.json", project_research.load_research_dossier(Path(store.path).parent / "research-dossiers" / draft["dossier_path"]))
        phase = "replay"
        _, replay = await research(TOPIC + "。")
        replayed = json.loads(checkpoint.read_text(encoding="utf-8"))
        phase = "plan"
        store.initialize_run("eval", ctx.session_id, phase, phase)
        chat = WorkItemChat(store, "eval", "u", phase, "项目规划", plan_request={"task_id": item.task_id})
        with patch.object(project_planning, "design", wraps=project_planning.design) as design:
            plan = await chat.plan(ctx, item.task_id)
            material = design.await_args.args[0]
        (output / "plan.md").write_text(plan, encoding="utf-8")
        save(output / "planning-input.json", {k: v for k, v in material.items() if k not in ("技能", "身份约束")})

    final = store.get_work_item("eval", "u", item.task_id)
    checks = {
        "resume": replay["resumed_from_checkpoint"] and saved["steps"] == replayed["steps"]
                  and not any(c["phase"] == "replay" for c in calls)
                  and list(checkpoint.parent.glob("*.json")) == [checkpoint],
        "comparison": bool(draft["comparisons"]) and 2 <= len(draft["comparison_dimensions"]) <= 5
                      and ("| 项目 | 许可 | " + " | ".join(draft["comparison_dimensions"]) + " |") in report
                      and all(d not in report for d in ("谁派工", "谁验收", "失败后怎么办")),
        "review": bool(draft["accepted_facts"]) and not draft["question_for_user"]
                  and all(f["source_type"] == "documented" for f in draft["accepted_facts"].values())
                  and all(not step["review"]["gaps"] or f"r{index + 1}:research" in saved["steps"]
                          for index in (1, 2) if (step := saved["steps"].get(f"r{index}:review"))),
        "handoff": final.original_text == IDEA and TOPIC in final.goal and TOPIC in material["目标"]
                   and bool(material["已有调研"]["accepted_facts"])
                   and bool(material["已有调研"]["recommendations"])
                   and all(word in plan.split("实施与核验")[-1] for word in ("世界观", "经济", "NPC", "战斗", "存档")),
    }
    summary = dict(source_mode="live", task_id=item.task_id,
                   idea=final.original_text, topic=TOPIC, goal=final.goal, rounds=draft["rounds_completed"],
                   replay_topic=TOPIC + "。", replay_calls=sum(c["phase"] == "replay" for c in calls),
                   checks=checks, manual_review="另核对维度与课题的关联、文档证据措辞及实施方案覆盖度。")
    save(output / "summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False))
    if not all(checks.values()):
        raise SystemExit(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    os.environ.update(TSAGENT_QWEN_HOST="127.0.0.1", TSAGENT_QWEN_PORT="18084",
                      OPENAI_API_KEY="", LLM_API_KEY="", P2_SECONDARY_API_KEY="", TAVILY_API_KEY="")
    load_project_skills()
    with (
        TemporaryDirectory(prefix="rpg-eval-") as tmp,
        closing(SqliteRuntimeStore.open(Path(tmp) / "runtime.sqlite")) as store,
        patch.object(long_term, "FACTS_DB_PATH", Path(tmp) / "facts.sqlite"),
    ):
        asyncio.run(evaluate(store, args.output))


if __name__ == "__main__":
    main()
