import pytest
from agent.desktop_trial import evaluate


def test_visual_review_requires_new_evidence_for_each_scene():
    from agent.desktop_trial import MILESTONES
    trial = {"errors": [], "sha256":"v2", "observed":dict.fromkeys(MILESTONES,True),
             "steps":[{"image":k,"digest":"abc"} for k in MILESTONES],
             "evidence":{k:{"frame":k} for k in MILESTONES}}
    clean = {k:{"action":"pass","frame":k,"sha256":"abc","candidate":"v2"} for k in MILESTONES}
    before = {**clean, "seed":{**clean["seed"], "action":"fix","finding":"遮挡","check":"文字完整"}}
    action, feedback = evaluate(trial, before, {})
    assert action == "fix" and "遮挡" in feedback and "文字完整" in feedback
    assert evaluate(trial, clean, before)[0] == "pass"
    assert evaluate(trial, {}, before)[0] == "ask"
    for field in ("sha256","candidate","frame"):
        mixed = {**clean, "seed":{**clean["seed"],field:"wrong"}}
        assert evaluate(trial, mixed, before)[0] == "ask"
    trial["observed"]["second"] = False
    assert evaluate(trial, clean, before)[0] == "ask"


def test_bad_visual_inference_stops_before_play(tmp_path, monkeypatch):
    import asyncio
    from evals.aelia.lantern import run as lantern

    async def wrong_color(raw, mime, prompt, *, stage, schema):
        return {"color": "red"}, {}

    monkeypatch.setattr(lantern, "local_vision", wrong_color)
    from types import SimpleNamespace
    page = tmp_path / "index.html"
    page.write_bytes(b"game")
    args = SimpleNamespace(sha256=lantern.digest(page.read_bytes()))
    with pytest.raises(RuntimeError, match="image check"):
        asyncio.run(lantern.review(tmp_path, args, {}))
    assert list(tmp_path.iterdir()) == [page]


