"""Offline Mini driver: real worktrees, service and verifier; no real coding or cloud model."""
import asyncio
import json
import os
from pathlib import Path
import shutil
import sys
from unittest.mock import AsyncMock
from zipfile import ZipFile

import pytest

from agent.service import codex_quota as quota
from evals.aelia.lantern import phase4f as driver, shop_trial
from evals.aelia.lantern.shop_verify import verify


def test_visual_verdict():
    def result(*answers):
        return shop_trial.visual_result({i:dict(clearer=a, candidate="top") for i,a in enumerate(answers)})
    assert result("top","tie","top") == "passed"
    assert result("tie","tie","tie") == "failed"
    assert result("bottom","top","top") == "failed"
    assert result("unreadable","top","top") == "missing"


@pytest.fixture
def packet(tmp_path):
    if "AELIA_TEST_HANDOFF" not in os.environ:
        pytest.skip("Original game is in the Mini packet")
    folder = tmp_path / "packet"
    folder.mkdir()
    shutil.copyfile(Path(os.environ["AELIA_TEST_HANDOFF"])/"index.html", folder/"index.html")
    shutil.copyfile("realtest_reports/aelia-4f-main/brief.json", folder/"brief.json")
    return folder


def test_scope_and_decision(packet):
    original = (packet/"index.html").read_bytes()
    for extra in [b"#shop-screen .a, body{color:red}", b"#shop-screen .a{} body{display:none}",
                  b"#shop-screen .a{background:url(https://example.org)}"]:
        with pytest.raises(ValueError, match="CSS"):
            verify(original.replace(b"</style>", extra+b"</style>"), original)
    brief = driver.read(packet, "brief.json")
    brief["design"]["result"]["trial"] = "Skip playing"
    with pytest.raises(ValueError, match="different design"):
        driver.assignment(brief)


@pytest.mark.parametrize("mode,expected", [("repair","delivered"), ("static","delivered"),
                                          ("worse","pause"), ("missing","investigate"), ("quota","quota_hold")])
def test_loop(tmp_path, packet, monkeypatch, mode, expected):
    root = tmp_path / "trial"
    root.mkdir()
    stub = tmp_path / "codex"
    stub.write_text(f"#!{sys.executable}\n" + r"""
import json,os,sys
from pathlib import Path
args=sys.argv
assert args[args.index("--model")+1]=="gpt-6-luna" and 'model_reasoning_effort="max"' in args
prompt=sys.stdin.read()
assert '霄的派工说明' in prompt and 'shop-screen' in prompt
p=Path("index.html")
s=p.read_text()
calls=Path(os.environ["ATTEMPTS"])
n=len(calls.read_text()) if calls.exists() else 0
calls.write_text("x"*(n+1))
css="#shop-screen .price{font-size:16px}"
if os.environ["SCENARIO"]=="static":
    if n==0: css="body{color:red}"
    else: assert "核验失败的提交" in prompt
elif n:
    assert css in s and "已载入候选" in prompt and "状态文字" in prompt
    css="#shop-screen .price{font-weight:800}"
p.write_text(s.replace("</style>",css+"</style>"))
print(json.dumps({"type":"thread.started","thread_id":"offline"}))
print(json.dumps({"type":"item.completed","item":{"type":"agent_message","id":"answer","text":"done"}}))
print(json.dumps({"type":"turn.completed"}))
""")
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path)+os.pathsep+os.environ["PATH"])
    monkeypatch.setenv("SCENARIO", mode)
    monkeypatch.setenv("TSAGENT_ALLOW_LOCAL_EXECUTION", "1")
    calls = tmp_path / "calls"
    monkeypatch.setenv("ATTEMPTS", str(calls))
    monkeypatch.setattr(driver, "check_vision", AsyncMock(return_value={}))
    limits = AsyncMock(return_value=quota.CodexQuotaSnapshot("test", (quota.CodexQuotaWindow("5h", 30 if mode=="quota" else 90),)))
    monkeypatch.setattr(quota, "read_limits", limits)
    def play(root, folder, html, tx):
        folder.mkdir(exist_ok=True)
        return dict(sha256=driver.digest(html), issues=[])
    async def compare(base, folder, n):
        choice = "bottom" if mode=="worse" or n==1 else "top"
        return {"open":dict(clearer="unreadable" if mode=="missing" else choice,
                            candidate="top", reason="状态文字", change="增大字号")}
    monkeypatch.setattr(shop_trial, "play", play)
    monkeypatch.setattr(shop_trial, "compare", compare)
    report = asyncio.run(driver.run(packet, root))
    assert report["status"] == expected, report
    driver.archive(root,report)
    with ZipFile(root/"Aelia-Mini-4F-v1-results.zip") as z:
        assert ("index.html" in z.namelist()) == (expected=="delivered")
        if expected=="delivered":
            assert driver.digest(z.read("index.html")) == report["sha256"]
    if mode=="quota":
        assert not calls.exists()
        return
    count = 1 if mode=="missing" else 2
    assert limits.await_count == count
    assert asyncio.run(driver.run(packet, root)) == report
    assert calls.read_text() == "x"*count and limits.await_count == count


def test_pairing_preserves_evidence_on_interruption(tmp_path, monkeypatch):
    from PIL import Image
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    new.mkdir()
    for name in ("open", "saved", "bought"):
        Image.new("RGB",(100,80),"red").save(old / (name+".png"))
        Image.new("RGB",(100,80),"red" if name=="bought" else "blue").save(new / (name+".png"))
    first = dict(clearer="bottom",reason="价格醒目",change="")
    second = dict(clearer="top",reason="禁用态清楚",change="")
    vision = AsyncMock(side_effect=[(first,{}), TimeoutError(), (second,{})])
    monkeypatch.setattr(shop_trial, "local_vision", vision)
    with pytest.raises(TimeoutError):
        asyncio.run(shop_trial.compare(old,new,1))
    reviews = asyncio.run(shop_trial.compare(old,new,1))
    assert reviews["bought"]["clearer"] == "tie"
    assert shop_trial.visual_result(reviews) == "passed"
    assert vision.await_count==3


@pytest.mark.host_integration
def test_webkit_fixture(packet, tmp_path):
    import json
    game = (packet/"index.html").read_bytes()
    tx = json.loads(verify(game,game,baseline=True))
    assert shop_trial.play(tmp_path,tmp_path/"baseline",game,tx)["issues"] == []
    broken = game.replace(b"</style>", b"#shop-screen .bank-controls button{pointer-events:none}</style>")
    assert shop_trial.play(tmp_path,tmp_path/"hidden",broken,tx)["issues"]
