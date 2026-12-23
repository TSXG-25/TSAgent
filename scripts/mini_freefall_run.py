"""Detached trial manager. The authorized shell starts the capture client separately."""
import asyncio
import base64
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time

from PIL import Image

from scripts.freefall_mcp import AppBridge, rpc


def listening():
    # A Unix socket path can survive its process. Send a valid read-only request.
    try:
        asyncio.run(rpc("tasks"))
    except (FileNotFoundError, ConnectionRefusedError):
        return False
    return True


def connected(root):
    if not (root/"client.pid").exists():
        return False
    reply = asyncio.run(rpc("tasks"))
    if reply.get("offline"):
        return False
    if reply.get("value") != []:
        raise RuntimeError("Expected one unused test client")
    return True


def first_frame(root):
    # observe waits for Freefall's first captured frame. A control connection
    # alone succeeds even when macOS has refused ScreenCaptureKit access.
    data = asyncio.run(AppBridge().call("observe"))
    if data["mode"] != "background" or data["tasks"]:
        raise RuntimeError("Expected idle background capture")
    raw = base64.b64decode(data["jpeg"], validate=True)
    with Image.open(BytesIO(raw), formats=["JPEG"]) as image:
        image.load()
        size = image.size
    (root/"first-frame.jpg").write_bytes(raw)
    return {"seq":data["seq"],"size":size,"sha256":hashlib.sha256(raw).hexdigest()}


def supervise(root):
    children = {}
    status = root/"supervisor.json"
    journal = {"pid":os.getpid(),"sha256":os.environ["SHA"],"children":{}}

    def record(stage):
        journal["stage"] = stage
        tmp = status.with_suffix(".tmp")
        tmp.write_text(json.dumps(journal))
        tmp.replace(status)

    def launch(role, args):
        record(role)
        with (root/(role+".log")).open("xb") as log:
            children[role] = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT)
        journal["children"][role] = children[role].pid
        record(role)
        return children[role]

    def check_processes():
        if (root/"client.exit").exists():
            if (root/"missing-permissions.txt").exists():
                journal["missing"] = (root/"missing-permissions.txt").read_text().splitlines()
                raise PermissionError("Client permissions missing in launch context")
            raise RuntimeError("Independent client exited; inspect client.log and doctor.log")
        for role, proc in children.items():
            if role != "play" and proc.poll() is not None:
                raise RuntimeError(f"{role} exited early; inspect {role}.log")

    def wait_for(condition, seconds=60):
        deadline = time.monotonic()+seconds
        while True:
            check_processes()
            if (root/"STOP").exists():
                raise InterruptedError("Stopped before the trial")
            if condition():
                return
            if time.monotonic() > deadline:
                raise TimeoutError("Trial component did not become ready")
            time.sleep(.5)

    result = "failed"
    record("preflight")
    try:
        if listening() or subprocess.run(["pgrep","-x","AeliaTrial"],stdout=subprocess.DEVNULL).returncode == 0:
            raise RuntimeError("Existing Freefall endpoint or test window; inspect before starting")
        shell = ["bash","scripts/mini_freefall.sh"]
        launch("serve", shell+["serve"])
        wait_for(listening)
        window = launch("window", shell+["window"])
        wait_for(lambda: str(window.pid) in subprocess.getoutput("pgrep -x AeliaTrial").splitlines())
        # The second shell need not inherit the first one's cwd or environment.
        env = {k:os.environ[k] for k in ("FREEFALL_ROOT","FREEFALL_PORT","TSAGENT_QWEN_PORT")}
        env["ROOT"] = str(root)
        command = shlex.join(["env", *(f"{k}={v}" for k,v in env.items()),
                              "bash",str(Path(__file__).with_name("mini_freefall.sh").resolve()),"client"])
        (root/"start-client.sh").write_text("exec "+command+"\n")
        record("await_client")
        if (root/"play-goal.json").exists():
            (root/"client-ready").touch()
        wait_for(lambda: connected(root), seconds=300)
        journal["client_pid"] = int((root/"client.pid").read_text())
        record("first_frame")
        journal["first_frame"] = first_frame(root)
        check_processes()
        if (root/"STOP").exists():
            raise InterruptedError("Stopped before the trial")
        driver = launch("play", [sys.executable,"-m","evals.aelia.lantern.run",str(root),
                                 "--sha256",os.environ["SHA"],"--engine","freefall","--live"])
        deadline = time.monotonic()+6000
        while driver.poll() is None:
            check_processes()
            if time.monotonic() > deadline:
                raise TimeoutError("Trial supervisor timeout")
            time.sleep(1)
        if driver.returncode:
            raise RuntimeError("Trial exited early; inspect play.log and freefall/session.json")
        result = json.loads((root/"outcome.json").read_text())["verdict"]
    finally:
        # Record before teardown, even if the game driver never started.
        error = sys.exception()
        if error is not None:
            journal["failure"] = {"stage":journal["stage"], "type":type(error).__name__, "message":str(error)}
            (root/"failure.json").write_text(json.dumps(journal["failure"]))
        (root/"startup-supervisor.json").write_text(json.dumps(journal))
        # Freefall 0.2.0's independent client exits on server disconnect.
        # Never signal a PID supplied by another shell.
        for proc in reversed(children.values()):
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
        record(result)


if __name__ == "__main__":
    root = Path(os.environ["ROOT"]).resolve()
    if sys.argv[1:] == ["--worker"]:
        supervise(root)
    else:
        if (root/"freefall").exists():
            raise RuntimeError("Use an empty trial directory; keep the old evidence")
        (root/"freefall/runs").mkdir(parents=True)
        (root/"freefall/data").mkdir()
        os.environ["ROOT"] = str(root)
        os.environ["PATH"] = str(Path(sys.executable).parent)+os.pathsep+os.environ["PATH"]
        with (root/"supervisor.log").open("xb") as out:
            proc = subprocess.Popen([sys.executable,"-m","scripts.mini_freefall_run","--worker"],
                                    start_new_session=True, stdin=subprocess.DEVNULL,
                                    stdout=out, stderr=subprocess.STDOUT)
        print("Started",proc.pid,"status:",root/"supervisor.json","stop: touch",root/"STOP")
