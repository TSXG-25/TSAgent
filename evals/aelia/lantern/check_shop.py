"""Offline contract probe in the Mini's pinned Freefall interpreter. No client or model."""
import asyncio
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time
from unittest.mock import AsyncMock

from freefall.commands import parse_line
from freefall.config import Config
from freefall.safety.gate import Verdict
from freefall.server import session
from freefall.types import Frame

from scripts.lantern_freefall import install_shop_policy, refresh_card

GAME_SHA = "ac24a57b4e03a7de77ba5efff5b0980fb2301d18d4b684815d2182d0af7db3f6"


async def probe(root):
    shutil.copyfile(sys.argv[1], root/"index.html")
    install_shop_policy(session, root, GAME_SHA)
    (root/"freefall").mkdir()
    state = dict(sha256=GAME_SHA, deadline=time.time()+30,
                 tasks=[dict(task_id=4, mode="background", state="active")])
    (root/"freefall/session.json").write_text(json.dumps(state))
    s = session.Session(Config(), ws=object())
    s.emit = AsyncMock()
    s.label = AsyncMock()
    s.request = AsyncMock(return_value=False)
    s.current, s.cmd_id = 4, "fixture"
    s.mode, s.target_app, s.capture_mode = "background", "AeliaTrial", "app"
    s.ring.push(Frame(b"", 1280, 838, s.clock.now(), changed=True, meta={}), seq=632)
    s.elements.receive(dict(table="shop", frame_seq=632, frame=[1280,838], elements=[
        dict(n=3, role="AXButton", title="灯火疗愈 恢复 14 点生命 💰 12 金 · 点击购买",
             x=645, y=447, w=145, h=123)]))
    gate = session.WireGate(s, None)
    click = parse_line("click 694 525 left", width=1280, height=838)
    press = parse_line("press #3", elements=s.elements.latest)
    for cmd in (click, press):
        result = await gate.finalize(cmd, Verdict("confirm", "risk 1.00 >= 0.6", 1))
        assert result.action == "allow" and "offline Lantern shop" in result.reason
    assert (await gate.finalize(click, Verdict("deny", "blocked"))).action == "deny"
    s.request.assert_not_awaited()
    (root/"STOP").touch()
    result = await gate.finalize(click, Verdict("confirm", "risk 1.00 >= 0.6", 1))
    assert result.action == "deny"
    s.request.assert_awaited_once()
    card = dict(role="AXButton",title="点数 7 符牌",x=45,y=9,w=82,h=140)
    s.elements.receive(dict(table="hand1",frame_seq=633,frame=[1280,838],elements=[dict(card,n=3)]))
    first = parse_line("press #3", elements=s.elements.latest)
    s.elements.receive(dict(table="hand2",frame_seq=634,frame=[1280,838],elements=[dict(card,n=4)]))
    updated = refresh_card(first, s.elements.latest)
    assert updated.args["el"] == 4 and updated.args["table"] == "hand2"
    assert first.args["table"] == "hand1"
    print("Freefall shop policy: offline contract passed")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as d:
        asyncio.run(probe(Path(d)))
