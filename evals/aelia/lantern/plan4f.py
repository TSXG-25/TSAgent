"""Prepare the Lantern brief on the key-holding machine. Only send the 4E text summary."""
import asyncio
import json
from pathlib import Path

from agent.visual_review import save_json_atomic as save, sha256_bytes as digest
from agent.project_decision import decide
from agent.project_planning import Proposal, Review, design, planning_context, review_design
from evals.aelia.lantern.project import read
from evals.aelia.lantern.shop_verify import BASELINE


async def main():
    root = Path("realtest_reports/aelia-4f-main")
    root.mkdir(exist_ok=True)
    raw = (root.parent / "aelia-4e-main/material.json").read_bytes()
    # Only this reviewed summary can go through the same public route as replay.
    if digest(raw) != "358a83a9948f387b3e490c22987c35c4a86d06f22e31823ac3ca5b3ea16e668f":
        raise ValueError("Public research summary has changed")
    material = json.loads(raw)
    material["实施约束"] = (
        "限四步，输出不超过800字。原型沿用现有暖纸视觉，未出现审美分歧。只做一版可运行候选，禁止虚构用户选择、设计分歧或增加前置审批。"
        "程序员只允许在原 style 末尾追加以 #shop-screen 开头的平铺 CSS 规则，禁外部资源，不能拆分同一文本节点。"
        "霄独立负责原版与候选的截图、试玩、数字验证和结果对比，程序员不写测试或额外文件。")
    if not (root / "design.json").exists():
        plan, receipt = await design(material, planner="kimi-k3", public_material=True)
        save(root / "design.json", dict(material=material, result=plan.model_dump(), receipt=receipt))
    saved = read(root, "design.json")
    plan = Proposal.model_validate(saved["result"])
    if not (root / "review.json").exists():
        review, receipt = await review_design(saved["material"], saved["result"])
        save(root / "review.json", dict(result=review.model_dump(), receipt=receipt))
    report = read(root, "review.json")
    if not (root / "brief.json").exists():
        context = planning_context(saved["material"], plan, Review.model_validate(report["result"]))
        record = await decide(context, "deepseek-flash")
        save(root / "brief.json", dict(baseline=BASELINE, design=saved, review=report, coordination=record))
    print(read(root, "brief.json")["coordination"]["decision"])


if __name__ == "__main__":
    asyncio.run(main())
