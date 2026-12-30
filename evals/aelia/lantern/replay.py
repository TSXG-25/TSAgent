"""Blind decision replay. No source code, screenshots, tools, or dispatch."""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import secrets

import httpx

from agent.visual_review import exclusive_lock as exclusive_trial, save_json_atomic as save
from agent.model_policy import PROJECT_MODELS
from agent.project_decision import DecisionInput, Finding, decide


def cases() -> dict[str, DecisionInput]:
    # Redacted summaries. The last scenario is counterfactual, not a new measurement.
    return {
        "shop": DecisionInput(goal="仅调整集市样式，让售价、余额、存款清晰，保留交易逻辑。",
            phase="design", criteria={"read": "价格可辨认", "state": "禁用态清楚", "scope": "不改交易"},
            evidence={"R1": "五轮审查，仍有十条意见。尚无候选画面。", "R2": "基线20金可买，存10后不足，取出后恢复。"},
            findings=[Finding(detail="字号由12.32增至16可能换行。", criterion="read", risk="none", evidence="R1"),
                      Finding(detail="禁用透明度从0.55调至0.85可能像可购。", criterion="state", risk="none", evidence="R1")]),
        "proof": DecisionInput(goal="核对交易成果，如实汇报。", phase="trial",
            criteria={"interest":"确认到账利息", "heal":"确认实际恢复值"},
            evidence={"P1":"截图显示存款10变为11。", "P2":"模型宣称确认治疗量，未提供治疗前后生命值。"},
            checks={"interest":"passed", "heal":"conflict"}),
        "tradeoff": DecisionInput(goal="仅有一次可回退小样额度，提升第一局的引导和氛围。",
            phase="design", criteria={"guide":"能发现下一步", "art":"保留暖纸质感"},
            evidence={"A":"甲版氛围好，但新手找不到下一步。", "B":"乙版按钮清晰，但抛弃原有材质。"},
            findings=[Finding(detail="预算只够做一版，应先解决什么？", criterion="guide", risk="none", evidence="A")]),
    }


async def replay(folder: Path, selected: list[str], rounds: int, models: list[str]) -> None:
    with exclusive_trial(folder):
        blind = {}
        for key in selected:
            ctx = cases()[key]
            fingerprint = hashlib.sha256(ctx.model_dump_json().encode()).hexdigest()
            for number in range(1, rounds+1):
                for model in models:
                    path = folder / f"{key}-{number}-{model}.json"
                    error_path = path.with_suffix(".error.json")
                    if path.exists():
                        result = json.loads(path.read_text())
                        if result["fingerprint"] != fingerprint:
                            raise ValueError("Replay input changed; use a new output directory")
                    else:
                        # Keep an attempted cell as an outcome, even on invalid JSON or timeout.
                        # Missing keys have not reached the provider and can be filled later.
                        if error_path.exists() and not json.loads(error_path.read_text())["error"].startswith("Missing "):
                            continue
                        save(error_path, dict(error="interrupted", fingerprint=fingerprint))
                        try:
                            record = await decide(ctx, model, replay=True)
                        except (ValueError, httpx.HTTPError, KeyError) as exc:
                            # Never log provider response bodies or validation fragments.
                            code = type(exc).__name__
                            if isinstance(exc, httpx.HTTPStatusError):
                                code += "-" + str(exc.response.status_code)
                            if str(exc).startswith(("Missing OGROUTER", "Missing DeepSeek", "OGrouter does not offer")):
                                code = str(exc)
                            print(key, number, model, code, flush=True)
                            save(error_path, dict(error=code, fingerprint=fingerprint))
                            continue
                        result = dict(record, fingerprint=fingerprint, label=secrets.token_hex(4))
                        save(path, result)
                        error_path.unlink()
                    print(key, number, model, result["receipt"]["upper_micro_cny"], flush=True)
        # Include earlier successful cells when only rerunning disputed cases.
        for path in folder.glob("*-*-*.json"):
            if path.name.endswith(".error.json"):
                continue
            result = json.loads(path.read_text())
            blind[result["label"]] = dict(case=path.name.split("-")[0], decision=result["decision"])
        save(folder / "blind.json", dict(sorted(blind.items())))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--cases", nargs="+", choices=cases(), default=list(cases()))
    parser.add_argument("--rounds", type=int, choices=(1,2,3), default=1)
    parser.add_argument("--models", nargs="+", choices=PROJECT_MODELS, default=list(PROJECT_MODELS))
    args = parser.parse_args()
    asyncio.run(replay(args.folder, args.cases, args.rounds, args.models))
