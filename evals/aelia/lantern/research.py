"""Mini: consume the primary machine's Flash brief. No cloud planning or coding."""
import asyncio
import hashlib
import json
import argparse
from pathlib import Path

from agent.visual_review import exclusive_lock as exclusive_trial, save_json_atomic as save
from agent.project_research import ResearchBrief, visual_search
from evals.aelia.lantern.run import check_vision


async def main(root: Path, plan_file: Path, *, window_id=None):
    raw = plan_file.read_bytes()
    package = json.loads(raw)
    brief = ResearchBrief.model_validate(package["plan"])
    receipt = package["receipt"]
    if receipt["model"] != "deepseek-flash" or receipt["stage"] != "flash_research" or receipt["finish_reason"] != "stop":
        raise ValueError("Expected completed Flash research brief")
    jobs = [(t.query, t.criteria()) for t in brief.tasks]
    out = root/"results"
    identity = dict(sha256=hashlib.sha256(raw).hexdigest(), queries=[q for q, _ in jobs])
    with exclusive_trial(out):
        manifest = out/"queries.json"
        if manifest.exists() and json.loads(manifest.read_text()) != identity:
            raise ValueError("Brief changed; use a new results directory")
        save(manifest, identity)
        if (out/"STOP").exists():
            raise InterruptedError("Manual takeover")
        if not (out/"vision.json").exists():
            save(out/"vision.json", await check_vision())
        summary = out/"references.json"
        save(summary, dict(**identity, state="running"))
        rows = await visual_search(jobs, out, window_id=window_id)
        board = [image for r in rows for image in r["board"]]
        usable = [image for image in board if image["decision"] == "借鉴"]
        coverage = ("interface" if any(image["relevance"] == "同类界面" for image in usable)
                    else "style_only" if usable else "none")
        statuses = [r["status"] for r in rows]
        state = "blocked" if "blocked" in statuses else "partial" if "failed" in statuses else "complete"
        save(summary, dict(**identity, state=state, coverage=coverage, statuses=statuses,
             notes=[n for r in rows for n in r["notes"]], board=board, calls=[c for r in rows for c in r["calls"]]))
        print(state, coverage, statuses)
        return state == "complete" and coverage == "interface"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("brief", type=Path)
    parser.add_argument("--window-id", type=int, help="Use a chosen Chrome window instead of opening a new one")
    args = parser.parse_args()
    ok = asyncio.run(main(args.root.resolve(), args.brief, window_id=args.window_id))
    raise SystemExit(0 if ok else 2)
