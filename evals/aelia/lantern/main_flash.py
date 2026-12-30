"""Resume Flash on the primary machine from a reviewed, text-only research handoff."""
import asyncio
import json
from pathlib import Path
import sys

from agent.visual_review import save_json_atomic as save
from agent.model_policy import DEEPSEEK_MODEL
from agent.project_decision import decide
from agent.project_planning import Proposal, Review, design, planning_context, review_design


async def main(root):
    material = json.loads((root/"material.json").read_text())
    stages = ["design", "review"]
    if (root/"prior.json").exists():
        stages.insert(0, "blind-review")
    for name in stages:
        path = root / (name + ".json")
        if path.exists():
            continue
        if name == "blind-review":
            prior = json.loads((root/"prior.json").read_text())
            result, receipt = await review_design(prior["material"], prior["proposal"])
        elif name == "design":
            context = dict(material)
            if (root/"feedback.json").exists():
                context["返工要求"] = json.loads((root/"feedback.json").read_text())
            result, receipt = await design(context, planner=DEEPSEEK_MODEL)
        else:
            plan = json.loads((root/"design.json").read_text())["result"]
            result, receipt = await review_design(material, plan)
        save(path, dict(result=result.model_dump(mode="json"), receipt=receipt))
        print(name, receipt["stage"], receipt["upper_micro_cny"], flush=True)

    # Save the paid review first. A coordinator outage must not repeat design or review.
    path = root / "review.json"
    packet = json.loads(path.read_text())
    if "coordination" not in packet and "verdict" not in packet["result"]:
        plan = Proposal.model_validate(json.loads((root / "design.json").read_text())["result"])
        context = planning_context(material, plan, Review.model_validate(packet["result"]))
        record = await decide(context, DEEPSEEK_MODEL)
        packet["coordination"] = record
        save(path, packet)
        print("coordination", record["decision"]["action"], flush=True)


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1])))
