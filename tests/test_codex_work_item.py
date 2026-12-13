"""Offline Codex executor contract with real Git worktrees and a JSONL program."""

import asyncio
import io
import os
import shlex
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from agent.runtime_store import SqliteRuntimeStore
from agent.service.local_sidecar.dispatcher import SidecarDispatcher
from tests.test_work_items import TENANT, USER, rpc, service_at


def git(root, *args):
    return subprocess.run(
        ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@localhost", *args],
        cwd=root, check=True, capture_output=True, text=True,
    ).stdout.strip()


@pytest.fixture
def project(tmp_path, monkeypatch):
    repo = tmp_path / "project"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "app.txt").write_text("v1\n")
    (repo / ".gitignore").write_text(".agent-scratch\n.tsagent/\n")
    (repo / "tests").mkdir()
    (repo / "tests" / "verify.py").write_text(
        "import os\n"
        "from pathlib import Path\n"
        "assert not Path('.agent-scratch').exists(), 'edit-only file reached verifier'\n"
        "assert Path(os.environ['TSAGENT_RUNTIME_DB']).parent.parent == Path.cwd()\n"
        "assert os.environ['OPENAI_API_KEY'] == ''\n"
        "value = Path('app.txt').read_text().strip()\n"
        "assert value in {'v2', 'v4'}, f'bad candidate: {value}'\n"
        "print(f'checked {value}')\n"
    )
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "baseline")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    codex = bin_dir / "codex"
    codex.write_text(f"#!{sys.executable}\n" + r"""
import json
import os
from pathlib import Path
import sys
import time
import tomllib

def emit(**event):
    print(json.dumps(event), flush=True)

assert 'exec' in sys.argv and '--json' in sys.argv and 'workspace-write' in sys.argv
assert Path(sys.argv[sys.argv.index('--cd') + 1]) == Path.cwd()
settings = tomllib.loads(next(arg for arg in sys.argv if arg.startswith('shell_environment_policy.set=')))
shell_env = settings['shell_environment_policy']['set']
assert shell_env['OPENAI_API_KEY'] == ''
assert shell_env['OLLAMA_BASE_URL'] == 'http://127.0.0.1:1/v1'
assert Path(shell_env['TSAGENT_RUNTIME_DB']).parent == Path(shell_env['TMPDIR'])
assert Path(shell_env['TMPDIR']).parent == Path.cwd().parent
prompt = sys.stdin.read()
emit(type='thread.started', thread_id='offline-thread')
if 'wait for cancellation' in prompt:
    marker = Path(os.environ['FIXTURE_CODEX_PID'])
    staging = marker.with_suffix('.tmp')
    staging.write_text(str(os.getpid()))
    staging.replace(marker)
    time.sleep(90)
if 'outside scope' in prompt:
    Path('outside.txt').write_text('outside\n')
elif 'missing receipt' in prompt:
    Path('app.txt').write_text('v2\n')
    sys.exit(0)
else:
    old = Path('app.txt').read_text().strip()
    if 'produce v2' in prompt:
        assert old == 'v1', old
        value = 'v2'
    elif 'produce v3' in prompt:
        assert old == 'v2', old
        value = 'v3'
    else:
        assert old == 'v2', old
        value = 'v4'
    Path('app.txt').write_text(value + '\n')
    Path('tests/test_extra.py').write_text('# candidate change\n')
    Path('.agent-scratch').write_text('edit-only file')
emit(type='item.completed', item={'id': 'one', 'type': 'agent_message', 'text': 'done'})
emit(type='turn.completed')
""")
    codex.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("TSAGENT_ALLOW_LOCAL_EXECUTION", "1")
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-key-in-parent")
    monkeypatch.setenv("FIXTURE_CODEX_PID", str(tmp_path / "codex.pid"))
    return repo


async def confirm(dispatcher, item, goal, *, allowed_paths=("app.txt", "tests")):
    response = await rpc(
        dispatcher, "confirm_work_item", task_id=item["task_id"], workspace_id="project",
        goal=goal, allowed_paths=allowed_paths, verification_command="python tests/verify.py",
    )
    assert response["ok"], response
    return response["result"]


async def start(dispatcher, item, request_id):
    response = await rpc(dispatcher, "start_work_item", task_id=item["task_id"], request_id=request_id)
    assert response["ok"], response
    return response["result"]


