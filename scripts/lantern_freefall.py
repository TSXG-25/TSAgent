"""Freefall 0.2.0 service entry for one offline Lantern trial, in its own process."""
import asyncio
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import re
import sys
import time


def shop_button(cmd, table):
    """Identify an enabled in-game action from the current accessibility table."""
    a = cmd.args
    if cmd.verb == "el_press" and a["table"] == table.table:
        button = table.get(a["el"])
    elif cmd.verb == "click" and a["button"] == "left" and a["count"] == 1:
        hits = [e for e in table.elements.values()
                if e["role"] == "AXButton"
                and e["x"] <= a["x"] < e["x"] + e["w"]
                and e["y"] <= a["y"] < e["y"] + e["h"]]
        if len(hits) != 1:
            return None
        button = hits[0]
    else:
        return None
    if not button or button["role"] != "AXButton" or button.get("enabled") is False:
        return None
    name = " ".join((button.get("title") or button.get("label", "")).split())
    if name in ("存入", "取出") or re.search(r"\d+\s*金\s*·\s*点击购买$", name):
        return name
    return None


async def trial_purchase(root, gate, cmd, game_sha):
    s = gate.s
    if cmd.verb not in ("el_press", "click"):
        return None
    frame = s.ring.newest()
    if frame is None:
        return None
    table = await s.elements.wait_for(frame.seq, frame.width, frame.height)
    if not table or table.frame_seq < frame.seq:
        return None
    if (s.mode != "background" or not s.private_capture or s.target_app != "AeliaTrial"
            or s.stopping or s.current in s.stopped or (root/"STOP").exists()
            or gate.held_keys() or gate.mouse_held()):
        return None
    button = shop_button(cmd, table)
    if not button:
        return None
    # compare() records the task after checking the candidate's visible marker.
    path = root/"freefall/session.json"
    if not path.exists():
        return None
    state = json.loads(path.read_text())
    if state["sha256"] != game_sha or not state["tasks"]:
        return None
    task = state["tasks"][-1]
    if (s.current is None or task.get("task_id") != s.current or task["mode"] != "background"
            or task.get("state") != "active" or task.get("settled") or task.get("interrupted")
            or time.time() >= state["deadline"]):
        return None
    return dict(button=button, frame=table.frame_seq, table=table.table)


def install_shop_policy(session, root, game_sha):
    if hashlib.sha256((root/"index.html").read_bytes()).hexdigest() != game_sha:
        raise ValueError("Unexpected Lantern game build")

    class TrialGate(session.WireGate):
        async def finalize(self, cmd, v):
            if v.action == "confirm" and v.reason.startswith(("risk ", "target is ")):
                purchase = await trial_purchase(root, self, cmd, game_sha)
                record = dict(at=time.time(), task_id=self.s.current, cmd_id=self.s.cmd_id,
                              verb=cmd.verb, risk=v.risk, preauthorized=purchase)
                with (root/"shop-policy.jsonl").open("a", encoding="utf-8") as log:
                    print(json.dumps(record, ensure_ascii=False), file=log)
                if purchase:
                    v = replace(v, action="allow", reason=v.reason + " (offline Lantern shop)")
            return await super().finalize(cmd, v)

    # Session.brain constructs its WireGate here. Leave the installed package intact.
    session.WireGate = TrialGate


def card_key(element):
    if element["role"] != "AXButton" or element.get("enabled") is False:
        return None
    label = " ".join((element.get("title") or element.get("label", "")).split())
    if not re.fullmatch(r"点数 [1-9] 符牌", label):
        return None
    return (label, element["x"], element["y"], element["w"], element["h"])


def refresh_card(cmd, table):
    """Match only a unique unchanged card. Never transfer authorization to another action."""
    key = card_key(cmd.args["element"])
    if not key or table.table == cmd.args["table"]:
        return cmd
    matches = [(n, e) for n, e in table.elements.items() if card_key(e) == key]
    if len(matches) != 1:
        return cmd
    n, element = matches[0]
    return replace(cmd, args=dict(cmd.args, table=table.table, el=n, element=element))


def install_timing(session, root):
    def log(**fields):
        with (root/"turns.jsonl").open("a") as f:
            print(json.dumps(dict(at=time.time(), **fields)), file=f)

    class TrialBrain(session.SessionBrain):
        previous_card = None

        async def _turn(self, turn):
            self.previous_card = None
            start = time.monotonic()
            try:
                return await super()._turn(turn)
            finally:
                log(kind="turn", seconds=time.monotonic()-start)

        async def _dispatch(self, cmd, timing, frame, assessment=None, plan=None):
            s = self.executor.s
            card = card_key(cmd.args["element"]) if cmd.verb == "el_press" else None
            original = cmd
            if (card and self.previous_card and card != self.previous_card and
                    s.mode == "background" and s.private_capture and s.target_app == "AeliaTrial"
                    and not s.stopping and not (root/"STOP").exists()):
                # The game reconstructs the entire hand after every selection.
                for _ in range(10):
                    latest = s.ring.newest()
                    if (latest and latest.seq > frame.seq
                            and (latest.width, latest.height) == (frame.width, frame.height)):
                        table = await s.elements.wait_for(latest.seq, latest.width, latest.height)
                        if table and table.frame_seq >= latest.seq and table.table != cmd.args["table"]:
                            cmd = refresh_card(cmd, table)
                            break
                    await asyncio.sleep(.025)
            self.previous_card = None
            result = await super()._dispatch(cmd, timing, frame, assessment, plan)
            if not timing.extra.get("error") and s.sent_cmd_id == s.cmd_id:
                self.previous_card = card
            log(kind="action", verb=cmd.verb, remapped=cmd is not original,
                error=timing.extra.get("error"), frame=frame.seq, clocks=timing.clocks())
            return result

    session.SessionBrain = TrialBrain


if __name__ == "__main__":
    from freefall.cli import main
    from freefall.server import session

    install_shop_policy(session, Path(sys.argv[1]), sys.argv[2])
    install_timing(session, Path(sys.argv[1]))
    sys.exit(main(sys.argv[3:]))
