"""One real, uncoached Freefall game per build. Keep the raw recording on the Mini."""
import asyncio
import os
from pathlib import Path
import sys

from pydantic import BaseModel

from agent.desktop import local_vision
from agent.desktop_trial import digest, save
from agent.freefall_trial import ENDINGS
from evals.aelia.lantern.project import link_stop, read


class Experience(BaseModel):
    scene: str
    visible: str
    observation: str


def sample(state, sha):
    if state["sha256"] != sha or state["verdict"] != "full_game":
        raise ValueError("Incomplete playthrough or wrong build")
    task = state["tasks"][-1]
    result = task["review"]["result"]
    if task["state"] != "done" or ENDINGS[(result["title"].strip(), result["button"].strip())] != state["result"]:
        raise ValueError("No confirmed ending")
    frames = {f["seq"]:f for f in state["observations"] if f["mode"]=="background"}
    unique = list({f["digest"]:f for f in frames.values()}.values())
    # Sample across the whole run, including the player's own live commentary.
    seqs = {unique[round(i*(len(unique)-1)/6)]["seq"] for i in range(1,6)}
    seqs.update([state["battle"], task["review"]["seq"]])
    notes = [e["seq"] for t in state["tasks"][1:] for e in t.get("events",[]) if e["notes"] and e["seq"] in frames]
    seqs.update(notes[:3])
    return [frames[i] for i in sorted(seqs)]


async def run_window(root, folder, sha):
    env = dict(os.environ, ROOT=str(folder), SHA=sha, FREEFALL_PORT="18765",
               PATH=str(Path(sys.executable).parent)+os.pathsep+os.environ["PATH"])
    # A fresh process gets a fresh frame counter. Never append to a dead client session.
    attempt = folder / "freefall"
    if attempt.exists():
        previous = folder / "interrupted" / str(len(list((folder/"interrupted").glob("*"))))
        previous.mkdir(parents=True)
        for p in folder.iterdir():
            if p.name not in {"interrupted","index.html","play-goal.json","STOP"}:
                p.rename(previous/p.name)
    (attempt / "runs").mkdir(parents=True)
    (attempt / "data").mkdir()
    link_stop(folder)
    with (folder/"supervisor.log").open("w") as log:
        proc = await asyncio.create_subprocess_exec(sys.executable, "-m", "scripts.mini_freefall_run", "--worker",
            env=env, stdout=log, stderr=asyncio.subprocess.STDOUT, start_new_session=True)
        try:
            status = await proc.wait()
        except asyncio.CancelledError:
            (root/"STOP").touch()
            await proc.wait()
            raise
    if status:
        raise RuntimeError(f"Freefall interrupted at {folder.name}; inspect supervisor.log")


async def play(root: Path, label: str, html: bytes, focus: str):
    folder = root / label
    folder.mkdir(exist_ok=True)
    sha = digest(html)
    game = folder / "index.html"
    if game.exists():
        if game.read_bytes() != html:
            raise ValueError("Cannot reuse play evidence for another build")
    else:
        game.write_bytes(html)
    save(folder/"play-goal.json", dict(observe=focus))
    # Freefall commits the recording before the supervisor writes its summary.
    session = folder / "freefall" / "session.json"
    if not session.exists() or read(session.parent, session.name)["verdict"] != "full_game":
        await run_window(root, folder, sha)
    return await inspect_frames(root, label, sha, focus)


async def inspect_frames(root, label, sha, focus, *, more=False):
    folder = root / label
    evidence = root/"evidence"/label
    evidence.mkdir(exist_ok=True)
    captures = folder/"freefall"
    state = read(captures,"session.json")
    frames = sample(state, sha)
    if more:
        # Fill temporal gaps in the first sample from this recording, without replaying the game.
        selected = {f["digest"] for f in frames}
        unseen = {f["digest"]:f for f in state["observations"]
                  if f["mode"]=="background" and f["digest"] not in selected}
        pool = list(unseen.values())
        count = min(6, len(pool))
        frames.extend(pool[int((i+.5)*len(pool)/count)] for i in range(count))
        frames.sort(key=lambda f:f["seq"])
    reviews = {}
    for frame in frames:
        if (root/"STOP").exists():
            raise InterruptedError("Stopped")
        data = (captures/frame["image"]).read_bytes()
        if digest(data) != frame["digest"]:
            raise ValueError("Playtest screenshot changed")
        key = f"{label}-{frame['seq']}"
        path = evidence/(key+".json")
        if not path.exists():
            (evidence/(key+".png")).write_bytes(data)
            raw, usage = await local_vision(data, "image/png",
                "独立看一张真实游戏截图。scene 写场景，visible 引用可见的关键信息或数字。"
                "observation 写一条影响你是否愿意再玩、是否有真实选择的具体观察。"
                "不要从静态图猜测之前发生的事或断言整局平衡；看不清写未知。"+focus,
                schema=Experience.model_json_schema(),stage="review")
            save(path, dict(sha256=sha, frame=frame["digest"], usage=usage,
                            observation=Experience.model_validate(raw).model_dump()))
        reviews[key] = read(evidence,path.name)["observation"]
    report = dict(sha256=sha, outcome=state["result"], frames=reviews,
                  player_notes=[note[:400] for t in state["tasks"][1:] for note in t["notes"]][-10:],
                  elapsed_s=sum(t["elapsed_s"] for t in state["tasks"]))
    save(evidence/("expanded.json" if more else "play.json"), report)
    return report