async def stopped_run(dispatcher, handle):
    async def wait():
        while True:
            response = await rpc(
                dispatcher, "get_run", run_id=handle["run_id"], session_id=handle["session_id"],
            )
            assert response["ok"], response
            snapshot = response["result"]
            if snapshot["status"] in {"COMPLETED", "FAILED_TERMINAL", "CANCELLED", "TIMED_OUT"}:
                return snapshot
            await asyncio.sleep(0.02)
    return await asyncio.wait_for(wait(), timeout=15)


def test_exec_verifies_exact_candidate_and_continues_from_adopted_commit(tmp_path, project):
    async def scenario():
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            store.upsert_workspace(TENANT, "project", path=str(project))
            item = (await rpc(dispatcher, "create_work_item", original_text="Fix the fixture"))["result"]
            rejected = await rpc(dispatcher, "start_work_item", task_id=item["task_id"])
            assert rejected["error"]["code"] == "INVALID_REQUEST"
            assert store.list_work_item_runs(TENANT, item["task_id"]) == []
            approved = await confirm(dispatcher, item, "produce v2")
            baseline = git(project, "rev-parse", "HEAD")
            assert approved["baseline_commit"] == baseline
            assert store.session_workspace_id(TENANT, item["session_id"]) == "project"

            (project / "app.txt").write_text("user-main\n")
            git(project, "commit", "-qam", "user advanced the project after confirmation")
            (project / "app.txt").write_text("uncommitted user work\n")
            first = await start(dispatcher, item, "execute-v2")
            drafts = await rpc(
                dispatcher, "update_work_item", task_id=item["task_id"], goal="later draft", next_step="",
            )
            assert drafts["result"]["verification_command"] == ""
            assert (await start(dispatcher, item, "execute-v2"))["run_id"] == first["run_id"]
            snapshot = await stopped_run(dispatcher, first)
            assert snapshot["status"] == "COMPLETED", snapshot
            assert snapshot["request_text"] == "produce v2"
            assert snapshot["origin_planet"] == "mars"
            assert "checked v2" in snapshot["output"]["text"]
            records = store.list_work_item_verifications(TENANT, item["task_id"])
            v2, = records
            assert v2.base_commit == baseline and v2.exit_code == 0
            assert git(project, "show", f"{v2.candidate_commit}:app.txt") == "v2"
            assert git(project, "show", "-s", "--format=%an <%ae>", v2.candidate_commit) == "TSAgent <tsagent@localhost>"

            response = await rpc(
                dispatcher, "read_events", session_id=first["session_id"], run_id=first["run_id"],
                after_sequence=0, limit=100,
            )
            assert response["ok"], response
            events = response["result"]
            assert [event["payload"]["type"] for event in events if event["event_type"] == "codex_event"] == [
                "thread.started", "item.completed", "turn.completed", "process.exited",
            ]
            terminal = events[-1]["payload"]
            assert terminal["candidate_commit"] == v2.candidate_commit
            assert terminal["continuation"]["workspace_changes"]["verification_files"] == ["tests/test_extra.py"]
            assert "+v2" in terminal["continuation"]["workspace_changes"]["diff"]["app.txt"]

            adopted = await rpc(
                dispatcher, "adopt_work_item_version", task_id=item["task_id"], verification_run_id=v2.run_id,
            )
            assert adopted["result"]["adopted_verification_run_id"] == v2.run_id
            assert (await confirm(dispatcher, item, "produce v3"))["baseline_commit"] == baseline
            second = await start(dispatcher, item, "execute-v3")
            failed = await stopped_run(dispatcher, second)
            assert failed["status"] == "FAILED_TERMINAL"
            assert failed["failure_summary"]["code"] == "WORK_ITEM_VERIFICATION_FAILED"
            v3 = store.get_work_item_verification(TENANT, item["task_id"], second["run_id"])
            assert v3.base_commit == v2.candidate_commit and v3.exit_code != 0
            assert git(project, "show", f"{v3.candidate_commit}:app.txt") == "v3"
        finally:
            await dispatcher.close()
            store.close()

        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            await confirm(dispatcher, item, "produce v4")
            third = await start(dispatcher, item, "execute-v4")
            assert (await stopped_run(dispatcher, third))["status"] == "COMPLETED"
            v4 = store.get_work_item_verification(TENANT, item["task_id"], third["run_id"])
            assert v4.base_commit == v2.candidate_commit
            assert store.get_work_item(TENANT, USER, item["task_id"]).adopted_verification_run_id == v2.run_id
            assert git(project, "worktree", "list", "--porcelain").count("worktree ") == 1
            assert (project / "app.txt").read_text() == "uncommitted user work\n"
            assert not list((tmp_path / "work-item-attempts").iterdir())
        finally:
            await dispatcher.close()
            store.close()

    asyncio.run(scenario())