def test_dsh_pause_resume_rechecks_window_and_digest(tmp_path, monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from agent import desktop_trial as game

    class Desktop:
        window = {"windowId": 42}
        context = SimpleNamespace(cancellation_view=None)
        ax = "Start"
        actions = []

        async def execute(self, name, args, workspace):
            if name == "desktop.observe":
                from io import BytesIO
                from PIL import Image
                buffer = BytesIO()
                Image.new("RGB",(4,4),(len(self.actions),0,0)).save(buffer,"PNG")
                self.frame = buffer.getvalue()
                self.digest = game.digest(self.frame)
                (workspace / args["path"]).write_bytes(self.frame)
            else:
                assert args["observation"] == self.digest
                self.actions.append(name)

    desktop = Desktop()
    stages = iter(game.MILESTONES)

    async def predict(raw, mime, prompt, *, schema, stage):
        if schema["title"] == "Economy":
            return dict(confirmed=True, observation="transaction",before=10,after=7,price=3,credited_interest=1), {}
        if schema["title"] == "Evidence":
            return {"confirmed": True, "observation": "confirmed"}, {}
        return dict(summary="use current page", milestone=next(stages), action="click",
                    x=300, y=200, lines=0, text=""), {}

    async def instant(delay):
        pass

    monkeypatch.setattr(game.asyncio, "sleep", instant)
    monkeypatch.setattr(game, "local_vision", predict)
    first = asyncio.run(game.explore(desktop, tmp_path, tmp_path, "original", pause_after=2))
    assert len(desktop.actions) == 2 and first["interruptions"]
    with pytest.raises(ValueError, match="Candidate changed"):
        asyncio.run(game.explore(desktop, tmp_path, tmp_path, "different"))
    result = asyncio.run(game.explore(desktop, tmp_path, tmp_path, "original"))
    assert result["complete"] and len(desktop.actions) == 6
    assert len(result["evidence"]) == 7
    (tmp_path / result["steps"][0]["image"]).write_bytes(b"other")
    with pytest.raises(ValueError, match="digest"):
        game.load_trial(tmp_path/"trial.json","original")


@pytest.mark.parametrize("case", ["resume", "takeover", "frame-error", "wrong-target", "victory",
                                 "intermediate", "no-battle", "unknown", "stopped", "same-frame", "foreign-end", "wrong-seed"])
def test_freefall_comparison(tmp_path, monkeypatch, case):
    import asyncio
    import json
    from agent import freefall_trial as ff

    folder = tmp_path/"freefall"
    folder.mkdir()
    calls, tasks = [], []
    lost = case == "resume"
    page, seq = "start", 0
    live_polls = 0
    replay = False

    async def call(name, args):
        nonlocal lost, page, seq, live_polls, replay
        calls.append(name)
        if name == "freefall_observe":
            mode = tasks[-1]["title"] if tasks else "dry-run"
            if page == "battle" and case == "frame-error" and calls.count("freefall_stop") == 0:
                raise OSError("frame")
            if page == "battle" and case == "takeover":
                (tmp_path/"STOP").touch()
            if not replay:
                seq += 1
            replay = not replay
            return json.dumps(dict(tasks=tasks, mode=mode, seq=seq, image=page))
        if name == "freefall_run_task":
            if args["mode"] == "background":
                if len(tasks) == 1:
                    assert "只开局一次" in args["text"]
                else:
                    assert "继续当前这局" in args["text"] and "只开局一次" not in args["text"]
                    assert "上段停在战后结算" in args["text"]
            tasks.append(dict(task_id=len(tasks)+1, title=args["mode"], state="active", notes=[]))
        if name == "freefall_task_status":
            assert args == {"id":len(tasks)}
            if lost:
                lost = False
                raise ConnectionError("disconnect")
            if tasks[-1]["title"] == "dry-run":
                tasks[-1]["state"] = "done"
            elif tasks[-1]["state"] == "active":
                live_polls += 1
                if case == "stopped":
                    tasks[-1]["state"] = "stopped"
                elif live_polls <= 3:
                    page = "battle" if case != "no-battle" else "start"
                else:
                    tasks[-1]["state"] = "done"
                    page = "end"
                    if case == "same-frame" or (case == "intermediate" and len(tasks) == 2):
                        page = "continue"
        if name == "freefall_stop":
            tasks[-1]["state"] = "stopped"
        return json.dumps(tasks[-1])

    async def instant(delay):
        pass

    async def predict(raw, mime, prompt, *, schema, stage):
        if "digits" in schema["properties"]:
            return {"digits": "wrong" if case == "wrong-target" or (case == "foreign-end" and raw == b"end") else "00000000"}, {}
        assert "灯灭" not in prompt and "重开" not in prompt
        if raw == b"battle":
            return dict(scene="战斗",seed="999" if case=="wrong-seed" else "123",title="",button="",detail="手牌"), {}
        if raw == b"continue":
            return dict(scene="结算",title="战斗胜利",button="继续前行"), {}
        if raw == b"end" and case != "unknown":
            if case == "victory":
                return dict(scene="结算",title="焚卷已熄",button="再开一局"), {}
            return dict(scene="结算",title="灯灭",button="回到灯前重开"), {}
        return dict(scene="未知",title="",button="",seed=""), {}

    monkeypatch.setattr(ff.asyncio,"sleep",instant)
    monkeypatch.setattr(ff,"_image",lambda b:(json.loads(b)["image"].encode(),"image/png"))
    monkeypatch.setattr(ff,"_text",str)
    monkeypatch.setattr(ff,"local_vision",predict)
    monkeypatch.setattr("agent.desktop_trial.local_vision",predict)

    def run():
        return asyncio.run(ff.compare(call,folder,"0"*64,live=True))

    if case == "wrong-target":
        with pytest.raises(PermissionError, match="marker"):
            run()
        assert not tasks
    elif case == "foreign-end":
        with pytest.raises(PermissionError, match="marker"):
            run()
        assert json.loads((folder/"session.json").read_text())["verdict"] == "incomplete"
    elif case == "resume":
        with pytest.raises(ConnectionError):
            run()
        with pytest.raises(RuntimeError,match="stopped"):
            run()
        assert len(tasks) == 1
    elif case in ("takeover","frame-error","stopped"):
        with pytest.raises({"takeover": InterruptedError,"frame-error":OSError,"stopped":RuntimeError}[case]):
            run()
        last = json.loads((folder/"session.json").read_text())["tasks"][-1]
        assert last["state"] == "stopped"
        assert calls.count("freefall_stop") == int(case!="stopped")
        assert last["post"][0] < last["post"][1]
        assert len(tasks) == 2
    else:
        result = run()
        assert len(tasks) == (3 if case in ("intermediate","same-frame") else 2)
        assert result["verdict"] == ("incomplete" if case in ("no-battle","unknown","same-frame","wrong-seed") else "full_game")
        if result["verdict"] == "full_game":
            assert result["result"] == ("victory" if case=="victory" else "defeat")
            assert run()["battle"] == result["battle"]
            assert len(tasks) == len(result["tasks"])
        assert len({f["seq"] for f in result["observations"]}) == len(result["observations"])


def test_economy_requires_observed_balance_and_positive_credit():
    from agent.desktop_trial import Economy, validate_amounts
    values = Economy(confirmed=True, observation="预测", before=20, after=19, price=10, credited_interest=0)
    assert not validate_amounts("purchase", values)
    assert not validate_amounts("interest", values)


def test_trial_chrome_pid_persisted_and_profile_checked(tmp_path, monkeypatch):
    import asyncio
    import os
    from types import SimpleNamespace
    from agent.desktop_trial import trial_browser

    calls = []
    profile = tmp_path.resolve() / "profile"

    async def ps_output():
        return f"Chrome --user-data-dir={profile} --app=test".encode(), None

    async def launch(*cmd, **kwargs):
        calls.append(cmd)
        if cmd[0] == "/bin/ps":
            return SimpleNamespace(communicate=ps_output, returncode=0)
        return SimpleNamespace(pid=402)

    def browser():
        return asyncio.run(trial_browser(tmp_path, tmp_path/"page.html", "candidate", attach=False))

    monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)
    monkeypatch.setattr(os, "kill", lambda pid, signal: None)
    assert browser() == (402, None)
    pid, reopen = browser()
    assert pid == 402 and reopen is not None and len(calls) == 2
    assert calls[-1][0] == "/bin/ps"
    profile = tmp_path / "daily"
    with pytest.raises(PermissionError, match="PROFILE_MISMATCH"):
        browser()
    assert len(calls) == 3


