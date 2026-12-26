"""Real managed dispatch and verifier with local stubs at hardware, network and CLI boundaries."""
import asyncio
import json
import os
from pathlib import Path
import sys
from unittest.mock import AsyncMock
from zipfile import ZipFile

import pytest

from agent import flash_budget as budget, project_cloud
from agent.service import codex_quota as quota
from evals.aelia.lantern import game_design as design, open_play, phase4f_v2 as driver
from evals.aelia.lantern.mini_cloud import Cloud, KEYS


def test_single_primary_reservation_and_persistent_mini_balance(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(budget,"LIMIT",150)
    ticket = budget.allocate_mini("4f",100)
    assert ticket == budget.allocate_mini("4f",100)
    budget.reserve("main", 6, input_limit=1)
    with pytest.raises(ValueError):
        budget.reserve("over",1,input_limit=0)
    mini = budget.Allocation(budget.month_now(),100,tmp_path/"mini.db")
    call = budget.reserve("plan",1,model="kimi-k3",input_limit=1,allocation=mini)
    with pytest.raises(ValueError):
        budget.reserve("over",1,input_limit=1,allocation=mini)
    assert budget.settle(call, dict(prompt_tokens=1,completion_tokens=0))==16
    budget.reserve("review",10,input_limit=2,allocation=mini)
    monkeypatch.setattr(budget,"month_now",lambda:"later")
    with pytest.raises(ValueError,match="expired"):
        budget.reserve("review",1,input_limit=1,allocation=mini)


def test_recording_cannot_cross_versions_or_substitute_partial_run():
    state = dict(sha256="base",verdict="full_game",battle=1,result="defeat",
                 observations=[dict(mode="background",seq=i,digest=str(i)) for i in range(12)],
                 tasks=[{}, dict(state="done",events=[dict(seq=3,notes=["困惑"])],
                        review=dict(seq=11,result=dict(title="灯灭",button="回到灯前重开")))])
    assert {1,3,11} <= {f["seq"] for f in open_play.sample(state,"base")}
    with pytest.raises(ValueError):
        open_play.sample(state,"candidate")
    with pytest.raises(ValueError):
        open_play.sample(dict(state,verdict="incomplete"),"base")


@pytest.mark.parametrize("scenario,expected", [("repair","delivered"), ("missing","investigate"),
                                               ("dispute","delivered"), ("fail","pause"), ("hold","clarify")])
def test_open_project(tmp_path,monkeypatch,scenario,expected):
    package = Path(os.environ.get("LANTERN_V2_PACKET","realtest_reports/aelia-4f-mini-v1"))
    if not (package/"index.html").is_file():
        pytest.skip("Set LANTERN_V2_PACKET to the v1 delivery")
    root=tmp_path/"run"
    out=root/"evidence"
    out.mkdir(parents=True)
    monkeypatch.setenv("HOME",str(tmp_path))
    for k in KEYS:
        monkeypatch.setenv(k,"fake-"+k)
    cloud = Cloud(dict(month=budget.month_now(),limit=18000000,ticket=1),out)
    calls=[]
    async def api(system,data,*,model,schema,stage,api_key,allocation,limit):
        flash = model=="deepseek-flash"
        assert api_key=="fake-"+KEYS[0 if flash else 1] and allocation is cloud.allocation
        assert "PRIVATE_SKILL_BODY" not in json.dumps(data)
        calls.append(model)
        kind=schema["title"]
        if kind=="Direction":
            assert data["play"]["outcome"]=="defeat" and "design" not in data
            result=dict(problem="试玩观察甲", evidence=["original-1"],query="hints",skills=["card-roguelike"],
                        online_skill="frontend-design",pictures=[dict(query="example game",purpose="p",accept="a",reject="r")])
        elif kind=="Design":
            assert model=="kimi-k3" and "借鉴法" in data["skills"] and data["references"]==["参考乙"]
            result=dict(diagnosis=data["problem"],proposal="改善甲",applied="借鉴法",criteria=["清晰度"],observe="注意甲")
        elif kind=="Gate":
            result=dict(action="clarify" if scenario=="hold" else "prototype",reason="测试")
        else:
            after=next(iter(data["candidate"]["frames"]))
            verdict = "failed" if scenario=="fail" or (scenario=="repair" and after=="v1-1") else "passed"
            if scenario=="dispute" and flash:
                verdict="conflict"
            result=dict(checks=[dict(criterion=1,status=verdict,before="original-1",
                        after="bogus" if scenario=="missing" else after,reason="画面问题")],
                        experience="体验",rework="修正甲")
        return json.dumps(result),dict(model=model)
    monkeypatch.setattr(project_cloud,"ask",api)
    async def ask(system,data,**kwargs):
        assert "PRIVATE_SKILL_BODY" in str(data["skills"])
        return json.dumps(dict(methods=["借鉴法"],references=["参考乙"])),{}
    monkeypatch.setattr(design,"_ask",ask)
    monkeypatch.setattr(design,"read_sources",AsyncMock(return_value=([dict(type="技能",excerpt="PRIVATE_SKILL_BODY",skill="online")],[])))
    monkeypatch.setattr(design,"visual_search",AsyncMock(return_value=[
        dict(query="example game",status="reviewed",board=[dict(scene="乙")])]))
    async def play(root,label,html,focus):
        assert focus==("" if label=="original" else "注意甲")
        return dict(sha256=driver.digest(html),outcome="defeat",frames={label+"-1":"甲"}, player_notes=[])
    async def extra(root,label,sha,focus,*,more):
        assert more and scenario=="missing"
        return dict(sha256=sha,frames={label+"-1":"甲",label+"-2":"乙"})
    monkeypatch.setattr(open_play,"inspect_frames",extra)
    monkeypatch.setattr(open_play,"play",play)
    monkeypatch.setattr(quota,"read_limits",AsyncMock(return_value=quota.CodexQuotaSnapshot("test", (quota.CodexQuotaWindow("5h", 88),))))
    codex = tmp_path/"codex"
    codex.write_text(f"#!{sys.executable}\n"+r"""
from pathlib import Path
import sys, os, json
assert sys.argv[sys.argv.index("--model")+1]=="gpt-6-luna" and 'model_reasoning_effort="max"' in sys.argv
assert not os.getenv("OGROUTER_API_KEY") and not os.getenv("DEEPSEEK_API_KEY")
prompt=sys.stdin.read()
assert "改善甲" in prompt and "借鉴法" in prompt and "#shop-screen" not in prompt
p=Path("index.html")
html=p.read_text()
if "<!--first-->" in html:
    assert "修正甲" in prompt and "已载入候选" in prompt
    html+="<!--second-->"
else:
    html+="<!--first-->"
p.write_text(html)
print(json.dumps(dict(type="thread.started",thread_id="offline")))
print(json.dumps(dict(type="item.completed",item=dict(type="agent_message",id="a",text="finished"))))
print(json.dumps(dict(type="turn.completed")))
""")
    codex.chmod(0o755)
    monkeypatch.setenv("PATH",str(tmp_path)+os.pathsep+os.environ["PATH"])
    monkeypatch.setenv("TSAGENT_ALLOW_LOCAL_EXECUTION","1")
    report=asyncio.run(driver.run(package,root,cloud))
    assert report["status"]==expected, report
    assert len(report["attempts"])==dict(hold=0,missing=1,dispute=1,repair=2,fail=2)[scenario]
    assert ("qwen3.8-max" in calls)==(scenario=="dispute")
    assert calls[:3]==["deepseek-flash","kimi-k3","deepseek-flash"]
    n=len(calls)
    assert asyncio.run(driver.run(package,root,cloud))==report and len(calls)==n
    driver.archive(root,report)
    with ZipFile(root/"Aelia-Mini-4F-v2-results.zip") as z:
        assert ("index.html" in z.namelist())==(expected=="delivered")
        assert all(b"fake-" not in z.read(name) and b"PRIVATE_SKILL_BODY" not in z.read(name) for name in z.namelist())
        if expected=="delivered":
            assert driver.digest(z.read("index.html"))==report["sha256"]


def test_independent_client_follows_games_without_manual_relaunch(tmp_path,monkeypatch):
    import subprocess
    # Simulate the supervisor and dedicated capture client. No access to desktop.
    binary = tmp_path/"app/build/freefall-client"
    binary.parent.mkdir(parents=True)
    binary.write_text("""#!/bin/bash
test -z "$OGROUTER_API_KEY" || exit 1
if [ "$1" = doctor ]; then
printf 'ok Screen Recording\nok Accessibility\nok Post events\nok Listen to input\n'
else
echo "${ROOT##*/}" >> "$PWD/connected"
fi
""")
    (tmp_path/"pgrep").write_text("#!/bin/bash\necho 20\n")
    (tmp_path/"python").write_text("""#!/bin/bash
for label in original v1 v2; do
  mkdir -p "mini-v2/$label"
  touch "mini-v2/$label/client-ready"
  while [ ! -e "mini-v2/$label/client.exit" ]; do sleep 0.1; done
done
""")
    for path in (binary,tmp_path/"python",tmp_path/"pgrep"):
        path.chmod(0o755)
    monkeypatch.setenv("PATH",str(tmp_path)+os.pathsep+os.environ["PATH"])
    monkeypatch.setenv("FREEFALL_ROOT",str(tmp_path))
    monkeypatch.setenv("FREEFALL_PORT","18765")
    monkeypatch.setenv("TSAGENT_QWEN_PORT","18084")
    monkeypatch.setenv("OGROUTER_API_KEY","offline-token")
    script=Path("scripts/mini_freefall.sh").resolve()
    subprocess.run(["bash",script,"project"],check=True,cwd=tmp_path,timeout=20)
    assert (tmp_path/"connected").read_text().splitlines()==["original","v1","v2"]


async def test_review_frames_resume_with_no_new_game(tmp_path,monkeypatch):
    folder=tmp_path/"original/freefall"
    folder.mkdir(parents=True)
    (tmp_path/"evidence").mkdir()
    html=b"offline build"
    sha=driver.digest(html)
    frames=[]
    for seq in range(25):
        data=str(seq).encode()
        path=folder/f"{seq}.png"
        path.write_bytes(data)
        frames.append(dict(mode="background",seq=seq,digest=driver.digest(data),image=path.name))
    driver.save(folder/"session.json",dict(sha256=sha,verdict="full_game",battle=1,result="victory",
        observations=frames,tasks=[dict(elapsed_s=1),dict(state="done",notes=["note"],elapsed_s=4,
        review=dict(seq=24,result=dict(title="焚卷已熄",button="再开一局")))]))
    # Simulate a stop between the final frame and the supervisor summary.
    monkeypatch.setattr(open_play, "run_window", AsyncMock(side_effect=AssertionError("unexpected replay")))
    vision=AsyncMock(return_value=(dict(scene="A",visible="B",observation="C"),{}))
    monkeypatch.setattr(open_play,"local_vision",vision)
    first=await open_play.play(tmp_path,"original",html,"")
    assert first["player_notes"]==["note"] and "original-24" in first["frames"]
    extra=await open_play.inspect_frames(tmp_path,"original",sha,"",more=True)
    assert len(extra["frames"])==len(first["frames"])+6
    assert await open_play.play(tmp_path,"original",html,"")==first
    assert vision.await_count==len(extra["frames"])


async def test_missing_cloud_keys_stop_after_baseline(tmp_path,monkeypatch):
    package=Path(os.environ.get("LANTERN_V2_PACKET","realtest_reports/aelia-4f-mini-v1"))
    if not (package/"index.html").is_file():
        pytest.skip("Set LANTERN_V2_PACKET to the v1 delivery")
    monkeypatch.setenv("HOME",str(tmp_path))
    for key in KEYS:
        monkeypatch.delenv(key,raising=False)
    (tmp_path/"evidence").mkdir()
    cloud=Cloud(dict(month=budget.month_now(),limit=18000000,ticket=1),tmp_path/"evidence")
    monkeypatch.setattr(open_play,"play",AsyncMock(return_value={}))
    result=await driver.run(package,tmp_path,cloud)
    assert result["status"]=="needs_cloud_keys" and not (tmp_path/"trial.db").exists()
    assert cloud.costs()==[] and open_play.play.await_count==1


async def test_mini_calls_both_providers_with_its_own_budget(tmp_path,monkeypatch):
    import httpx
    monkeypatch.setenv("HOME",str(tmp_path))
    for k in KEYS:
        monkeypatch.setenv(k,"fake-"+k)
    cloud=Cloud(dict(month=budget.month_now(),ticket=3,limit=18000000),tmp_path)
    calls=[]
    async def catalog(self,url,*,headers):
        assert headers["Authorization"]=="Bearer fake-OGROUTER_API_KEY"
        return httpx.Response(200,request=httpx.Request("GET",url),json={"data":[
            dict(id="kimi-k3",max_completion_tokens=131072)]})
    async def answer(self,url,*,headers,json):
        model=json["model"]
        key=KEYS[0 if model=="deepseek-flash" else 1]
        assert headers["Authorization"]=="Bearer fake-"+key
        calls.append(url)
        return httpx.Response(200,request=httpx.Request("POST",url),headers={"X-OGRouter-Model":model},
                json=dict(model=model,usage=dict(prompt_tokens=120,completion_tokens=11),
                          choices=[dict(finish_reason="stop",message=dict(content='{"action":"prototype","reason":"ok"}'))]))
    monkeypatch.setattr(httpx.AsyncClient,"get",catalog)
    monkeypatch.setattr(httpx.AsyncClient,"post",answer)
    for model in ["deepseek-flash","kimi-k3","deepseek-flash"]:
        result=await cloud.ask("test-"+model,"role",dict(visible="123"),design.Gate,model=model)
        assert result.action=="prototype"
    assert calls==["https://api.deepseek.com/v1/chat/completions","https://ogrouter.ai/v1/chat/completions"]
    assert [row["micro_cny"] for row in cloud.costs()]==[328,2800]
    assert not (tmp_path/".tsagent/flash-planning.sqlite").exists()



def test_stop_follows_relocated_workspace(tmp_path):
    from evals.aelia.lantern.project import link_stop

    root = tmp_path / "trial"
    folder = root / "original"
    folder.mkdir(parents=True)
    (folder / "STOP").symlink_to(tmp_path / "previous" / "STOP")
    link_stop(folder)
    moved = root.rename(tmp_path / "moved")
    (moved / "STOP").touch()
    assert (moved / "original" / "STOP").samefile(moved / "STOP")
