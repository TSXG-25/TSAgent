import asyncio
from dataclasses import dataclass
import json
from types import SimpleNamespace as Obj
import time
from unittest.mock import AsyncMock

import pytest

from scripts import lantern_freefall as shop


@dataclass
class Verdict:
    action: str = "confirm"
    reason: str = "risk 1.00 >= 0.8"
    risk: float = 1.0


class Gate:
    async def finalize(self, cmd, verdict):
        return verdict

    def held_keys(self):
        return self.held

    def mouse_held(self):
        return False


@pytest.fixture
def trial(tmp_path):
    import hashlib
    index = tmp_path/"index.html"
    index.write_bytes(b"isolated offline game")
    game_sha = hashlib.sha256(index.read_bytes()).hexdigest()
    (tmp_path/"freefall").mkdir()
    state = dict(sha256=game_sha, deadline=time.time()+10,
                 tasks=[dict(task_id=4, mode="background", state="active")])
    (tmp_path/"freefall/session.json").write_text(json.dumps(state))
    session = Obj(WireGate=Gate)
    shop.install_shop_policy(session, tmp_path, game_sha)
    gate = session.WireGate()
    button = dict(role="AXButton", title="🫖 灯火疗愈 恢复 14 点生命 💰 12 金 · 点击购买",
                  x=645, y=447, w=145, h=123)
    buttons = {3:button}
    table = Obj(table="shop", elements=buttons, frame_seq=632, get=buttons.get)
    gate.s = Obj(current=4, mode="background", private_capture=True, target_app="AeliaTrial",
                 stopping=False, stopped=set(), cmd_id="c_000000000045",
                 ring=Obj(newest=lambda:Obj(seq=632, width=1280, height=838)),
                 elements=Obj(wait_for=AsyncMock(return_value=table)))
    gate.held = set()
    cmd = Obj(verb="click", args=dict(x=694, y=525, count=1, button="left"))
    return gate, cmd, table


def test_shop_click_and_element_confirmation_are_scoped_and_logged(tmp_path, trial):
    gate, cmd, table = trial
    original = Verdict()
    result = asyncio.run(gate.finalize(cmd, original))
    assert result.action == "allow" and original.action == "confirm"
    event = json.loads((tmp_path/"shop-policy.jsonl").read_text())
    assert event["cmd_id"] == gate.s.cmd_id and event["task_id"] == 4
    assert event["preauthorized"]["button"] == table.get(3)["title"]
    assert event["preauthorized"]["frame"] == 632 and event["risk"] == 1
    for name in ("存入", "取出"):
        table.get(3)["title"] = name
        press = Obj(verb="el_press", args=dict(table="shop", el=3))
        assert asyncio.run(gate.finalize(press, Verdict())).action == "allow"
        press.args["table"] = "earlier"
        assert asyncio.run(gate.finalize(press, Verdict())).action == "confirm"


def test_game_scope_does_not_change_unrelated_confirmation_or_denial(tmp_path, trial):
    gate, cmd, table = trial
    def unchanged(v):
        assert asyncio.run(gate.finalize(cmd, v)) is v
    unchanged(Verdict(action="deny"))
    unchanged(Verdict(action="allow"))
    unchanged(Verdict(reason="no usable risk score"))
    for args in (dict(x=20), dict(button="right"), dict(count=2)):
        other = Obj(verb="click", args=cmd.args | args)
        assert asyncio.run(gate.finalize(other, Verdict())).action == "confirm"
    assert asyncio.run(gate.finalize(Obj(verb="type", args={}), Verdict())).action == "confirm"
    for fields in (dict(title="确认支付"), dict(title="💰 12 金 · 已售出"),
                   dict(enabled=False), dict(role="AXLink")):
        before = table.get(3).copy()
        table.get(3).update(fields)
        unchanged(Verdict())
        table.elements[3] = before
    gate.held.add("cmd")
    unchanged(Verdict())
    gate.held.clear()
    table.frame_seq -= 1
    unchanged(Verdict())
    table.frame_seq += 1
    (tmp_path/"STOP").touch()
    unchanged(Verdict())


@pytest.mark.parametrize("change", [
    dict(current=5), dict(stopping=True), dict(stopped={4}), dict(mode="drive"),
    dict(mode="dry-run"), dict(target_app="Other"), dict(private_capture=False),
])
def test_other_target_or_control_keeps_confirmation(trial, change):
    gate, cmd, _ = trial
    vars(gate.s).update(change)
    assert asyncio.run(gate.finalize(cmd, Verdict())).action == "confirm"


def test_changed_game_cannot_install_policy(tmp_path):
    (tmp_path/"index.html").write_bytes(b"another game")
    with pytest.raises(ValueError, match="Unexpected Lantern"):
        shop.install_shop_policy(Obj(), tmp_path, "different-build")


def test_old_checkpoint_cannot_authorize_a_purchase(tmp_path, trial):
    gate, cmd, _ = trial
    path = tmp_path/"freefall/session.json"
    state = json.loads(path.read_text())
    for old in (dict(deadline=0), dict(sha256="unrelated"),
                dict(tasks=[dict(task_id=4, mode="background", settled=True)])):
        path.write_text(json.dumps(state | old))
        assert asyncio.run(gate.finalize(cmd, Verdict())).action == "confirm"


def test_card_refresh_requires_unique_same_position_and_value():
    from dataclasses import dataclass

    @dataclass
    class Cmd:
        args: dict
    card = dict(role="AXButton",title="点数 7 符牌",x=45,y=9,w=82,h=140)
    cmd = Cmd(dict(table=1,el=2,element=card))
    table = Obj(table=2,elements={3:card.copy()})
    assert shop.refresh_card(cmd, table).args == dict(table=2,el=3,element=card)
    assert cmd.args["table"] == 1
    for delta in (dict(title="点数 5 符牌"),dict(x=46),dict(enabled=False)):
        table.elements = {3:{**card,**delta}}
        assert shop.refresh_card(cmd,table) is cmd
    table.elements = {3:card,4:card}
    assert shop.refresh_card(cmd,table) is cmd
    assert shop.card_key(dict(card,title="打出组合")) is None


def test_second_card_uses_new_table_through_same_dispatch(tmp_path):
    from dataclasses import dataclass

    @dataclass
    class Cmd:
        args: dict
        verb: str = "el_press"

    log = []
    class Brain:
        async def _dispatch(self, cmd, *args):
            log.append(cmd.args["table"])
    session = Obj(SessionBrain=Brain)
    shop.install_timing(session,tmp_path)
    brain = session.SessionBrain()
    old = Obj(seq=1,width=640,height=480)
    new = Obj(seq=2,width=640,height=480)
    card = dict(role="AXButton",title="点数 8 符牌",x=100,y=80,w=50,h=80)
    table = Obj(table="new", frame_seq=2, elements={9:card.copy()})
    s = Obj(mode="background",private_capture=True,target_app="AeliaTrial",stopping=False,
            cmd_id=2,sent_cmd_id=2,ring=Obj(newest=lambda:new),
            elements=Obj(wait_for=AsyncMock(return_value=table)))
    brain.executor=Obj(s=s)
    timing=Obj(extra={},clocks=lambda:{})
    for x in [10,100]:
        asyncio.run(brain._dispatch(Cmd(dict(el=2,table="old",element=dict(card,x=x))),timing,old))
    assert log == ["old","new"]
