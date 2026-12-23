"""Play and review an imported Lantern build. Only the project driver dispatches coding."""
import asyncio
import logging
from io import BytesIO
from pathlib import Path

from PIL import Image

from agent.desktop import local_vision
from agent.desktop_trial import digest, exclusive_trial, play_candidate, prepare_window, record_session, save
from agent.local_qwen import metrics


async def check_vision():
    image = Image.new("RGB", (224, 224), "blue")
    buf = BytesIO()
    image.save(buf, "PNG")
    reply, usage = await local_vision(
        buf.getvalue(), "image/png", "Which color fills the image? Return JSON with key color.",
        stage="preflight", schema={"type": "object", "properties": {"color": {"enum": ["red", "blue", "green", "yellow"]}},
                "required": ["color"], "additionalProperties": False},
    )
    if reply["color"] != "blue":
        raise RuntimeError("Qwen failed the image check; no coding attempt started")
    return usage


async def review(root, args, journal):
    from agent.freefall_trial import run_freefall

    html = (root/"index.html").read_bytes()
    sha = digest(html)
    if sha != args.sha256:
        raise ValueError("Imported file digest mismatch")
    check = await check_vision()
    save(root/"vision-preflight.json", check)
    journal["stage"] = args.engine
    folder = root / args.engine
    folder.mkdir(exist_ok=True)
    if args.engine == "freefall":
        session = await run_freefall(folder, sha, args.live)
        save(root/"outcome.json", {"sha256":sha, "coding_calls":0, "verdict":session["verdict"],
                                   "result":session.get("result"), "tasks":len(session["tasks"])})
        return
    _, _, action, reason = await play_candidate(html, folder, pause_after=args.pause_after, attach=args.attach)
    save(root/"outcome.json", {"action":action,"reason":reason,"sha256":sha,"coding_calls":0})


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("root",type=Path)
    parser.add_argument("--engine",choices=["dsh","freefall"],default="dsh")
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--pause-after",type=int,default=0)
    parser.add_argument("--attach",action="store_true")
    parser.add_argument("--live",action="store_true")
    parser.add_argument("--prepare",action="store_true")
    args = parser.parse_args()
    root = args.root.resolve()
    metrics.setLevel(logging.INFO)
    metrics.addHandler(logging.FileHandler(root / "inference.jsonl", encoding="utf-8"))
    with exclusive_trial(root):
        if args.prepare:
            html = (root/"index.html").read_bytes()
            if digest(html) != args.sha256:
                raise ValueError("Candidate digest mismatch")
            print(prepare_window(html, root/args.engine)[0])
        else:
            with record_session(root, args.sha256) as journal:
                journal.update(stage="preflight", engine=args.engine)
                asyncio.run(review(root, args, journal))
                journal["stage"] = "returned"