@pytest.mark.parametrize("case", ["select_window","verify_marker"])
def test_trial_keeps_sanitized_startup_failure_before_input(tmp_path, monkeypatch, case):
    import asyncio
    import json
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    from agent import desktop_trial as game

    async def browser(*args, **kwargs):
        return 402, None

    async def execute(name, args, workspace):
        assert name == "desktop.observe"
        workspace.write_bytes(args["path"], b"frame")

    @asynccontextmanager
    async def session(*args, **kwargs):
        assert kwargs["pid"] == 402
        if case == "select_window":
            raise ExceptionGroup("stdio", [RuntimeError("AMBIGUOUS_APP /private/location")])
        yield SimpleNamespace(window={"windowId":"test"},execute=execute,frame=b"frame",digest=game.digest(b"frame"))

    async def wrong_marker(*args, **kwargs):
        return {"digits":"bad"}, {}

    monkeypatch.setattr(game, "trial_browser", browser)
    monkeypatch.setattr(game, "local_vision", wrong_marker)
    monkeypatch.setattr("agent.desktop.desktop_session", session)
    with pytest.raises(ExceptionGroup if case == "select_window" else PermissionError):
        asyncio.run(game.play_candidate(b"test", tmp_path))
    path, = tmp_path.glob("startup-*.json")
    journal = json.loads(path.read_text())
    assert journal["stage"] == case and journal["pid"] == 402
    assert "/private/location" not in path.read_text()
    if case == "select_window":
        assert journal["code"] == "AMBIGUOUS_APP" and "image" not in journal
    else:
        assert journal["code"] == "TRIAL_MARKER_MISMATCH"
        assert (tmp_path/journal["image"]).read_bytes() == b"frame"
    assert not (tmp_path/"trial.json").exists()


def test_freefall_unconnected_client_stops_before_capture(tmp_path,monkeypatch):
    import asyncio
    from agent.freefall_trial import run_freefall

    class Bridge:
        def write(self, command):
            assert command == b'{"op":"tasks"}\n'

        async def drain(self):
            pass

        async def readline(self):
            return b'{"offline":true}\n'

        def close(self):
            pass

        async def wait_closed(self):
            pass

    async def connection(path, *, limit):
        assert path.name == "control-18765.sock"
        return Bridge(), Bridge()

    monkeypatch.setenv("FREEFALL_PORT","18765")
    monkeypatch.setattr(asyncio,"open_unix_connection",connection)
    with pytest.raises(RuntimeError, match="FREEFALL_CLIENT_OFFLINE"):
        asyncio.run(run_freefall(tmp_path,"a"*64,False))
    assert not list(tmp_path.iterdir())