@pytest.mark.parametrize(("goal", "code"), [
    ("outside scope", "WORK_ITEM_SCOPE_VIOLATION"), ("missing receipt", "CODEX_FAILED"),
])
def test_unverified_exec_never_publishes_a_candidate(tmp_path, project, goal, code):
    async def scenario():
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            store.upsert_workspace(TENANT, "project", path=str(project))
            item = (await rpc(dispatcher, "create_work_item", original_text="Fix the fixture"))["result"]
            await confirm(dispatcher, item, goal)
            final = await stopped_run(dispatcher, await start(dispatcher, item, "reject"))
            assert final["status"] == "FAILED_TERMINAL", final
            assert final["failure_summary"]["code"] == code, final["failure_summary"]
            assert store.list_work_item_verifications(TENANT, item["task_id"]) == []
            assert not git(project, "branch", "--list", "item/*")
            assert not list((tmp_path / "work-item-attempts").iterdir())
        finally:
            await dispatcher.close()
            store.close()
    asyncio.run(scenario())


def test_cancel_stops_the_codex_process_and_removes_the_worktree(tmp_path, project):
    async def scenario():
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            store.upsert_workspace(TENANT, "project", path=str(project))
            item = (await rpc(dispatcher, "create_work_item", original_text="Fix the fixture"))["result"]
            await confirm(dispatcher, item, "wait for cancellation")
            run = await start(dispatcher, item, "cancel-attempt")

            async def started():
                path = tmp_path / "codex.pid"
                while not path.exists():
                    await asyncio.sleep(0.02)
                return int(path.read_text())

            pid = await asyncio.wait_for(started(), 10)
            response = await rpc(dispatcher, "cancel_run", run_id=run["run_id"], session_id=run["session_id"], requested_by=USER)
            assert response["ok"], response
            assert (await stopped_run(dispatcher, run))["status"] == "CANCELLED"
            with pytest.raises(ProcessLookupError):
                os.kill(pid, 0)
            assert store.list_work_item_verifications(TENANT, item["task_id"]) == []
            assert not list((tmp_path / "work-item-attempts").iterdir())
        finally:
            await dispatcher.close()
            store.close()
    asyncio.run(scenario())


def test_existing_work_item_store_adds_confirmation_fields(tmp_path):
    path = tmp_path / "runtime.sqlite"
    with SqliteRuntimeStore.open(path) as store:
        old = store.create_work_item(TENANT, USER, "old", "Already recorded")
    connection = sqlite3.connect(path)
    try:
        for name in ("baseline_commit", "repository_root", "allowed_paths_json", "verification_command"):
            connection.execute(f"ALTER TABLE work_items DROP COLUMN {name}")
        connection.commit()
    finally:
        connection.close()
    with SqliteRuntimeStore.open(path) as store:
        assert store.get_work_item(TENANT, USER, old.task_id) == old


