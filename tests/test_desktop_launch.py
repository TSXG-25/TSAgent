"""Finder launches start without shell profiles. Never use a real SSH host here."""

import os
from pathlib import Path
import subprocess
import signal
import sys
import time

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("launcher", ["TSAgent-Local.command", "TSAgent-Mini.command"])
def test_launcher_uses_nvm_and_refuses_interactive_auth(tmp_path, launcher):
    nvm = tmp_path / ".nvm"
    node = nvm / "versions/node/v22.20.0/bin"
    node.mkdir(parents=True)
    (nvm / "nvm.sh").write_text('nvm() { echo "$NVM_DIR/versions/node/v22.20.0/bin/node"; }\n')
    for program in ("node", "codex", "curl"):
        (node / program).symlink_to("/usr/bin/false")
    ssh = node / "ssh"
    ssh.write_text("""#!/bin/bash
echo "$*" > "$HOME/ssh-options"
echo 'Permission denied (publickey)' >&2
exit 255
""")
    ssh.chmod(0o755)
    (tmp_path / "scripts").symlink_to(ROOT / "scripts")
    (tmp_path / "apps/desktop").mkdir(parents=True)
    (tmp_path / ".venv/bin").mkdir(parents=True)
    (tmp_path / ".venv/bin/python").symlink_to("/usr/bin/false")
    (tmp_path / launcher).write_bytes((ROOT / launcher).read_bytes())
    result = subprocess.run(
        ["/bin/bash", "--noprofile", "--norc", launcher, "--check"], cwd=tmp_path,
        env={"HOME": str(tmp_path), "PATH": os.defpath, "TSAGENT_MINI_SSH_HOST": "test.invalid"},
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5,
    )
    assert result.returncode == 255, result.stderr
    options = (tmp_path / "ssh-options").read_text()
    assert "BatchMode=yes" in options and "ConnectTimeout=12" in options
    assert "StrictHostKeyChecking=yes" in options and "ExitOnForwardFailure=yes" in options
    assert "Permission denied" in result.stderr and "ssh-add" in result.stderr


def wait_for(condition):
    for _ in range(200):
        if condition():
            return
        time.sleep(0.05)
    pytest.fail(f"Timed out waiting for {condition}")


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.fixture
def desktop(tmp_path):
    # Use real Unix sockets and a detached master, but no network or Tauri.
    home = tmp_path.resolve()
    node = home / "bin"
    node.mkdir()
    (home / "scripts").symlink_to(ROOT / "scripts")
    tauri = home / "apps/desktop/node_modules/.bin/tauri"
    tauri.parent.mkdir(parents=True)
    (home / ".venv/bin").mkdir(parents=True)
    (home / ".venv/bin/python").symlink_to(sys.executable)
    (home / "agent/service").mkdir(parents=True)
    (home / "agent/service/local_sidecar.py").write_text(
        """print('{"ok":true,"result":{"status":"ok","service":"ready"}}')"""
    )
    for cmd in ("node", "cargo", "codex"):
        (node / cmd).symlink_to("/usr/bin/true")
    (node / "nc").symlink_to("/usr/bin/false")

    def script(path, body, interpreter="/bin/bash"):
        path.write_text(f"#!{interpreter}\n" + body)
        path.chmod(0o755)

    script(tauri, 'touch "$HOME/ready"\nwhile [[ ! -e "$HOME/quit" ]]; do /bin/sleep 0.05; done\n')
    script(node / "sleep", 'echo "$PPID $1" >> "$HOME/delays"\nexec /bin/sleep 0.1\n')
    script(node / "curl", """[[ -e "$HOME/master" || -e "$HOME/external" ]] || exit 1
echo '{"data":[{"id":"sc117-qwen4-35b"}]}'
""")
    script(node / "ssh", r"""
import os, signal, socket, sys
from pathlib import Path
home = Path.home()
argv = sys.argv
control = Path(argv[argv.index("-S")+1])
master = home / "master"
with (home / "calls").open("a") as log:
    print(*argv[1:], file=log)
if "-O" in argv:
    pid = int(master.read_text())
    try:
        os.kill(pid, signal.SIGTERM if "exit" in argv else 0)
    except ProcessLookupError:
        sys.exit(255)
    sys.exit(0)
endpoint = argv[argv.index("-L")+1].split(":")[0]
(home / "tmp").write_text(str(control.parent))
sockets = []
for name in [str(control)] + ([endpoint] if endpoint.startswith("/") else []):
    sock = socket.socket(socket.AF_UNIX)
    sock.bind(name)
    sockets.append(sock)
# Failed sign-ins leave both sockets behind as well.
if (home / "fail").exists():
    sys.exit(255)
pid = os.fork()
if pid:
    master.write_text(str(pid))
    sys.exit(0)
os.setsid()
for fd in (0, 1, 2):
    os.dup2(os.open(os.devnull, os.O_RDWR), fd)
signal.pause()
""", sys.executable)

    procs = []

    def launch(mode, *args):
        name = f"TSAgent-{mode}.command"
        (home / name).write_bytes((ROOT / name).read_bytes())
        proc = subprocess.Popen(
            ["/bin/bash", name, *args], cwd=home, stdin=subprocess.DEVNULL,
            env={"HOME": str(home), "PATH": os.defpath, "NVM_BIN": str(node),
                 "TSAGENT_MINI_SSH_HOST": "test.invalid"},
        )
        procs.append(proc)
        return proc

    yield launch
    (home / "quit").touch()
    for proc in procs:
        proc.wait(timeout=6)
    if (home / "master").exists():
        pid = int((home / "master").read_text())
        if alive(pid):
            os.kill(pid, signal.SIGKILL)


