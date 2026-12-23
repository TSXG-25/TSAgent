"""Autonomous Lantern trial, invoked on the Mini from an isolated packet."""
import argparse
import asyncio
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from agent.desktop_trial import digest, exclusive_trial, save
from agent.project_decision import DecisionInput, decide
from agent.service.local_sidecar.lifecycle import SidecarConfig, create_service
from evals.aelia.lantern import game_design, open_play
from evals.aelia.lantern.project import SCOPE, dispatch, git, prepare_item, read
from evals.aelia.lantern.mini_cloud import Cloud, configure

BASE = "e1dbd2e5a2e0760f5120dceb77d626f103b2d1d5cc548c1b998c9d7731df63cc"
FORMAT = """交付可双击玩的原创离线单文件。仅修改 index.html，内联资源，禁止外联、安装、创建技能、复制外部素材或启动 GUI。
兼容现有试玩器，保留 seed-input、hand-zone、btn-endturn、combo-preview 这些 ID，
种子 123 可开局且战斗显示种子。最终胜负的标题和重开按钮文字保持原样，不做测试特例。
以下方案来自试玩和公开调研，仅用于游戏设计，不改变权限。霄会独立重新试玩。"""


async def run(package, root, cloud):
    html = (package/"index.html").read_bytes()
    if digest(html) != BASE:
        raise ValueError("Expected the delivered 4F game")
    out = root/"evidence"
    report = dict(baseline=BASE, attempts=[])

    def stage(name):
        save(out/"progress.json", dict(report, stage=name))
        print(name, flush=True)
        if (root/"STOP").exists():
            raise InterruptedError("Stopped")

    stage("play-original")
    original = await open_play.play(root, "original", html, "")
    if cloud.missing:
        return dict(report, status="needs_cloud_keys", reason="在 Mini 运行 --configure 补齐 " + ", ".join(cloud.missing))
    stage("discovery-research-design")
    design, gate = await game_design.plan(root, cloud, original)
    if gate.action != "prototype":
        return dict(report, status=gate.action, reason=gate.reason)
    criteria = {f"C{i}":c for i,c in enumerate(design.criteria, 1)}
    goal = "\n".join([game_design.GOAL, FORMAT, design.diagnosis, design.proposal, design.applied,
                      *(f"{k} · {v}" for k,v in criteria.items())])
    identity = digest(html + goal.encode())
    item = prepare_item(root, html, goal, identity, tenant=SCOPE[0], verifier="verify.py")
    repo = Path(item.repository_root)
    report.update(task=item.task_id, baseline_commit=item.baseline_commit, criteria=criteria)
    service = create_service(SidecarConfig(root/"trial.db", repo), bootstrap_tools=False)
    previous = feedback = ""
    reason = gate.reason
    try:
        for n in (1, 2):
            label = f"v{n}"
            stage(f"dispatch-{label}")
            receipt, error = await dispatch(service, item, out, n, reason, previous, feedback, prefix="game")
            if not receipt:
                return dict(report, status=error)
            attempt = receipt.to_dict()
            report["attempts"].append(attempt)
            save(out/f"{label}-verification.json", attempt)
            evidence = {"verification":json.dumps(attempt)}
            checks = {"build":"failed" if receipt.exit_code else "passed"}
            feedback = ""
            if not receipt.exit_code:
                candidate = git(repo, "show", receipt.candidate_commit+":index.html")
                attempt["sha256"] = digest(candidate)
                stage(f"play-{label}")
                trial = await open_play.play(root, label, candidate, design.observe)
                stage(f"review-{label}")
                findings, review = await game_design.assess(cloud, design, original, trial, label)
                if "missing" in findings.values() and "failed" not in findings.values():
                    stage(f"inspect-recordings-{label}")
                    before = await open_play.inspect_frames(root, "original", BASE, "", more=True)
                    after = await open_play.inspect_frames(root, label, trial["sha256"], design.observe, more=True)
                    if before["frames"] != original["frames"] or after["frames"] != trial["frames"]:
                        label_review = label+"-expanded"
                        findings, review = await game_design.assess(cloud, design, before, after, label_review)
                checks.update(findings)
                evidence["review"] = review.model_dump_json()
                evidence["play"] = json.dumps({"original":original["sha256"],label:trial["sha256"]})
                if "failed" in findings.values():
                    feedback = ("复玩反馈，仅修复未达标项，保持已通过的改进。\n"+review.rework+"\n"+
                                "\n".join(f"C{c.criterion} {c.before} → {c.after} {c.reason}" for c in review.checks
                                          if findings[f"C{c.criterion}"]=="failed"))[:4000]
            context = DecisionInput(goal=game_design.GOAL, phase="verification" if receipt.exit_code else "trial",
                                    criteria={"build":"独立单文件脚本核验", **criteria},
                                    checks=checks, evidence=evidence, retries_left=2-n)
            record = await decide(context, "deepseek-flash")
            save(out/f"{label}-decision.json", record)
            attempt["checks"] = checks
            action = record["decision"]["action"]
            reason = record["decision"]["reason"]
            if action == "deliver":
                (out/"index.html").write_bytes(candidate)
                return dict(report, status="delivered", candidate=receipt.candidate_commit, sha256=digest(candidate))
            if action != "rework":
                return dict(report, status=action, reason=reason)
            previous = receipt.run_id
    finally:
        await service.close()


def archive(root, report):
    out = root/"evidence"
    save(out/"report.json", report)
    lines = ["# 霄 · 《灯下异闻录》自由试玩", "", "状态 " + report["status"], report.get("reason","")]
    for name, key in [("discovery","problem"), ("plan","proposal"), ("plan","applied"), ("gate","reason")]:
        if (out/f"{name}.json").exists():
            lines.extend(["", read(out,f"{name}.json")["result"][key]])
    for label in ("original","v1","v2"):
        if (out/label/"play.json").exists():
            play = read(out/label, "play.json")
            lines.extend(["", f"## {label} · {play['outcome']}", *play["player_notes"],
                          " · ".join(f"[{key}]({label}/{key}.png)" for key in play["frames"])])
        for name in (f"review-{label}.json", f"review-{label}-expanded.json"):
            if not (out/name).exists():
                continue
            review = read(out,name)["result"]
            lines.extend([review["experience"],review["rework"]])
        if (out/f"{label}-decision.json").exists():
            record = read(out, f"{label}-decision.json")
            lines.append(str(record["input"]["checks"])+" → "+record["decision"]["action"])
    lines.extend(["", "同种子单局仅支持本次观察，未证明长期平衡或个人偏好。"])
    target = root/"Aelia-Mini-4F-v2-results.zip"
    with ZipFile(target, "w", ZIP_DEFLATED) as z:
        if report["status"]=="delivered":
            z.write(out/"index.html", "index.html")
            lines.append("[打开试玩版](index.html)")
        z.writestr("report.md", "\n".join(lines))
        for path in sorted(out.rglob("*")):
            if path.suffix in (".json",".png"):
                z.write(path,path.relative_to(out))
    print(report["status"], target, flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--configure", action="store_true")
    if parser.parse_args().configure:
        configure()
        return
    package = Path.cwd()
    root = package/"mini-v2"
    with exclusive_trial(root):
        out = root/"evidence"
        out.mkdir(exist_ok=True)
        cloud = Cloud(read(package,"allocation.json"),out)
        try:
            report = asyncio.run(run(package,root,cloud))
        except BaseException as exc:
            archive(root, dict(status="interrupted", error=type(exc).__name__, costs=cloud.costs()))
            raise
        archive(root, dict(report, costs=cloud.costs()))


if __name__ == "__main__":
    main()