def test_verification_reads_attempts_under_a_home_dotdir(tmp_path, project, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    base = home / ".tsagent"
    base.mkdir(parents=True)
    (project / "tests" / "test_candidate.py").write_text(
        "from pathlib import Path\n"
        "def test_candidate():\n"
        "    assert Path('app.txt').read_text().strip() == 'v2'\n"
    )
    git(project, "add", "tests/test_candidate.py")
    git(project, "commit", "-qm", "fixture for pytest collection")

    async def scenario():
        service, store = service_at(base)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            store.upsert_workspace(TENANT, "project", path=str(project))
            item = (await rpc(dispatcher, "create_work_item", original_text="Fix the fixture"))["result"]
            result = await rpc(
                dispatcher, "confirm_work_item", task_id=item["task_id"], workspace_id="project",
                goal="produce v2", allowed_paths=("app.txt", "tests"),
                verification_command="python -m pytest -q -p no:cacheprovider tests/test_candidate.py",
            )
            assert result["ok"], result
            final = await stopped_run(dispatcher, await start(dispatcher, item, "dotdir"))
            assert final["status"] == "COMPLETED", final["failure_summary"]
            assert "1 passed" in final["output"]["text"]
        finally:
            await dispatcher.close()
            store.close()
    asyncio.run(scenario())


def test_verification_gets_no_host_secrets_or_outbound_network(tmp_path, project, monkeypatch):
    from agent.sandbox import _check_seatbelt

    (project / ".env").write_text("SYNTHETIC_TEST_VALUE=fixture\n")
    monkeypatch.setenv("TSAGENT_SANDBOX_DOTFILES", "deny")
    (project / "tests" / "isolation.py").write_text(
        "import errno, os, socket, sys\n"
        "from pathlib import Path\n"
        "assert 'FIXTURE_HOST_TOKEN' not in os.environ, 'host secret reached the verifier'\n"
        "if '--seatbelt' in sys.argv:\n"
        "    try:\n"
        "        Path('.env').read_bytes()\n"
        "    except PermissionError:\n"
        "        pass\n"
        "    else:\n"
        "        raise AssertionError('candidate .env was readable')\n"
        "    probe = socket.socket()\n"
        "    probe.settimeout(2)\n"
        "    try:\n"
        "        probe.connect(('192.0.2.1', 9))\n"
        "    except OSError as error:\n"
        "        assert error.errno == errno.EPERM, error\n"
        "    else:\n"
        "        raise AssertionError('outbound connection allowed')\n"
        "print('isolated')\n"
    )
    git(project, "add", "-f", ".env")
    git(project, "add", ".")
    git(project, "commit", "-qm", "isolation probe")
    monkeypatch.setenv("FIXTURE_HOST_TOKEN", "host-secret")
    command = "python tests/isolation.py" + (" --seatbelt" if _check_seatbelt() else "")

    async def scenario():
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            store.upsert_workspace(TENANT, "project", path=str(project))
            item = (await rpc(dispatcher, "create_work_item", original_text="Fix the fixture"))["result"]
            response = await rpc(
                dispatcher, "confirm_work_item", task_id=item["task_id"], workspace_id="project",
                goal="produce v2", allowed_paths=("app.txt", "tests"), verification_command=command,
            )
            assert response["ok"], response
            final = await stopped_run(dispatcher, await start(dispatcher, item, "isolation"))
            assert final["status"] == "COMPLETED", final
            assert "isolated" in final["output"]["text"]
        finally:
            await dispatcher.close()
            store.close()
    asyncio.run(scenario())


@pytest.mark.parametrize(("goal", "limit", "code"), [
    ("wait for cancellation", "CODEX_TIMEOUT_SECONDS", "CODEX_TIMEOUT"),
    ("produce v2", "VERIFICATION_TIMEOUT_SECONDS", "VERIFICATION_TIMEOUT"),
])
def test_stalled_attempts_fail_and_release_the_run(tmp_path, project, monkeypatch, goal, limit, code):
    from agent.service import codex_work_item

    monkeypatch.setattr(codex_work_item, limit, 0.5)
    marker = tmp_path / "codex.pid"
    command = "python tests/verify.py"
    if code == "VERIFICATION_TIMEOUT":
        marker = tmp_path / "verifier.pids"
        command = f'sleep 30 & echo "$$ $!" > {shlex.quote(str(marker))}; wait'

    async def scenario():
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            store.upsert_workspace(TENANT, "project", path=str(project))
            item = (await rpc(dispatcher, "create_work_item", original_text="Fix the fixture"))["result"]
            response = await rpc(
                dispatcher, "confirm_work_item", task_id=item["task_id"], workspace_id="project",
                goal=goal, allowed_paths=("app.txt", "tests"), verification_command=command,
            )
            assert response["ok"], response
            final = await stopped_run(dispatcher, await start(dispatcher, item, "stall"))
            assert final["status"] == "FAILED_TERMINAL", final
            assert final["failure_summary"]["code"] == code, final["failure_summary"]
            assert store.list_work_item_verifications(TENANT, item["task_id"]) == []
            for pid in marker.read_text().split():
                with pytest.raises(ProcessLookupError):
                    os.kill(int(pid), 0)
            assert git(project, "worktree", "list", "--porcelain").count("worktree ") == 1
            assert not list((tmp_path / "work-item-attempts").iterdir())
        finally:
            await dispatcher.close()
            store.close()
    asyncio.run(scenario())