@pytest.mark.parametrize("mode", ["Mini", "Local"])
def test_watch_reconnects_and_stops_with_launcher(tmp_path, desktop, mode):
    proc = desktop(mode)
    delays = tmp_path / "delays"
    master = tmp_path / "master"
    wait_for(lambda: (tmp_path / "ready").exists() and delays.exists() and delays.read_text())
    watcher = int(delays.read_text().split()[0])
    tmp = Path((tmp_path / "tmp").read_text())
    original = master.read_text()
    (tmp_path / "fail").touch()
    os.kill(int(original), signal.SIGKILL)
    wait_for(lambda: not alive(int(original)))
    if mode == "Mini":
        assert (tmp / "rpc").is_socket()
    wait_for(lambda: delays.read_text().count(" 10\n") >= 2)
    (tmp_path / "fail").unlink()
    wait_for(lambda: master.read_text() and master.read_text() != original)
    new = int(master.read_text())
    assert alive(new)
    assert (tmp / "control").is_socket()
    if mode == "Mini":
        assert (tmp / "rpc").is_socket()
    steps = [int(line.split()[1]) for line in delays.read_text().splitlines()]
    i = steps.index(2)
    assert steps[i:i+4] == [2, 5, 10, 10]
    calls = (tmp_path / "calls").read_text()
    assert "ConnectTimeout=10" in calls and "ServerAliveInterval=15" in calls
    if mode == "Mini":
        (tmp_path / "quit").touch()
        assert proc.wait(timeout=5) == 0
    else:
        proc.terminate()
        assert proc.wait(timeout=5) == 143
    wait_for(lambda: not alive(new))
    assert not alive(watcher)
    assert not tmp.exists()


@pytest.mark.parametrize("mode", ["Local", "Mini"])
def test_check_skips_watcher(tmp_path, desktop, mode):
    proc = desktop(mode, "--check")
    assert proc.wait(timeout=20) == 0
    assert not (tmp_path / "delays").exists()
    assert "-O check" not in (tmp_path / "calls").read_text()
    assert not Path((tmp_path / "tmp").read_text()).exists()


def test_local_does_not_manage_an_external_tunnel(tmp_path, desktop):
    (tmp_path / "external").touch()
    proc = desktop("Local")
    wait_for(lambda: (tmp_path / "ready").exists())
    (tmp_path / "quit").touch()
    assert proc.wait(timeout=5) == 0
    assert not (tmp_path / "calls").exists()
    assert not (tmp_path / "delays").exists()


def test_exit_during_backoff_stops_retries(tmp_path, desktop):
    proc = desktop("Mini")
    delays = tmp_path / "delays"
    wait_for(lambda: (tmp_path / "ready").exists() and delays.exists() and delays.read_text())
    watcher = int(delays.read_text().split()[0])
    tmp = Path((tmp_path / "tmp").read_text())
    (tmp_path / "fail").touch()
    os.kill(int((tmp_path / "master").read_text()), signal.SIGKILL)
    wait_for(lambda: " 5\n" in delays.read_text())
    proc.send_signal(signal.SIGINT)
    assert proc.wait(timeout=5) == 130
    assert not alive(watcher)
    assert not tmp.exists()
