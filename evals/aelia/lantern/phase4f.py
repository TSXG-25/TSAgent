"""Run from the Mini packet. Only AgentService dispatches coding work."""
import argparse
import asyncio
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from agent.desktop_trial import digest, exclusive_trial, save
from agent.project_decision import Decision, DecisionInput, decide
from agent.project_planning import Proposal, Review, planning_context
from agent.service.local_sidecar.lifecycle import SidecarConfig, create_service
from evals.aelia.lantern import shop_trial
from evals.aelia.lantern.project import SCOPE, dispatch, git, prepare_item, read
from evals.aelia.lantern.run import check_vision
from evals.aelia.lantern.shop_verify import verify

RULES = """仅在 index.html 第一个 </style> 前追加平铺 CSS，每个选择器以 '#shop-screen ' 加子元素开头。
不使用嵌套、@规则、转义、外链或伪元素替换文字。禁止改动 HTML、脚本、文案、玩法和其他文件。
请直接落实程序员的部分，霄会负责截图和独立核验，不需要你启动 GUI。"""


def assignment(brief):
    design = brief["design"]
    plan = Proposal.model_validate(design["result"])
    review = Review.model_validate(brief["review"]["result"])
    context = planning_context(design["material"], plan, review)
    record = brief["coordination"]
    if record["input"] != dict(context.model_dump(), options=context.options()):
        raise ValueError("Coordinator reviewed a different design")
    action = Decision.model_validate({k:v for k,v in record["decision"].items() if k != "assignee"})
    action.record(context)
    goal = "\n".join([context.goal, RULES, *plan.applications.values(),
        *(f"{s.task} 核对：{s.check}" for s in plan.steps), plan.trial,
        *(f.detail for f in review.findings), action.next_check])
    return action, goal


async def run(package, root):
    brief = read(package, "brief.json")
    original = (package / "index.html").read_bytes()
    if digest(original) != brief["baseline"]:
        raise ValueError("Wrong base file")
    action, goal = assignment(brief)
    if action.action != "prototype":
        return dict(status=action.action, reason=action.reason)
    identity = digest((package / "brief.json").read_bytes())
    out = root / "evidence"
    out.mkdir(exist_ok=True)
    item = prepare_item(root, original, goal, identity, tenant=SCOPE[0], verifier="shop_verify.py")
    repo = Path(item.repository_root)
    report = dict(task=item.task_id, brief=identity, baseline=item.baseline_commit, attempts=[])
    save(out / "project.json", report)
    transactions = json.loads(verify(original, original, baseline=True))
    baseline = shop_trial.play(root, out / "original", original, transactions)
    if baseline["issues"]:
        return dict(report, status="baseline_failed", issues=baseline["issues"])
    if not (out / "vision.json").exists():
        save(out / "vision.json", await check_vision())
    service = create_service(SidecarConfig(root / "trial.db", repo), bootstrap_tools=False)
    previous = feedback = ""
    try:
        for number in (1, 2):
            receipt, error = await dispatch(service, item, out, number, action.reason, previous, feedback, prefix="shop")
            if not receipt:
                return dict(report, status=error)
            attempt = receipt.to_dict()
            report["attempts"].append(attempt)
            folder = out / f"v{number}"
            save(out / f"v{number}-verification.json", attempt)
            stage = "verification"
            criteria = {"scope":"限定的集市 CSS 和原交易回归"}
            checks = {"scope":"failed" if receipt.exit_code else "passed"}
            evidence = {"verification":json.dumps(attempt)}
            if not receipt.exit_code:
                stage = "trial"
                html = git(repo, "show", receipt.candidate_commit + ":index.html")
                result = shop_trial.play(root, folder, html, transactions)
                evidence["window"] = json.dumps(result, ensure_ascii=False)
                criteria.update(play="购买、存入、取出、离开，数字与按钮完整可见",
                                readability="三个场景盲比至少一处更清晰且无退步")
                checks["play"] = "failed" if result["issues"] else "passed"
                if not result["issues"]:
                    reviews = await shop_trial.compare(out / "original", folder, number)
                    checks["readability"] = shop_trial.visual_result(reviews)
                    evidence["comparison"] = json.dumps({k:{a:b for a,b in v.items() if a!="usage"}
                                                         for k,v in reviews.items()}, ensure_ascii=False)
                attempt["sha256"] = result["sha256"]
            context = DecisionInput(goal=brief["design"]["material"]["目标"], phase=stage,
                                    criteria=criteria, checks=checks, evidence=evidence, retries_left=2-number)
            record = await decide(context, "deepseek-flash")
            save(out / f"v{number}-decision.json", record)
            attempt["checks"] = checks
            action = Decision.model_validate({k:v for k,v in record["decision"].items() if k!="assignee"})
            if action.action == "deliver":
                (out / "index.html").write_bytes(html)
                return dict(report, status="delivered", candidate=receipt.candidate_commit, sha256=digest(html))
            if action.action != "rework":
                return dict(report, status=action.action, reason=action.reason)
            previous = receipt.run_id
            if not receipt.exit_code:
                feedback = ("验收未达标，优先修复实际退步或未改善的项。candidate 是修改版位置。"
                            + evidence.get("comparison", evidence["window"]))[:4000]
    finally:
        await service.close()


def archive(root, report):
    out = root / "evidence"
    save(out / "report.json", report)
    lines = ["# 灯下异闻录 · 4F 集市", "", "执行状态 " + report["status"], "",
             "固定种子 123，1280×800 独立集市。检查购买、存入、取出及离开。未测试完整战斗。"]
    for index, attempt in enumerate(report.get("attempts", []), 1):
        lines.extend(["", f"## v{index} · {attempt['candidate_commit']}", "",
                      f"核验退出码 {attempt['exit_code']} · Run {attempt['run_id']}"])
        for name, label in (("open","可购买"), ("bought","已售出"), ("saved","存入后"), ("withdrawn","取出后")):
            folder = out / f"v{index}"
            if (folder / f"{name}.png").exists():
                lines.extend(["", f"**{label}**　[原版](original/{name}.png) · [候选](v{index}/{name}.png)"])
            if (folder / f"{name}-review.json").exists():
                review = read(folder, f"{name}-review.json")
                lines.append(f"候选在 {review['candidate']}，盲评 {review['clearer']}。{review['reason']}")
    if report["status"] == "delivered":
        lines.extend(["", "[打开试玩版](index.html)", "", "SHA-256 `" + report["sha256"] + "`"])
    target = root / "Aelia-Mini-4F-v1-results.zip"
    with ZipFile(target, "w", ZIP_DEFLATED) as z:
        z.writestr("report.md", "\n".join(lines) + "\n")
        for path in sorted(out.rglob("*")):
            if path.suffix in (".json", ".png"):
                z.write(path, path.relative_to(out))
        if report["status"] == "delivered":
            z.write(out / "index.html", "index.html")
    print(report["status"], target, flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("package", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    root = args.out.resolve()
    with exclusive_trial(root):
        (root / "evidence").mkdir(exist_ok=True)
        try:
            report = asyncio.run(run(args.package.resolve(), root))
        except BaseException as exc:
            archive(root, dict(status="interrupted", error=type(exc).__name__))
            raise
        archive(root, report)


if __name__ == "__main__":
    main()