def test_freefall_disconnect_during_observation_never_uses_desktop(monkeypatch):
    import asyncio
    from scripts.freefall_mcp import AppBridge
    from unittest.mock import AsyncMock, Mock

    reader = AsyncMock()
    reader.readline.side_effect = [b'{"value":[]}',b'{"offline":true}']
    writer = Mock(drain=AsyncMock(),wait_closed=AsyncMock())
    monkeypatch.setenv("FREEFALL_PORT","18765")
    monkeypatch.setattr(asyncio,"open_unix_connection",AsyncMock(return_value=(reader,writer)))

    async def interrupted():
        bridge = AppBridge()
        assert await bridge.call("tasks") == []
        with pytest.raises(RuntimeError,match="FREEFALL_CLIENT_OFFLINE"):
            await bridge.call("observe")
        assert writer.close.call_count == 2

    asyncio.run(interrupted())


def test_no_repeat_click_on_unchanged_screen(monkeypatch,tmp_path):
    import asyncio
    from io import BytesIO
    from PIL import Image
    from types import SimpleNamespace
    from agent import desktop_trial as play

    image = BytesIO()
    Image.new("RGB",(1280,800)).save(image,"PNG")
    actions = []
    targets = iter(["","","e42"])

    class Window:
        window = {"windowId":1}
        context = SimpleNamespace(cancellation_view=None)
        ax = "e42: test button"
        frame = image.getvalue()
        digest = play.digest(frame)

        async def execute(self,name,args,workspace):
            if name != "desktop.observe":
                actions.append(args)

    async def choose(raw,mime,prompt,**kwargs):
        assert "1280" in prompt and "800" in prompt
        return dict(action="click",x=765,y=615,text=next(targets),summary="test",milestone="none",lines=0),{}

    async def instant(_):
        pass

    monkeypatch.setattr(play,"local_vision",choose)
    monkeypatch.setattr(play.asyncio,"sleep",instant)
    trial = asyncio.run(play.explore(Window(),tmp_path,tmp_path,"sha",budget=3))
    assert actions == [{"observation":Window.digest,"x":765,"y":615},
                       {"observation":Window.digest,"element_id":"e42"}]
    assert trial["steps"][0]["frame_changed"] is False
    assert "different target" in trial["steps"][1]["result"]


def test_stale_freefall_socket_does_not_claim_live_session(monkeypatch):
    from scripts import mini_freefall_run as run
    from unittest.mock import AsyncMock

    query = AsyncMock(side_effect=[ConnectionRefusedError(), {"offline":True}])
    monkeypatch.setattr(run,"rpc",query)
    assert not run.listening()
    assert run.listening()
    assert [args.args for args in query.await_args_list] == [("tasks",),("tasks",)]


@pytest.mark.parametrize("missing", ["Screen Recording","Accessibility","Post events","Listen to input",None])
def test_freefall_client_shell_checks_doctor_before_connect(tmp_path, missing):
    import os
    from pathlib import Path
    import subprocess

    binary = tmp_path/"v2 build/app/build/freefall-client"
    binary.parent.mkdir(parents=True)
    report = "".join(("MISS " if label==missing else "ok   ")+label+"\n"
                     for label in ["Screen Recording","Accessibility","Post events","Listen to input"])
    binary.write_text("""#!/bin/bash
echo "$PPID $*" >> "$ROOT/calls"
if [ "$1" = doctor ]; then
cat <<'OUT'
"""+report+"""MISS Microphone  (not asked yet)
OUT
fi
""")
    binary.chmod(0o755)
    pgrep = tmp_path/"pgrep"
    pgrep.write_text("#!/bin/bash\necho 102\n")
    pgrep.chmod(0o755)
    env = dict(os.environ,ROOT=str(tmp_path),FREEFALL_ROOT=str(binary.parents[2]),FREEFALL_PORT="18765",
               TSAGENT_QWEN_PORT="18084",PATH=str(tmp_path)+os.pathsep+os.environ["PATH"])
    script = Path(__file__).resolve().parents[1]/"scripts/mini_freefall.sh"
    result = subprocess.run(["bash",script,"client"],env=env,cwd=tmp_path)
    calls = (tmp_path/"calls").read_text().splitlines()
    assert calls[0].endswith(" doctor")
    assert int((tmp_path/"client.exit").read_text()) == result.returncode
    if missing:
        assert result.returncode == 3 and len(calls) == 1
        assert (tmp_path/"missing-permissions.txt").read_text().strip() == missing
    else:
        assert result.returncode == 0 and len(calls) == 2
        assert calls[0].split()[0] == calls[1].split()[0]
        assert calls[1].endswith("connect --brain ws://127.0.0.1:18765 --target-app AeliaTrial --capture app --mode background")
        assert int((tmp_path/"client.pid").read_text()) > 0


@pytest.mark.parametrize("case",["pass","play-error","permissions","no-frame","corrupt","offline"])
def test_supervisor_releases_owned_processes(tmp_path,monkeypatch,case):
    import base64
    from io import BytesIO
    import json
    from PIL import Image
    from scripts import mini_freefall_run as run, freefall_mcp
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    monkeypatch.setenv("SHA","test")
    monkeypatch.setenv("ROOT",str(tmp_path))
    monkeypatch.setenv("FREEFALL_PORT","18765")
    monkeypatch.setenv("TSAGENT_QWEN_PORT","18084")
    monkeypatch.setenv("FREEFALL_ROOT",str(tmp_path/"v2 build"))
    monkeypatch.setattr(run.subprocess,"run",lambda *a,**k:SimpleNamespace(returncode=1))
    def detected_window(_):
        if case=="permissions":
            (tmp_path/"missing-permissions.txt").write_text("Screen Recording\n")
            (tmp_path/"client.exit").write_text("3")
        else:
            (tmp_path/"client.pid").write_text("999")
        return "102"

    monkeypatch.setattr(run.subprocess,"getoutput",detected_window)
    query = AsyncMock(side_effect=[FileNotFoundError(),{"offline":True},{"value":[]}])
    monkeypatch.setattr(run,"rpc",query)
    buffer = BytesIO()
    Image.new("RGB",(40,20),"green").save(buffer,"JPEG")
    jpeg = b"not a frame" if case=="corrupt" else buffer.getvalue()
    reply = {"value":{"jpeg":base64.b64encode(jpeg).decode(),"seq":25,"mode":"background","tasks":[]}}
    if case=="no-frame":
        reply = {"error":"no screen frame"}
    if case=="offline":
        reply = {"offline":True}
    observe = AsyncMock(return_value=reply)
    monkeypatch.setattr(freefall_mcp,"rpc",observe)
    stopped, launched = [], []

    class Proc:
        def __init__(self,args,**kwargs):
            launched.append(args)
            self.pid = 100+len(launched)
            self.returncode = int(case=="play-error") if self.pid == 103 else None
            if self.pid == 103:
                assert (tmp_path/"first-frame.jpg").read_bytes() == jpeg

        def poll(self):
            return self.returncode

        def terminate(self):
            stopped.append(self.pid)

        def wait(self,timeout):
            return 0

    monkeypatch.setattr(run.subprocess,"Popen",Proc)
    if case=="pass":
        (tmp_path/"outcome.json").write_text('{"verdict":"full_game"}')
        run.supervise(tmp_path)
    else:
        with pytest.raises((OSError,RuntimeError)):
            run.supervise(tmp_path)
        failure = json.loads((tmp_path/"failure.json").read_text())
        assert failure["stage"] == {"permissions":"await_client","play-error":"play"}.get(case,"first_frame")
        if case=="no-frame":
            assert failure["message"] == "no screen frame"
    assert stopped == [102,101]
    assert [args[-1] for args in launched[:2]] == ["serve","window"]
    journal = json.loads((tmp_path/"startup-supervisor.json").read_text())
    assert "client" not in journal["children"]
    if case=="permissions":
        assert journal["missing"] == ["Screen Recording"]
        observe.assert_not_awaited()
    else:
        assert journal["client_pid"] == 999
        observe.assert_awaited_once_with("observe")
    if case in ("pass","play-error"):
        assert launched[-1][-3:] == ["--engine","freefall","--live"]
        assert journal["first_frame"]["size"] == [40,20]
    else:
        assert len(launched) == 2
    assert json.loads((tmp_path/"supervisor.json").read_text())["stage"] == ("full_game" if case=="pass" else "failed")
