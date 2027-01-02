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

pytestmark = pytest.mark.usefixtures("codex_quota")


def git(root, *args):
    return subprocess.run(
        ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@localhost", *args],
        cwd=root, check=True, capture_output=True, text=True,
    ).stdout.strip()


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.delenv("TSAGENT_CODEX_MODEL", raising=False)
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
        "print('verification start', '-' * 40000)\n"
        "print(f'checked {value}')\n"
    )
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "baseline")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    codex = bin_dir / "codex"
    codex.write_text(f"#!{sys.executable}\n" + Path(__file__).with_name("codex_app_server_stub.py").read_text() + r"""
import json
import os
from pathlib import Path
import sys
import time
import tomllib

thread, turn = handshake()
prompt = turn['input'][0]['text']
if 'selected model' in prompt:
    assert thread['model'] == 'fixture-model'
    assert turn['effort'] == 'high'
    print('models_cache warning', file=sys.stderr)
    notify('error',message='model_not_found')
    notify('turn/failed',error={'message':'unknown model on this account'})
    sys.exit(1)
assert 'model' not in thread
assert turn['effort'] == 'max'
assert 'features.multi_agent=false' in sys.argv and 'features.multi_agent_v2=false' in sys.argv
assert 'features.default_mode_request_user_input=true' in sys.argv
settings = tomllib.loads(next(arg for arg in sys.argv if arg.startswith('shell_environment_policy.set=')))
shell_env = settings['shell_environment_policy']['set']
for key in ('OPENAI_API_KEY', 'LLM_API_KEY', 'P2_SECONDARY_API_KEY', 'DEEPSEEK_API_KEY', 'OGROUTER_API_KEY', 'TAVILY_API_KEY'):
    assert shell_env[key] == os.environ[key] == ''
mode = thread['sandbox']
assert thread['approvalPolicy'] == ('never' if mode == 'danger-full-access' else 'on-request')
if os.getenv('FIXTURE_OFFLINE'):
    assert mode == 'workspace-write' and 'sandbox_workspace_write.network_access=false' in sys.argv
    assert shell_env['OLLAMA_BASE_URL'] == 'http://127.0.0.1:1/v1'
    assert shell_env['HF_HUB_OFFLINE'] == '1'
    assert "当前执行沙箱默认断网" in prompt and "离线 Node 自动化测试" in prompt
else:
    assert mode == 'danger-full-access' and not any(arg.startswith('sandbox_workspace_write.') for arg in sys.argv)
    assert 'HF_HUB_OFFLINE' not in shell_env and 'TRANSFORMERS_OFFLINE' not in shell_env
    assert "当前执行沙箱默认断网" not in prompt
    assert all(word in prompt for word in ('联网', 'Playwright', 'git push', '.gitignore', '关闭'))
    checkout = str(Path(__file__).resolve().parents[1] / "project")
    assert checkout not in prompt
    assert all(checkout not in arg for arg in sys.argv)
    assert all(checkout not in value for value in shell_env.values())
assert Path(shell_env['TSAGENT_RUNTIME_DB']).parent == Path(shell_env['TMPDIR'])
assert Path(shell_env['TMPDIR']).parent == Path.cwd().parent
assert "Fix the fixture" not in prompt
if os.getenv("EXPECTED_CLARIFICATION"):
    assert os.environ["EXPECTED_CLARIFICATION"] in prompt
assert "允许修改的路径" in prompt and "交付后停止" in prompt
assert "隔离的 Git 工作树" in prompt and "下一步" in prompt
if "produce v4" in prompt:
    assert "核验失败的提交" in prompt
# before changes
if 'wait for cancellation' in prompt:
    Path('app.txt').write_text('in progress')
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
    if 'FIX-LAYOUT' in prompt:
        assert old == 'v2', old
        value = 'v4'
    elif 'produce v2' in prompt:
        assert old == 'v1', old
        value = 'v2'
    elif '核验失败的提交' in prompt:
        assert old == 'v3', old
        value = 'v4'
    elif 'produce v3' in prompt:
        assert old == 'v2', old
        value = 'v3'
    else:
        assert old == 'v2', old
        value = 'v4'
    Path('app.txt').write_text(value + '\n')
    Path('tests/test_extra.py').write_text('# candidate change\n')
    Path('.agent-scratch').write_text('edit-only file')
finish('在候选副本运行 cat app.txt，样例输出 v2')
""")
    codex.chmod(0o755)
    from agent.memory import long_term
    monkeypatch.setattr(long_term, "FACTS_DB_PATH", tmp_path / "facts.db")
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("TSAGENT_ALLOW_LOCAL_EXECUTION", "1")
    for key in ("OPENAI_API_KEY", "LLM_API_KEY", "P2_SECONDARY_API_KEY", "DEEPSEEK_API_KEY", "OGROUTER_API_KEY", "TAVILY_API_KEY"):
        monkeypatch.setenv(key, "synthetic-key-in-parent")
    monkeypatch.setenv("FIXTURE_CODEX_PID", str(tmp_path / "codex.pid"))
    return repo


async def confirm(dispatcher, item, goal, *, allowed_paths=("app.txt", "tests"),
                  verification_command="python tests/verify.py"):
    response = await rpc(
        dispatcher, "confirm_work_item", task_id=item["task_id"], workspace_id="project",
        goal=goal, allowed_paths=allowed_paths, verification_command=verification_command,
    )
    assert response["ok"], response
    return response["result"]


async def start(dispatcher, item, request_id, feedback_run_id=""):
    response = await rpc(dispatcher, "start_work_item", task_id=item["task_id"], request_id=request_id,
                         approved_model="codex", feedback_run_id=feedback_run_id)
    assert response["ok"], response
    return response["result"]


async def verification_log(dispatcher, snapshot):
    response = await rpc(
        dispatcher, "read_events", session_id=snapshot["session_id"], run_id=snapshot["run_id"],
        after_sequence=0, limit=100,
    )
    return response["result"][-1]["payload"]["continuation"]["observations"][0]["result"]["content"]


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


@pytest.mark.parametrize("external", [True, False])
async def test_codex_access_setting_controls_next_worker(tmp_path, project, monkeypatch, external):
    from agent.service import codex_work_item as executor

    # A wrapper is invisible in the worker's sys.argv. Check the actual launch.
    launches = []
    process = executor._process

    def capture(*args, **kwargs):
        if "app-server" in args:
            launches.append(args)
        return process(*args, **kwargs)

    monkeypatch.setattr(executor, "_process", capture)
    monkeypatch.setenv("PATH", f"{os.environ['PATH']}{os.pathsep}{project}/tools")
    service, store = service_at(tmp_path)
    dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
    try:
        initial = (await rpc(dispatcher, "get_settings", session_id="s"))["result"]
        assert initial["codex_external_access"] is True
        if not external:
            monkeypatch.setenv("FIXTURE_OFFLINE", "1")
            saved = await rpc(dispatcher, "update_settings", session_id="s", codex_external_access=False)
            assert saved["result"] == {**initial, "codex_external_access": False}
            await dispatcher.close()
            store.close()
            service, store = service_at(tmp_path)
            dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
            assert (await rpc(dispatcher, "get_settings", session_id="s"))["result"] == saved["result"]
        store.upsert_workspace(TENANT, "project", path=str(project))
        item = (await rpc(dispatcher, "create_work_item", original_text="Fix the fixture"))["result"]
        await confirm(dispatcher, item, f"produce v2 in {project}/app.txt", allowed_paths=(".",))
        final = await stopped_run(dispatcher, await start(dispatcher, item, "permissions"))
        assert final["status"] == "COMPLETED", final
        argv, = launches
        assert Path(argv[0]) == tmp_path / "bin" / "codex"
        assert (project / "app.txt").read_text() == "v2\n"
    finally:
        await dispatcher.close()
        store.close()


@pytest.mark.parametrize("blocked", ["", ".env", "private.key", "SKILL.md", "outside-link"])
async def test_project_scope_filters_candidate_and_saved_draft(tmp_path, project, monkeypatch, blocked):
    from agent.service import codex_work_item as executor

    async def worker(view, cancellation, attempt, root, scratch, progress, await_interaction):
        (root / "app.txt").write_text("v2")
        tests = root / "web/test"
        tests.mkdir(parents=True)
        (tests / "example.test.js").write_text("import 'node:test'")
        dependency = root / "web/node_modules/example"
        dependency.mkdir(parents=True)
        (dependency / "index.js").write_text("installed")
        if blocked == "outside-link":
            (tests / blocked).symlink_to(project / "app.txt")
        elif blocked:
            (tests / blocked).write_text("excluded")
        return "done"

    async def assign(view, cancellation, attempt, root, progress):
        return attempt

    monkeypatch.setattr(executor, "_managed_assignment", assign)
    monkeypatch.setattr(executor, "_codex", worker)
    service, store = service_at(tmp_path)
    dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
    try:
        store.upsert_workspace(TENANT, "project", path=str(project))
        item = (await rpc(dispatcher, "create_work_item", original_text="Add tests"))["result"]
        task = item["task_id"]
        managed = blocked == "SKILL.md"
        confirmed = await rpc(dispatcher, "confirm_work_item", task_id=task, workspace_id="project",
                              goal="Add tests", allowed_paths=["."], aelia_managed=managed,
                              verification_command="python tests/verify.py")
        assert confirmed["ok"]
        baseline = git(project, "rev-parse", "HEAD")
        started = await rpc(dispatcher, "start_work_item", task_id=task, approved_model="aelia" if managed else "codex")
        final = await stopped_run(dispatcher, started["result"])
        if blocked:
            assert final["failure_summary"]["code"] == "WORK_ITEM_SCOPE_VIOLATION"
            assert not git(project, "branch", "--list", "item/*")
            commit = "refs/tsagent/drafts/" + final["run_id"]
            assert (project / "app.txt").read_text().strip() == "v1"
        else:
            assert final["status"] == "COMPLETED"
            commit = store.get_work_item_verification(TENANT, task, final["run_id"]).candidate_commit
            assert (project / "app.txt").read_text().strip() == "v2"
        assert git(project, "diff", "--name-only", baseline, commit).splitlines() == ["app.txt", "web/test/example.test.js"]
    finally:
        await dispatcher.close()
        store.close()


@pytest.mark.parametrize("source", ["candidate", "receipt", "both"])
async def test_corrected_command_rechecks_same_commit_without_dispatch(tmp_path, project, monkeypatch, source):
    from agent.service import codex_work_item

    service, store = service_at(tmp_path)
    dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
    try:
        store.upsert_workspace(TENANT, "project", path=str(project))
        item = (await rpc(dispatcher, "create_work_item", original_text="Fix the fixture"))["result"]
        task = item["task_id"]
        bad_command = "python tests/typo.py"
        await confirm(dispatcher, item, "produce v2", verification_command=bad_command)
        first = await start(dispatcher, item, "wrong-command")
        assert (await stopped_run(dispatcher, first))["status"] == "FAILED_TERMINAL"
        run = first["run_id"]
        prior = store.get_work_item_verification(TENANT, task, run)
        assert prior.exit_code != 0 and prior.command == bad_command
        if source == "receipt":
            store._connection.execute("DELETE FROM work_item_progress WHERE run_id=?", (run,))
        elif source == "candidate":
            store._connection.execute("DELETE FROM work_item_verifications WHERE run_id=?", (run,))

        await rpc(dispatcher, "update_settings", session_id="s", codex_max_usage_pct=0)
        monkeypatch.setattr(codex_work_item, "_codex", lambda *args: pytest.fail("unexpected Codex dispatch"))
        command = "python tests/verify.py"
        args = dict(task_id=task, request_id="correct-command", approved_model="codex",
                    resume_run_id=run, verification_command=command)
        if source == "both":
            # Failure after the command update must roll back both it and Run creation.
            store._connection.execute("""CREATE TEMP TRIGGER reject_recheck BEFORE INSERT ON task_heads
                BEGIN SELECT RAISE(ABORT, 'injected reservation failure'); END""")
            rejected = await rpc(dispatcher, "start_work_item", **args)
            assert not rejected["ok"]
            assert store.get_work_item(TENANT, USER, task).verification_command == bad_command
            assert len(store.list_work_item_runs(TENANT, task)) == 1
            store._connection.execute("DROP TRIGGER reject_recheck")
        result = await rpc(dispatcher, "start_work_item", **args)
        assert result["ok"], result
        retried = result["result"]
        assert (await stopped_run(dispatcher, retried))["status"] == "COMPLETED"
        retry_id = retried["run_id"]
        assert (await rpc(dispatcher, "start_work_item", **args))["result"]["run_id"] == retry_id
        assert store.get_work_item(TENANT, USER, task).verification_command == command
        progress = store.work_item_progress(TENANT, task)[retry_id]
        assert progress["calls"] == progress["budget"] == 0
        receipt = store.get_work_item_verification(TENANT, task, retry_id)
        assert receipt.candidate_commit == prior.candidate_commit
        assert receipt.command == command and receipt.exit_code == 0
        if source != "candidate":
            assert store.get_work_item_verification(TENANT, task, run) == prior
        adopted = await rpc(dispatcher, "adopt_work_item_version", task_id=task, verification_run_id=retry_id)
        assert adopted["result"]["adopted_verification_run_id"] == retry_id
    finally:
        await dispatcher.close()
        store.close()


def test_quota_gate_uses_updated_limit_on_the_next_dispatch(tmp_path, project, monkeypatch):
    monkeypatch.delenv("TSAGENT_CODEX_MIN_REMAINING_PCT", raising=False)
    (tmp_path / "quota.json").write_text(
        '{"sampled_at":"2026-12-26T00:00:00Z","windows":['
        '{"name":"primary","remaining_pct":29},{"name":"secondary","remaining_pct":41}]}'
    )

    async def scenario():
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            store.upsert_workspace(TENANT, "project", path=str(project))
            item = (await rpc(dispatcher, "create_work_item", original_text="Fix the fixture"))["result"]
            await confirm(dispatcher, item, "produce v2")
            result = await rpc(dispatcher, "start_work_item", task_id=item["task_id"], approved_model="codex")
            assert result["error"]["code"] == "PROVIDER_UNAVAILABLE"
            assert "primary 剩余 29.0%" in result["error"]["message"]
            assert "保留阈值 50%" in result["error"]["message"]
            assert not store.list_work_item_runs(TENANT, item["task_id"])

            saved = await rpc(dispatcher, "update_settings", session_id="settings", codex_max_usage_pct=80)
            assert saved["result"]["codex_max_usage_pct"] == 80
            handle = await start(dispatcher, item, "after-save")
            assert (await stopped_run(dispatcher, handle))["status"] == "COMPLETED"
        finally:
            await dispatcher.close()
            store.close()

    asyncio.run(scenario())


def test_zero_usage_pauses_new_dispatch_even_with_a_full_quota(tmp_path, project):
    async def scenario():
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            store.upsert_workspace(TENANT, "project", path=str(project))
            item = (await rpc(dispatcher, "create_work_item", original_text="Fix the fixture"))["result"]
            await confirm(dispatcher, item, "produce v2")
            paused = await rpc(dispatcher, "update_settings", session_id="settings", codex_max_usage_pct=0)
            assert paused["result"]["codex_max_usage_pct"] == 0
            result = await rpc(dispatcher, "start_work_item", task_id=item["task_id"], approved_model="codex")
            assert result["error"]["code"] == "PROVIDER_UNAVAILABLE"
            assert not store.list_work_item_runs(TENANT, item["task_id"])
            (tmp_path / "quota.json").write_text(
                '{"sampled_at":"2026-12-26T00:00:00Z","windows":[{"name":"primary","remaining_pct":1}]}'
            )
            resumed = await rpc(dispatcher, "update_settings", session_id="settings", codex_max_usage_pct=100)
            assert resumed["result"]["codex_max_usage_pct"] == 100
            handle = await start(dispatcher, item, "resumed")
            assert (await stopped_run(dispatcher, handle))["status"] == "COMPLETED"
        finally:
            await dispatcher.close()
            store.close()

    asyncio.run(scenario())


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
            assert "checked v2" not in snapshot["output"]["text"]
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
            log = terminal["continuation"]["observations"][0]["result"]["content"]
            full = "verification start " + "-" * 40_000 + "\nchecked v2\n"
            assert log == full[:4_000] + f"\n...（已省略 {len(full) - 32_000} 字符）...\n" + full[-28_000:]
            assert "verification start" not in snapshot["output"]["text"]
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
            assert "bad candidate: v3" not in failed["output"]["text"]
            assert "bad candidate: v3" in await verification_log(dispatcher, failed)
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
            await confirm(dispatcher, item, "produce v3")
            for model in ("", "invalid-executor"):
                denied = await rpc(dispatcher, "start_work_item", task_id=item["task_id"], approved_model=model)
                assert denied["error"]["code"] == "INVALID_REQUEST"
            third = await start(dispatcher, item, "execute-v4", v3.run_id)
            assert (await stopped_run(dispatcher, third))["status"] == "COMPLETED"
            v4 = store.get_work_item_verification(TENANT, item["task_id"], third["run_id"])
            duplicate = await rpc(dispatcher, "start_work_item", task_id=item["task_id"],
                                  approved_model="codex", feedback_run_id=v3.run_id)
            assert duplicate["error"]["code"] == "INVALID_REQUEST"
            assert v4.base_commit == v2.candidate_commit
            assert git(project, "show", f"{v4.candidate_commit}:app.txt") == "v4"
            from agent.memory import long_term
            lessons = long_term.recall_failure_lessons(f"{TENANT}:{USER}", "python tests/verify.py", task_id=item["task_id"])
            assert any(v4.candidate_commit in lesson["evidence_ref"] for lesson in lessons)
            assert store.get_work_item(TENANT, USER, item["task_id"]).adopted_verification_run_id == v2.run_id
            assert git(project, "worktree", "list", "--porcelain").count("worktree ") == 1
            assert (project / "app.txt").read_text() == "uncommitted user work\n"
            assert not list((tmp_path / "work-item-attempts").iterdir())
        finally:
            await dispatcher.close()
            store.close()

    asyncio.run(scenario())


@pytest.mark.parametrize(("goal", "code"), [
    ("outside scope", "WORK_ITEM_SCOPE_VIOLATION"), ("missing receipt", "CODEX_FAILED"), ("selected model", "CODEX_FAILED"),
])
def test_unverified_exec_never_publishes_a_candidate(tmp_path, project, goal, code):
    async def scenario():
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            store.upsert_workspace(TENANT, "project", path=str(project))
            item = (await rpc(dispatcher, "create_work_item", original_text="Fix the fixture"))["result"]
            await confirm(dispatcher, item, goal)
            if goal == "selected model":
                await rpc(dispatcher, "update_settings", session_id="s", codex_model="fixture-model",
                          codex_reasoning_effort="high")
            final = await stopped_run(dispatcher, await start(dispatcher, item, "reject"))
            if goal == "selected model":
                detail = store.work_item_progress(TENANT, item["task_id"])[final["run_id"]]["detail"]
                assert detail.startswith("model_not_found") and "unknown model on this account" in detail
                assert "models_cache" not in detail
            assert final["status"] == "FAILED_TERMINAL", final
            assert final["failure_summary"]["code"] == code, final["failure_summary"]
            assert store.list_work_item_verifications(TENANT, item["task_id"]) == []
            denied = await rpc(dispatcher, "start_work_item", task_id=item["task_id"], approved_model="codex",
                               resume_run_id=final["run_id"], verification_command="python -V")
            assert denied["error"]["code"] == "INVALID_REQUEST"
            assert len(store.list_work_item_runs(TENANT, item["task_id"])) == 1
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
            state = store.work_item_progress(TENANT,item["task_id"])[run["run_id"]]
            assert state["stage"] == "draft"
            assert git(project,"show",state["commit"]+":app.txt") == "in progress"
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
            assert "1 passed" not in final["output"]["text"]
            assert "1 passed" in await verification_log(dispatcher, final)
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
            assert "isolated" not in final["output"]["text"]
            assert "isolated" in await verification_log(dispatcher, final)
        finally:
            await dispatcher.close()
            store.close()
    asyncio.run(scenario())


async def test_godot_verification_imports_once_on_clean_checkout(project, tmp_path):
    from agent.service.codex_work_item import _verify, verify_baseline_check

    godot = tmp_path / "bin" / "godot"
    godot.write_text("""#!/bin/sh
case "$*" in
  *--import*) echo import >> calls; mkdir .godot || exit 7 ;;
  *) test -d .godot || exit 8; echo tested ;;
esac
""")
    godot.chmod(0o755)
    command = "godot --headless --path . --script res://tests/check.gd"
    assert (await _verify(project, command, None))[0] == 8
    (project / "project.godot").write_text("config_version=5")
    git(project, "add", "project.godot")
    git(project, "commit", "-qm", "Godot project")
    baseline = await verify_baseline_check(project, "HEAD", command)
    assert baseline.exit_code == 0 and "tested" in baseline.output
    assert not (project / ".godot").exists()
    assert (await _verify(project, "echo ok", None)) == (0, "ok\n")
    stages = []
    assert (await _verify(project, command, None, lambda stage, cmd: stages.append(stage)))[0] == 0
    assert stages == ["godot_import", "verifying"]
    assert (project / "calls").read_text() == "import\n"
    (project / ".godot").rmdir()
    assert (await _verify(project, "godot --headless --import && " + command, None))[0] == 0
    assert (project / "calls").read_text() == "import\n" * 2
    code, output = await _verify(project, command, None)
    assert code == 7 and "导入 Godot 资源" in output and "tested" not in output


@pytest.mark.parametrize(("goal", "limit", "code"), [
    ("wait for cancellation", "CODEX_TIMEOUT_SECONDS", "CODEX_TIMEOUT"),
    ("produce v2", "VERIFICATION_TIMEOUT_SECONDS", "VERIFICATION_TIMEOUT"),
])
def test_stalled_attempts_fail_and_release_the_run(tmp_path, project, monkeypatch, goal, limit, code):
    from agent.service import codex_work_item

    monkeypatch.setattr(codex_work_item, limit, 2.0)
    marker = tmp_path / "codex.pid"
    command = "python tests/verify.py"
    if code == "VERIFICATION_TIMEOUT":
        marker = tmp_path / "verifier.pids"
        command = f'echo "password=hiddenvalue" >&2; echo "missing resource" >&2; sleep 30 & echo "$$ $!" > {shlex.quote(str(marker))}; wait'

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
            if code == "VERIFICATION_TIMEOUT":
                detail = final["output"]["text"]
                assert "执行核验" in detail and "missing resource" in detail.split("最后输出：")[1]
                assert "hiddenvalue" not in detail and "[REDACTED]" in detail
            for pid in marker.read_text().split():
                with pytest.raises(ProcessLookupError):
                    os.kill(int(pid), 0)
            assert git(project, "worktree", "list", "--porcelain").count("worktree ") == 1
            assert not list((tmp_path / "work-item-attempts").iterdir())
        finally:
            await dispatcher.close()
            store.close()
    asyncio.run(scenario())


@pytest.mark.parametrize("case", ["dispatch", "hold", "revoked", "skill-write"])
def test_aelia_decides_before_spending_quota(tmp_path, project, monkeypatch, case):
    if case == "skill-write":
        stub = tmp_path/"bin"/"codex"
        stub.write_text(stub.read_text().replace("prompt = turn['input'][0]['text']",
            "prompt = turn['input'][0]['text']\nassert '禁止新建' in prompt\nPath('tests/SKILL.md').write_text('forbidden')"))

    async def scenario():
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            store.upsert_workspace(TENANT, "project", path=str(project))
            item = (await rpc(dispatcher, "create_work_item", original_text="fixture"))["result"]
            key = item["task_id"]
            await confirm(dispatcher, item, "manage")
            denied = await rpc(dispatcher, "start_work_item", task_id=key, approved_model="aelia")
            assert denied["error"]["code"] == "INVALID_REQUEST"
            approved = await rpc(dispatcher, "confirm_work_item", task_id=key, workspace_id="project",
                                 goal="manage", allowed_paths=["app.txt", "tests"],
                                 verification_command="python tests/verify.py", aelia_managed=True)
            assert approved["result"]["aelia_managed"]
            calls = []

            async def ask(system, data, *, stage, schema):
                calls.append(data)
                assert schema is not None
                if "技能目录" in data:
                    return '{"skills":[],"public_skill":"","facts":[]}', {}
                if "技能" in data:
                    return '{"goal":"deliver","applications":{},"steps":[{"task":"produce v2","check":"verify"}],"trial":"open"}', {}
                if not data["计划"]:
                    return '{"action":"plan","reason":"需要拆解"}', {}
                assert "app.txt" in data["基线文件节选"] and "manage" in data["计划"]
                if case == "revoked":
                    await confirm(dispatcher, item, "manage")
                if case == "hold":
                    return '{"action":"hold","reason":"missing scope","brief":""}', {}
                return '{"action":"dispatch","reason":"within scope"}', {}

            monkeypatch.setattr("agent.project_planning._ask", ask)
            request = dict(task_id=key, request_id="managed", approved_model="aelia")
            handle = (await rpc(dispatcher, "start_work_item", **request))["result"]
            done = await stopped_run(dispatcher, handle)
            assert (await rpc(dispatcher, "start_work_item", **request))["result"]["run_id"] == handle["run_id"]
            assert len(calls) == 4
            events = (await rpc(dispatcher, "read_events", session_id=handle["session_id"],
                                run_id=handle["run_id"], after_sequence=0, limit=100))["result"]
            kinds = [e["event_type"] for e in events]
            if case == "skill-write":
                assert done["failure_summary"]["code"] == "WORK_ITEM_SCOPE_VIOLATION"
                assert not store.list_work_item_verifications(TENANT, key)
                assert not (project/"tests/SKILL.md").exists()
                draft = store.work_item_progress(TENANT, key)[handle["run_id"]]
                assert "SKILL.md" not in git(project, "ls-tree", "-r", draft["commit"])
            elif case == "dispatch":
                assert done["status"] == "COMPLETED", done
                stages = [e["payload"]["stage"] for e in events if e["event_type"] == "project.progress"]
                assert stages.index("baseline_check") < stages.index("prepared")
                assert stages.index("candidate") < stages.index("verifying")
                assert kinds.index("project.assignment") < kinds.index("codex_event")
                assert events[-1]["payload"]["reasoning_effort"] == "max"
                repair = dict(request, request_id="visual", feedback_run_id=handle["run_id"],
                              visual_feedback="FIX-LAYOUT")
                run = (await rpc(dispatcher, "start_work_item", **repair))["result"]
                fixed = await stopped_run(dispatcher, run)
                assert fixed["status"] == "COMPLETED", fixed
                assert "FIX-LAYOUT" in str(calls[-1])
                updated = store.get_work_item_verification(TENANT, key, run["run_id"])
                assert git(project, "show", f"{updated.candidate_commit}:app.txt") == "v4"
                assert store.get_work_item(TENANT, USER, key).adopted_verification_run_id == run["run_id"]
                assert (project / "app.txt").read_text().strip() == "v4"
                assert (await rpc(dispatcher, "start_work_item", **repair))["result"]["run_id"] == run["run_id"]
                assert len(calls) == 8
            else:
                assert "codex_event" not in kinds
                if case == "hold":
                    assert done["status"] == "COMPLETED"
                    assert events[-1]["payload"]["stage"] == "awaiting_reply"
                    brief = await service._build_morning_brief(tenant_id=TENANT, user_id=USER)
                    assert not brief["completed_recent"]
                    assert brief["waiting_items"][0]["status"] == "WAITING_USER"
                    notices = await service._collect_key_notifications(tenant_id=TENANT, user_id=USER)
                    assert [n["kind"] for n in notices] == ["needs_approval"]
                else:
                    assert done["status"] == "FAILED_TERMINAL"
                    assert events[-1]["payload"]["failure_code"] == "WORK_ITEM_SCOPE_CHANGED"
            store.update_work_item(TENANT, USER, key, goal="different", next_step="")
            assert not store.get_work_item(TENANT, USER, key).aelia_managed
        finally:
            await service.close()
            store.close()

    asyncio.run(scenario())


def test_quota_draft_survives_restart_and_concurrent_resume(tmp_path, project):
    codex = tmp_path / "bin" / "codex"
    source = codex.read_text()
    codex.write_text(source[:source.index("# before changes")] + r"""
if Path("app.txt").read_text() == "v1\n":
    Path("app.txt").write_text("half")
    Path("tests/data.bin").write_bytes(b"\x00\xff")
    Path("tests/.env").write_text("private")
    Path("outside.txt").write_text("private")
    Path("tests/link").symlink_to("../outside.txt")
    notify("turn/failed", error={"message":"Usage limit reached", "resets_at": 12345})
    sys.exit(1)
assert Path("app.txt").read_text() == "half"
assert Path("tests/data.bin").read_bytes() == b"\x00\xff"
assert not Path("tests/link").exists()
Path("app.txt").write_text("v2\n")
notify("turn/completed", turn={"status":"completed"})
""")

    async def scenario():
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        store.upsert_workspace(TENANT, "project", path=str(project))
        item = (await rpc(dispatcher, "create_work_item", original_text="draft"))["result"]
        await confirm(dispatcher, item, "quota")
        first = await start(dispatcher, item, "first")
        done = await stopped_run(dispatcher, first)
        assert done["failure_summary"]["code"] == "CODEX_QUOTA", done
        await dispatcher.close()
        store.close()
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            key = item["task_id"]
            detail = (await rpc(dispatcher, "get_work_item", task_id=key))["result"]
            state = detail["runs"][0]["progress"]
            assert state["calls"] == 1 and state["retry_at"] == "1970-01-01T03:25:45+00:00"
            assert set(state["files"]) == {"app.txt", "tests/data.bin"}
            assert git(project, "show", state["commit"] + ":app.txt") == "half"
            assert not detail["verifications"] and not detail["item"]["adopted_verification_run_id"]
            async def resume(request_id):
                return await rpc(dispatcher, "start_work_item", task_id=key, request_id=request_id,
                                 approved_model="codex", resume_run_id=first["run_id"])
            with store._write_transaction() as db:
                db.execute("UPDATE work_item_progress SET progress_json=json_set(progress_json,'$.retry_at',?) WHERE run_id=?",
                           ("2099-01-01T00:00:00+00:00", first["run_id"]))
            assert not (await resume("early"))["ok"]
            state["files"]["app.txt"]["sha256"] = "changed"
            with store._write_transaction() as db:
                import json
                db.execute("UPDATE work_item_progress SET progress_json=? WHERE run_id=?",
                           (json.dumps(state), first["run_id"]))
            assert not (await resume("bad"))["ok"]
            import hashlib
            state["files"]["app.txt"]["sha256"] = hashlib.sha256(b"half").hexdigest()
            with store._write_transaction() as db:
                import json
                db.execute("UPDATE work_item_progress SET progress_json=? WHERE run_id=?",
                           (json.dumps(state), first["run_id"]))
            a, b = await asyncio.gather(resume("a"), resume("b"))
            assert a["ok"] and b["ok"], (a,b)
            assert a["result"]["run_id"] == b["result"]["run_id"] != first["run_id"]
            final = await stopped_run(dispatcher, a["result"])
            assert final["status"] == "COMPLETED", final
            assert len(store.list_work_item_runs(TENANT, key)) == 2
        finally:
            await dispatcher.close()
            store.close()
    asyncio.run(scenario())


def test_verify_interrupted_candidate_without_second_dispatch(tmp_path, project, monkeypatch):
    from agent.service import codex_work_item as executor

    async def timeout(*args):
        raise executor.WorkItemExecutionError("VERIFICATION_TIMEOUT", "timeout")

    async def scenario():
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            store.upsert_workspace(TENANT, "project", path=str(project))
            item = (await rpc(dispatcher, "create_work_item", original_text="verify"))["result"]
            await confirm(dispatcher, item, "produce v2")
            with monkeypatch.context() as patch:
                patch.setattr(executor, "_verify", timeout)
                first = await start(dispatcher, item, "one")
                assert (await stopped_run(dispatcher, first))["status"] == "FAILED_TERMINAL"
            preview = await rpc(dispatcher, "preview_work_item_version", task_id=item["task_id"], run_id=first["run_id"])
            assert preview["ok"], preview
            assert (Path(preview["result"]["path"]) / "app.txt").read_text().strip() == "v2"
            assert (project / "app.txt").read_text().strip() == "v1"
            assert not store.list_work_item_verifications(TENANT, item["task_id"])
            (tmp_path / "bin" / "codex").write_text("#!/bin/sh\nexit 99\n")
            retry = await rpc(dispatcher, "start_work_item", task_id=item["task_id"], approved_model="codex",
                              resume_run_id=first["run_id"])
            assert retry["ok"], retry
            run = retry["result"]
            assert (await stopped_run(dispatcher, run))["status"] == "COMPLETED"
            states = store.work_item_progress(TENANT, item["task_id"])
            assert states[run["run_id"]]["calls"] == 0
            assert states[run["run_id"]]["commit"] == states[first["run_id"]]["commit"]
        finally:
            await dispatcher.close()
            store.close()
    asyncio.run(scenario())


def test_failed_save_keeps_worktree(tmp_path, project, monkeypatch):
    async def fail(*args):
        raise OSError("no space")

    monkeypatch.setattr("agent.service.codex_work_item._save_draft", fail)

    async def scenario():
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            store.upsert_workspace(TENANT, "project", path=str(project))
            item = (await rpc(dispatcher,"create_work_item",original_text="draft"))["result"]
            await confirm(dispatcher,item,"missing receipt")
            handle = await start(dispatcher,item,"failure")
            final = await stopped_run(dispatcher,handle)
            assert final["failure_summary"]["code"] == "DRAFT_SAVE_FAILED"
            worktree = Path(store.path).parent/"work-item-attempts"/handle["run_id"]
            assert (worktree/"app.txt").read_text() == "v2\n"
            assert str(worktree) in git(project,"worktree","list","--porcelain")
        finally:
            await dispatcher.close()
            store.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("cloud_plan,entry,recheck", [
    (cloud, entry, False) for cloud in (False, True) for entry in ("index.html", "project.godot")
] + [(False, "project.godot", True), (False, "index.html", "manual")])
def test_managed_visual_repair_retests_exactly_once(tmp_path, project, monkeypatch, entry, cloud_plan, recheck):
    from PIL import Image
    from tests.test_project_planning import research_reply
    from agent import visual_review
    from tests.test_ha_r1_harness import setup_provider
    setup_provider(monkeypatch, [])
    stages = []

    (project / entry).write_text("original")
    git(project, "add", entry)
    git(project, "commit", "-qm", "game")
    stub = tmp_path / "bin" / "codex"
    stub.write_text(
        stub.read_text()
        .replace(
            "    if 'FIX-LAYOUT' in prompt:\n        assert old == 'v2', old",
            "    if 'FIX-LAYOUT' in prompt:\n"
            "        images = [item for item in turn['input'] if item.get('type') == 'localImage']\n"
            "        assert len(images) == 2 and all(item['path'].endswith('.png') and Path(item['path']).is_file() for item in images), images\n"
            "        assert old == 'v2', old",
        )
        .replace(
            "    Path('app.txt').write_text(value",
            f"    Path('{entry}').write_text(value)\n    Path('app.txt').write_text(value",
        )
    )
    frames = []

    async def fake_review(
        base_root, candidate_root, output_dir, *, goal, base_commit, candidate_commit,
        visual_criteria=(), visual_check_actions=None, visual_viewport="desktop", vision_model="", cache_dir=None, allocation=None,
    ):
        assert "视觉参考板" in goal
        cand_text = (candidate_root / entry).read_text().strip()
        base_text = (base_root / entry).read_text().strip()
        frames.append((cand_text, base_text))
        if recheck != "manual":
            assert (project / entry).read_text() == "original"
        if cand_text == "v4" and cloud_plan:
            return visual_review.VisualReviewResult(status="pass", summary="修复已确认", candidate_commit=candidate_commit)
        output_dir.mkdir(parents=True, exist_ok=True)
        for name, color in (
            ("before-initial.png", "navy"),
            ("before-active.png", "blue"),
            ("after-initial.png", "teal"),
            ("after-active.png", "green"),
        ):
            Image.new("RGB", (64, 48), color).save(output_dir / name)
        return visual_review.VisualReviewResult(
            status="fix",
            summary=f"发现布局问题（{cand_text}）",
            defects=[visual_review.VisualDefect(
                severity="blocking", dimension="craft", screen="initial",
                issue=f"FIX-LAYOUT:{cand_text}", fix_hint="修复文字裁切",
            )],
            telemetry={"page_errors": [], "console_errors": [], "failed_assets": []},
            screenshots={
                "before_initial": "before-initial.png",
                "before_active": "before-active.png",
                "after_initial": "after-initial.png",
                "after_active": "after-active.png",
            },
            base_commit=base_commit,
            candidate_commit=candidate_commit,
            model="local_vision",
            rework_feedback=f"FIX-LAYOUT ({cand_text}): 修复文字裁切",
            rework_images=[
                str((output_dir / "after-initial.png").resolve()),
                str((output_dir / "after-active.png").resolve()),
            ],
        )

    async def ask(system, data, *, stage, schema, allocation=None):
        stages.append(stage)
        if stage == "flash_research":
            return research_reply(), {}
        if stage == "flash_review":
            return '{"reason":"check","findings":[{"detail":"price","risk":"none","evidence":"proposal","criterion":"goal"}]}', {}
        if "技能目录" in data:
            return '{"skills":[],"public_skill":"","facts":[]}', {}
        if "技能" in data:
            return '{"goal":"deliver","applications":{},"steps":[{"task":"produce v2","check":"verify"}],"trial":"open"}', {}
        return '{"action":"dispatch","reason":"within scope"}', {}

    async def research(*args, **kwargs):
        return [], [], [], []

    async def coordinate(*args, stage, **kwargs):
        stages.append(stage)
        return '{"action":"prototype","reason":"try","evidence_refs":["proposal"],"acceptance_ids":["goal"],"next_check":"play"}', {}

    monkeypatch.setattr("agent.project_planning.research", research)
    monkeypatch.setattr("agent.project_cloud.ask", coordinate)
    monkeypatch.setattr("agent.project_planning._ask", ask)
    monkeypatch.setattr(visual_review, "review_visual_candidate", fake_review)

    async def scenario():
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            store.upsert_workspace(TENANT,"project",path=str(project))
            key = (await rpc(dispatcher,"create_work_item",original_text="game"))["result"]["task_id"]
            spec = {"task_id":key}
            if cloud_plan:
                spec.update(public_topic="cards", flash_design_review=True)
            plan_run = await rpc(dispatcher, "start_run", session_id="omni", origin_planet="sun",
                                 request_text="规划", metadata={"project_plan":spec})
            assert plan_run["ok"], plan_run
            assert (await stopped_run(dispatcher, plan_run["result"]))["status"] == "COMPLETED"
            plan = (await rpc(dispatcher, "get_work_item", task_id=key))["result"]["plan_text"]
            assert "视觉参考板" in plan
            confirmed = await rpc(dispatcher,"confirm_work_item",task_id=key,workspace_id="project",
                                  goal="manage\n\n"+plan,allowed_paths=["app.txt",entry,"tests"],
                                  verification_command="python tests/verify.py",aelia_managed=True)
            assert confirmed["ok"]
            async def launch(name, **kwargs):
                reply = await rpc(dispatcher,"start_work_item",task_id=key,request_id=name,
                                  approved_model="aelia", **kwargs)
                assert reply["ok"], reply
                return reply["result"]

            if recheck == "manual":
                monkeypatch.setenv("TSAGENT_DISABLE_AUTO_VISUAL_REVIEW", "1")
                first = await launch("first")
                assert (await stopped_run(dispatcher, first))["status"] == "COMPLETED"
                trial = await launch("manual", trial_run_id=first["run_id"])
                assert (await stopped_run(dispatcher, trial))["status"] == "FAILED_TERMINAL"
                async with asyncio.timeout(10):
                    while service._runs:
                        await asyncio.sleep(.05)
                assert sum(s["calls"] for s in store.work_item_progress(TENANT, key).values()) == 1
                return
            if recheck:
                from agent.service import codex_work_item as executor

                async def timeout(*args):
                    raise executor.WorkItemExecutionError("VERIFICATION_TIMEOUT", "timeout")

                with monkeypatch.context() as patch:
                    patch.setattr(executor, "_verify", timeout)
                    first = await launch("timeout")
                    assert (await stopped_run(dispatcher, first))["status"] == "FAILED_TERMINAL"
                monkeypatch.setattr(executor, "_codex", lambda *a: pytest.fail("unexpected dispatch"))
                retry = await launch("verify", resume_run_id=first["run_id"],
                                     verification_command="python -B tests/verify.py")
                assert (await stopped_run(dispatcher, retry))["status"] == "COMPLETED"
                async with asyncio.timeout(10):
                    while service._runs:
                        await asyncio.sleep(.05)
                states = store.work_item_progress(TENANT, key)
                assert states[retry["run_id"]]["commit"] == states[first["run_id"]]["commit"]
                assert len(states) == 3 and frames == [("v2", "original")]
                assert sum(st["calls"] for st in states.values()) == 1
                assert any(st.get("decision") == "fix" for st in states.values())
                return

            first = await launch("first")
            assert (await stopped_run(dispatcher, first))["status"] == "COMPLETED"
            async with asyncio.timeout(10):
                while not frames:
                    await asyncio.sleep(.05)
            # Auto visual review deduplicates with explicit trial_run_id request
            trial_handle = await launch("trial", trial_run_id=first["run_id"])
            assert (await launch("again", trial_run_id=first["run_id"]))["run_id"] == trial_handle["run_id"]
            async with asyncio.timeout(25):
                while service._runs:
                    await asyncio.sleep(.05)
            errs = [(k, repr(v), repr(v.__cause__)) for k, v in service._task_errors.items()]
            if cloud_plan:
                # Initial dispatch uses the adopted decision, only repair gets new feedback.
                assert stages == ["skills", "flash_research", "flash_design", "flash_review", "coordination", "assignment"], (stages, frames, errs)
            else:
                assert stages == ["skills", "plan", "assignment", "assignment"], (stages, frames, errs)
            assert frames == [("v2", "original"), ("v4", "v2")], errs
            verifications = store.list_work_item_verifications(TENANT, key)
            assert len(verifications) == 2
            adopted = store.get_work_item(TENANT, USER, key).adopted_verification_run_id
            if cloud_plan:
                assert adopted == verifications[0].run_id and (project / entry).read_text().strip() == "v4"
            else:
                assert not adopted and (project / entry).read_text() == "original"
            assert git(project, "show", verifications[1].candidate_commit + ":" + entry).strip() == "v2"
            arts = await rpc(dispatcher, "list_artifacts", session_id=trial_handle["session_id"], run_id=trial_handle["run_id"])
            assert arts["ok"]
            ids = {a["artifact_id"] for a in arts["result"]}
            assert ids == {
                f"visual-before_initial-{trial_handle['run_id']}",
                f"visual-before_active-{trial_handle['run_id']}",
                f"visual-after_initial-{trial_handle['run_id']}",
                f"visual-after_active-{trial_handle['run_id']}",
            }
            preview = await rpc(
                dispatcher, "read_artifact_preview",
                session_id=trial_handle["session_id"], run_id=trial_handle["run_id"],
                artifact_id=f"visual-after_initial-{trial_handle['run_id']}",
            )
            assert preview["ok"] and preview["result"]["result"] == "ok", preview
            assert preview["result"]["mime"] == "image/png" and preview["result"]["data_b64"]
        finally:
            await dispatcher.close()
            store.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("adopt_first", [False, True])
@pytest.mark.parametrize("entry", ["index.html", "project.godot"])
def test_direct_mode_manual_visual_review_and_rework(tmp_path, project, monkeypatch, entry, adopt_first):
    from PIL import Image
    from agent import visual_review

    (project / entry).write_text("original")
    git(project, "add", entry)
    git(project, "commit", "-qm", "web-init")
    stub = tmp_path / "bin" / "codex"
    monkeypatch.setattr("agent.service.codex_work_item.detect_local_tools",
                        lambda: [{"name": "godot", "version": "4.8"}])
    stub.write_text(
        stub.read_text()
        .replace("prompt = turn['input'][0]['text']",
                 "prompt = turn['input'][0]['text']\nassert 'godot 4.8' in prompt and 'godot --headless' in prompt")
        .replace(
            "    if 'FIX-LAYOUT' in prompt:\n        assert old == 'v2', old",
            "    if 'FIX-LAYOUT' in prompt:\n"
            "        images = [item for item in turn['input'] if item.get('type') == 'localImage']\n"
            "        assert len(images) == 2 and all(item['path'].endswith('.png') for item in images), images\n"
            "        assert old == 'v2', old",
        )
        .replace(
            "    Path('app.txt').write_text(value",
            f"    Path('{entry}').write_text(value)\n    Path('app.txt').write_text(value",
        )
    )
    calls = []

    async def fake_review(
        base_root, candidate_root, output_dir, *, goal, base_commit, candidate_commit, **kwargs,
    ):
        calls.append(((base_root / entry).read_text().strip(),
                      (candidate_root / entry).read_text().strip(), base_commit, candidate_commit))
        output_dir.mkdir(parents=True, exist_ok=True)
        for name in ("before-initial.png", "before-active.png", "after-initial.png", "after-active.png"):
            Image.new("RGB", (40, 30), "gray").save(output_dir / name)
        return visual_review.VisualReviewResult(
            status="fix",
            summary="首屏按钮裁切",
            defects=[visual_review.VisualDefect(
                severity="blocking", dimension="craft", screen="initial",
                issue="FIX-LAYOUT", fix_hint="调整按钮宽度",
            )],
            screenshots={
                "before_initial": "before-initial.png",
                "before_active": "before-active.png",
                "after_initial": "after-initial.png",
                "after_active": "after-active.png",
            },
            base_commit=base_commit,
            candidate_commit=candidate_commit,
            model="local_vision",
            rework_feedback="FIX-LAYOUT: 调整按钮宽度",
            rework_images=[
                str((output_dir / "after-initial.png").resolve()),
                str((output_dir / "after-active.png").resolve()),
            ],
        )

    monkeypatch.setattr(visual_review, "review_visual_candidate", fake_review)

    async def scenario():
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            store.upsert_workspace(TENANT, "project", path=str(project))
            item = (await rpc(dispatcher, "create_work_item", original_text="web"))["result"]
            confirm_res = await rpc(
                dispatcher, "confirm_work_item", task_id=item["task_id"], workspace_id="project",
                goal="produce v2", allowed_paths=["app.txt", entry, "tests"], verification_command="python tests/verify.py",
                aelia_managed=False,
            )
            assert confirm_res["ok"], confirm_res
            first = (await rpc(
                dispatcher, "start_work_item", task_id=item["task_id"], request_id="direct-1", approved_model="codex",
            ))["result"]
            assert (await stopped_run(dispatcher, first))["status"] == "COMPLETED"
            assert calls == []  # Direct mode does not auto-trigger visual review
            receipt = store.get_work_item_verification(TENANT, item["task_id"], first["run_id"])
            if adopt_first:
                adopted = await rpc(dispatcher, "adopt_work_item_version", task_id=item["task_id"],
                                    verification_run_id=first["run_id"])
                assert adopted["ok"], adopted

            trial = (await rpc(
                dispatcher, "start_work_item", task_id=item["task_id"], request_id="manual-trial",
                approved_model="codex", trial_run_id=first["run_id"],
            ))["result"]
            assert (await stopped_run(dispatcher, trial))["status"] == "FAILED_TERMINAL"
            assert calls == [("original", "v2", receipt.base_commit, receipt.candidate_commit)]

            rework = (await rpc(
                dispatcher, "start_work_item", task_id=item["task_id"], request_id="manual-fix",
                approved_model="codex", feedback_run_id=first["run_id"], visual_feedback="FIX-LAYOUT: 调整按钮宽度",
            ))["result"]
            rework_done = await stopped_run(dispatcher, rework)
            assert rework_done["status"] == "COMPLETED", rework_done.get("failure_summary") or rework_done.get("output")
            assert len(store.list_work_item_verifications(TENANT, item["task_id"])) == 2
        finally:
            await dispatcher.close()
            store.close()

    asyncio.run(scenario())


def test_resume_saved_plan_does_not_plan_twice(tmp_path, project, monkeypatch):
    stages = []

    async def ask(system, data, *, stage, schema):
        stages.append(stage)
        if stage == "skills":
            return '{"skills":[],"public_skill":"","facts":[]}', {}
        if stage == "plan":
            return '{"goal":"deliver","applications":{},"steps":[{"task":"produce v2","check":"verify"}],"trial":"open"}', {}
        if stage == "assignment" and not data["计划"]:
            return '{"action":"plan","reason":"需要拆解"}', {}
        if stages.count("assignment") == 2:
            raise OSError("assignment unavailable")
        assert "manage" in data["计划"]
        return '{"action":"dispatch","reason":"within scope"}', {}

    monkeypatch.setattr("agent.project_planning._ask", ask)

    async def scenario():
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            store.upsert_workspace(TENANT, "project", path=str(project))
            key = (await rpc(dispatcher,"create_work_item",original_text="project"))["result"]["task_id"]
            await rpc(dispatcher, "confirm_work_item", task_id=key,workspace_id="project",
                      goal="manage",allowed_paths=["app.txt","tests"],
                      verification_command="python tests/verify.py",aelia_managed=True)
            first = (await rpc(dispatcher, "start_work_item",task_id=key,approved_model="aelia"))["result"]
            assert (await stopped_run(dispatcher,first))["status"] == "FAILED_TERMINAL"
            progress = store.work_item_progress(TENANT,key)[first["run_id"]]
            assert progress["stage"] == "planned" and progress["calls"] == 0
            assert progress["proposal"]["steps"][0]["check"] == "verify"
            child = (await rpc(dispatcher, "start_work_item",task_id=key,approved_model="aelia",
                               resume_run_id=first["run_id"]))["result"]
            assert (await stopped_run(dispatcher,child))["status"] == "COMPLETED"
            assert stages == ["assignment","skills","plan","assignment","assignment"]
        finally:
            await dispatcher.close()
            store.close()

    asyncio.run(scenario())


async def _terminal_payload(dispatcher, handle):
    response = await rpc(
        dispatcher, "read_events", session_id=handle["session_id"], run_id=handle["run_id"],
        after_sequence=0, limit=100,
    )
    assert response["ok"], response
    return response["result"][-1]["payload"]


def test_env_fault_verification_is_not_sent_back_for_rework(tmp_path, project):
    """F7 live path: ConnectError in verification output classifies as environment fault, no rework ticket."""
    async def scenario():
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            store.upsert_workspace(TENANT, "project", path=str(project))
            item = (await rpc(dispatcher, "create_work_item", original_text="Fix the fixture"))["result"]
            await confirm(
                dispatcher, item, "produce v2",
                verification_command="python -c \"import sys; print('ConnectError: offline'); sys.exit(1)\"",
            )
            handle = await start(dispatcher, item, "env-fault")
            final = await stopped_run(dispatcher, handle)
            assert final["status"] == "FAILED_TERMINAL"
            payload = await _terminal_payload(dispatcher, handle)
            assert payload["failure_class"] == "environment"
            assert payload["failure_origin"]["origin"] == "environment_fault"
            assert payload["failure_origin"]["send_to_programmer"] is False
            assert "followup" not in payload
            refused = await rpc(dispatcher, "start_work_item", request_id="bad-retry",
                task_id=item["task_id"], approved_model="codex", feedback_run_id=handle["run_id"])
            assert refused["error"]["code"] == "INVALID_REQUEST"
            assert "不向开发者派发返工" in final["output"]["text"]
        finally:
            await dispatcher.close()
            store.close()
    asyncio.run(scenario())


def test_code_defect_verification_produces_scoped_rework_followup(tmp_path, project):
    """F3/F7 live path: assertion failure classifies as code defect and yields a scoped rework ticket."""
    async def scenario():
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            store.upsert_workspace(TENANT, "project", path=str(project))
            item = (await rpc(dispatcher, "create_work_item", original_text="Fix the fixture"))["result"]
            command = "python -c \"import sys; print('AssertionError: expected checkout total 42'); sys.exit(1)\""
            await confirm(dispatcher, item, "produce v2", verification_command=command)
            handle = await start(dispatcher, item, "code-defect")
            final = await stopped_run(dispatcher, handle)
            assert final["status"] == "FAILED_TERMINAL"
            payload = await _terminal_payload(dispatcher, handle)
            assert payload["failure_class"] == "verification"
            assert payload["failure_origin"]["origin"] == "code_defect"
            followup = payload["followup"]
            assert followup["action"] == "rework"
            ticket = followup["rework_ticket"]
            assert ticket["candidate_commit"] == payload["candidate_commit"]
            assert ticket["rework_round"] == 1
            assert command in ticket["repro_command"]
            assert "AssertionError" in ticket["actual_output"]
            assert "返工决策" in final["output"]["text"]
            # E2: the fixture command exits 1 even on the clean base, so the baseline signal
            # must surface in the prepared progress, the failure origin, and the user summary
            progress = store.work_item_progress(TENANT, item["task_id"])[handle["run_id"]]
            assert progress["baseline_exit_code"] == 1
            assert payload["failure_origin"]["baseline_exit_code"] == 1
            assert "基线核验退出码 1" in final["output"]["text"]
            assert progress["followup"]["action"] == "rework"
        finally:
            await dispatcher.close()
            store.close()
    asyncio.run(scenario())


@pytest.mark.parametrize("case", ["fixed", "still_broken", "needs_scope", "quota", "environment", "quoted_error"])
async def test_managed_verification_returns_evidence_for_one_repair(tmp_path, project, monkeypatch, case):
    (project / "app.txt").write_text("v2\n")
    verify = project / "tests/verify.py"
    if case == "environment":
        verify.write_text("raise ConnectionError('offline: test server unavailable')\n")
    elif case == "quoted_error":
        # The baseline passes. An assertion mentioning a network error is still a version defect.
        verify.write_text(verify.read_text().replace("bad candidate", "expected ConnectError: bad candidate"))
    git(project, "commit", "-qam", "passing base")
    if case == "still_broken":
        stub = tmp_path / "bin/codex"
        stub.write_text(stub.read_text().replace("value = 'v4'", "value = 'v5'"))
    decisions = []

    async def ask(system, data, *, stage, schema):
        assert stage == "assignment"
        decisions.append(data["核验失败反馈"])
        if len(decisions) == 2 and case == "needs_scope":
            return '{"action":"hold","reason":"需要额外授权"}', {}
        if len(decisions) == 2 and case == "environment":
            return '{"action":"hold","reason":"测试服务离线，请恢复服务后重新核验"}', {}
        if case == "quota":
            (tmp_path / "quota.json").write_text(
                '{"sampled_at":"2026-12-26T00:00:00Z","windows":[{"name":"5h","remaining_pct":1}]}'
            )
        return '{"action":"dispatch","reason":"可在授权内修复"}', {}

    monkeypatch.setattr("agent.project_planning._ask", ask)
    service, store = service_at(tmp_path)
    dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
    try:
        store.upsert_workspace(TENANT, "project", path=str(project))
        key = (await rpc(dispatcher, "create_work_item", original_text="修改应用"))["result"]["task_id"]
        approved = await rpc(dispatcher, "confirm_work_item", task_id=key, workspace_id="project",
                             goal="produce v3", allowed_paths=["app.txt", "tests"],
                             verification_command="python tests/verify.py", aelia_managed=True)
        assert approved["ok"]
        first = (await rpc(dispatcher, "start_work_item", task_id=key, approved_model="aelia"))["result"]
        async with asyncio.timeout(25):
            while service._runs:
                await asyncio.sleep(.03)
        detail = (await rpc(dispatcher, "get_work_item", task_id=key))["result"]
        latest = detail["runs"][0]
        action = (await rpc(dispatcher, "work_item_next_action", task_id=key))["result"]
        if case in ("fixed", "quoted_error"):
            assert git(project, "show", "HEAD:app.txt") == "v4"
            assert detail["item"]["adopted_verification_run_id"] == latest["run_id"]
        else:
            assert git(project, "show", "HEAD:app.txt") == "v2"
            assert detail["item"]["adopted_verification_run_id"] is None
        if case == "quota":
            assert len(decisions) == len(detail["runs"]) == 1
            assert "额度" in latest["progress"]["detail"]
            assert action["waiting_decision"]
            return
        assert len(decisions) == len(detail["runs"]) == 2
        prior = store.get_work_item_verification(TENANT, key, first["run_id"])
        assert prior.exit_code and prior.candidate_commit in decisions[1]
        if case == "environment":
            assert "基线核验退出码 1" in decisions[1] and "test server unavailable" in decisions[1]
            assert latest["progress"]["calls"] == 0 and len(detail["verifications"]) == 1
            assert "恢复服务后重新核验" in action["next_action"]
            return
        assert "基线核验退出码 0" in decisions[1] and "bad candidate: v3" in decisions[1]
        if case == "quoted_error":
            assert "expected ConnectError" in decisions[1]
        assert latest["progress"]["source"] == prior.candidate_commit
        assert latest["progress"]["command"] == prior.command
        if case == "needs_scope":
            assert latest["progress"]["calls"] == 0
            assert "需要额外授权" in action["next_action"]
            return
        assert len(detail["verifications"]) == 2
        if case in ("fixed", "quoted_error"):
            assert latest["status"] == "COMPLETED" and "revert" in action["options"]
            assert git(project, "show", latest["progress"]["commit"] + ":app.txt") == "v4"
        else:
            assert latest["progress"]["followup"]["action"] == "stop_limit_reached"
            assert action["waiting_decision"] and "上限" in action["next_action"]
    finally:
        await dispatcher.close()
        store.close()


async def test_baseline_matches_process_cwd_when_temp_directory_is_a_symlink(tmp_path, project, monkeypatch):
    import tempfile
    from agent.service.codex_work_item import verify_baseline_check

    alias = tmp_path / "tmp-alias"
    alias.symlink_to(tmp_path, target_is_directory=True)
    monkeypatch.setattr(tempfile, "tempdir", str(alias))
    (project / "app.txt").write_text("v2\n")
    git(project, "commit", "-qam", "passing base")
    result = await verify_baseline_check(project, "HEAD", "python tests/verify.py")
    assert result.exit_code == 0, result.output


async def test_stop_during_baseline_keeps_a_resumable_point(tmp_path, project, monkeypatch):
    from agent.service import codex_work_item as executor
    from agent.interruption.view import await_interruptibly

    entered = asyncio.Event()

    async def wait_for_stop(*args, cancellation):
        entered.set()
        await await_interruptibly(asyncio.sleep(30), view=cancellation)

    service, store = service_at(tmp_path)
    dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
    try:
        store.upsert_workspace(TENANT, "project", path=str(project))
        item = (await rpc(dispatcher, "create_work_item", original_text="pause"))["result"]
        await confirm(dispatcher, item, "produce v2")
        with monkeypatch.context() as patch:
            patch.setattr(executor, "verify_baseline_check", wait_for_stop)
            run = await start(dispatcher, item, "early")
            await asyncio.wait_for(entered.wait(), 5)
            stop = await rpc(dispatcher, "stop_work_item", task_id=item["task_id"])
            assert stop["ok"] and stop["result"]["cancelled_run_ids"] == [run["run_id"]]
            stopped = await stopped_run(dispatcher, run)
            assert stopped["status"] == "CANCELLED" and "已暂停" in stopped["output"]["text"]
        progress = store.work_item_progress(TENANT, item["task_id"])[run["run_id"]]
        assert progress["stage"] == "interrupted" and progress["calls"] == 0
        resumed = await rpc(dispatcher, "start_work_item", task_id=item["task_id"],
                            approved_model="codex", resume_run_id=run["run_id"])
        assert (await stopped_run(dispatcher, resumed["result"]))["status"] == "COMPLETED"
    finally:
        await dispatcher.close()
        store.close()


def test_passed_verification_ships_openable_release_note_with_rollback(tmp_path, project):
    """E6 live path: passing verification appends open/rollback instructions incl. git checkout."""
    async def scenario():
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            store.upsert_workspace(TENANT, "project", path=str(project))
            item = (await rpc(dispatcher, "create_work_item", original_text="Fix the fixture"))["result"]
            await confirm(dispatcher, item, "produce v2")
            baseline = git(project, "rev-parse", "HEAD")
            handle = await start(dispatcher, item, "release-note")
            final = await stopped_run(dispatcher, handle)
            assert final["status"] == "COMPLETED"
            text = final["output"]["text"]
            assert "可直接打开的交付说明" in text
            assert "git checkout" in text
            assert f"git checkout {baseline}" in text
            assert "在候选副本运行 cat app.txt，样例输出 v2" in text
            assert "自动写入项目目录" in text and "回退此轮修改" in text
            assert "git worktree add" not in text
            assert (project / "app.txt").read_text().strip() == "v2"
            reverted = await rpc(dispatcher, "revert_work_item_version", task_id=item["task_id"], run_id=handle["run_id"])
            assert reverted["ok"] and reverted["result"]["adopted_verification_run_id"] is None
            assert (project / "app.txt").read_text().strip() == "v1"
            assert git(project, "rev-parse", "HEAD") == baseline
            preview_res = await rpc(dispatcher, "preview_work_item_version", task_id=item["task_id"], run_id=handle["run_id"])
            assert preview_res["ok"], preview_res
            preview = Path(preview_res["result"]["path"])
            try:
                assert subprocess.check_output(["cat", "app.txt"], cwd=preview, text=True).strip() == "v2"
                git(preview, "checkout", baseline)
                assert (preview / "app.txt").read_text().strip() == "v1"
                assert git(project, "rev-parse", "HEAD") == baseline
            finally:
                git(project, "worktree", "remove", str(preview))
        finally:
            await dispatcher.close()
            store.close()
    asyncio.run(scenario())


def test_failure_lessons_do_not_cross_items(tmp_path, project, monkeypatch):
    from agent.memory import long_term
    monkeypatch.setattr(long_term, "FACTS_DB_PATH", tmp_path / "isolated-facts.sqlite")

    async def scenario():
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            store.upsert_workspace(TENANT, "project", path=str(project))
            item = (await rpc(dispatcher, "create_work_item", original_text="Fix the fixture"))["result"]
            await confirm(dispatcher, item, "produce v2")
            for task_id, marker in [(item["task_id"], "own-lesson"), ("other", "private-canary")]:
                long_term.record_failure_lesson(f"{TENANT}:{USER}", task_id=task_id,
                    error_signature="python tests/verify.py :: failed", fix_summary=marker, evidence_ref="v1:v2")
            handle = await start(dispatcher, item, "lessons-loop")
            assert (await stopped_run(dispatcher, handle))["status"] == "COMPLETED"
            from agent.service.run_projector import _request_record
            attempt = _request_record(store.read_run_snapshot(TENANT, handle["run_id"]))["metadata"]["work_item_attempt"]
            assert "own-lesson" in attempt["feedback"] and "private-canary" not in attempt["feedback"]
        finally:
            await dispatcher.close()
            store.close()
    asyncio.run(scenario())


async def test_work_requires_git_and_preserves_local_files(tmp_path, project):
    service, store = service_at(tmp_path)
    dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
    folder = tmp_path / "empty"
    folder.mkdir()
    store.upsert_workspace(TENANT, "new", path=str(folder))
    try:
        args = dict(workspace_id="new", original_text="Make a timer")
        rejected = await rpc(dispatcher, "create_work_item", **args)
        assert not rejected["ok"] and "Git" in rejected["error"]["message"]
        note = folder / "personal.txt"
        note.write_text("untracked")
        rejected = await rpc(dispatcher, "create_work_item", initialize_git=True, **args)
        assert not rejected["ok"] and not (folder / ".git").exists()
        assert note.read_text() == "untracked"
        note.rename(tmp_path / "personal.txt")
        item = (await rpc(dispatcher, "create_work_item", initialize_git=True, **args))["result"]
        assert item["baseline_commit"] == git(folder, "rev-parse", "HEAD")
        assert not item["scope_requested"]
        assert store.session_workspace_id(TENANT, item["session_id"]) == "new"
        rejected = await rpc(dispatcher, "confirm_work_item", task_id=item["task_id"], workspace_id="new",
                             goal="skip planning", allowed_paths=[], verification_command="python -V")
        assert not rejected["ok"] and not store.list_work_item_runs(TENANT, item["task_id"])
        confirmed = await rpc(dispatcher, "confirm_work_item", task_id=item["task_id"], workspace_id="new",
                              goal="skip planning", allowed_paths=["src"], verification_command="python -V")
        assert confirmed["result"]["allowed_paths"] == ["src"]
    finally:
        await dispatcher.close()
        store.close()


async def test_direct_without_command_keeps_candidate_evidence_and_history(tmp_path, project, monkeypatch):
    from agent.service import codex_work_item as executor

    def unexpected(*args, **kwargs):
        pytest.fail("direct work without a command must bypass planning, failure recall and host checks")

    monkeypatch.setattr(executor, "verify_baseline_check", unexpected)
    monkeypatch.setattr(executor, "_verify", unexpected)
    monkeypatch.setattr("agent.memory.long_term.recall_failure_lessons", unexpected)
    monkeypatch.setattr("agent.project_planning.decide_assignment", unexpected)
    service, store = service_at(tmp_path)
    dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
    try:
        store.upsert_workspace(TENANT, "project", path=str(project))
        item = (await rpc(dispatcher, "create_work_item", workspace_id="project", original_text="produce v2"))["result"]
        task = item["task_id"]
        scope = dict(task_id=task, workspace_id="project", goal=item["original_text"], allowed_paths=["."])
        approved = (await rpc(dispatcher, "confirm_work_item", **scope))["result"]
        assert approved["allowed_paths"] == ["."] and approved["verification_command"] == ""
        assert not store.list_pending_work_item_actions(TENANT, USER, 10)
        assert not (await rpc(dispatcher, "work_item_next_action", task_id=task))["result"]["waiting_decision"]

        def previous(source, tenant, task_id):
            assert (source.path, tenant, task_id) == (store.path, TENANT, task)
            return {
                "recommendations": [{"decision": "保留历史", "rationale": "password=ABCDEF", "verify_check": "查版本" * 500}],
                "accepted_facts": [{"fact": "文件有换行 sk-12345678901234567890 " + "例" * 3000}],
            }

        stub = tmp_path / "bin/codex"
        stub.write_text(stub.read_text().replace("prompt = turn['input'][0]['text']", f"""prompt = turn['input'][0]['text']
Path({str(tmp_path / 'prompt')!r}).write_text(prompt)"""))
        with monkeypatch.context() as patch:
            patch.setattr("agent.project_planning.prior_research_for_item", previous)
            first = await start(dispatcher, item, "no-command")
            result = await stopped_run(dispatcher, first)
        assert result["status"] == "COMPLETED", result
        prompt = (tmp_path / "prompt").read_text()
        assert "未设置宿主离线核验命令" in prompt and "自行验证" in prompt
        summary = prompt[prompt.index("已有调研"):]
        assert len(summary) <= 2500 and "保留历史" in summary and "文件有换行" in summary
        assert "ABCDEF" not in summary and "sk-12345678901234567890" not in summary
        assert "未配置宿主独立核验命令" in result["output"]["text"] and "独立核验通过" not in result["output"]["text"]
        run = first["run_id"]
        receipt = store.get_work_item_verification(TENANT, task, run)
        assert receipt.command == "" and receipt.exit_code == 0
        assert git(project, "rev-parse", f"item/{task}/{run}") == receipt.candidate_commit
        evidence = (await _terminal_payload(dispatcher, first))["continuation"]["workspace_changes"]
        assert "+v2" in evidence["diff"]["app.txt"]
        assert "待人工验收" in (await rpc(dispatcher, "work_item_next_action", task_id=task))["result"]["next_action"]
        preview = await rpc(dispatcher, "preview_work_item_version", task_id=task, run_id=run)
        assert (Path(preview["result"]["path"]) / "app.txt").read_text().strip() == "v2"
        assert (project / "app.txt").read_text().strip() == "v2"

        second = await rpc(dispatcher, "continue_work_item", task_id=task, instruction="FIX-LAYOUT")
        assert (await stopped_run(dispatcher, second["result"]))["status"] == "COMPLETED"
        next_run = second["result"]["run_id"]
        assert store.get_work_item_verification(TENANT, task, next_run).base_commit == receipt.candidate_commit
        assert store.get_work_item(TENANT, USER, task).adopted_verification_run_id == next_run
        assert (project / "app.txt").read_text().strip() == "v4"
        reverted = await rpc(dispatcher, "revert_work_item_version", task_id=task, run_id=next_run)
        assert reverted["ok"] and reverted["result"]["adopted_verification_run_id"] == run
        assert (project / "app.txt").read_text().strip() == "v2"
        revised = await rpc(dispatcher, "revise_work_item_goal", task_id=task, workspace_id="project",
                            new_goal="edit second", rewind_run_id=next_run)
        assert store.work_item_base_commit(TENANT, store.get_work_item(TENANT, USER, task)) == receipt.candidate_commit
        assert not revised["result"]["allowed_paths"]
    finally:
        await dispatcher.close()
        store.close()


async def test_goal_update_revokes_only_changed_scope(tmp_path, project):
    service, store = service_at(tmp_path)
    dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
    try:
        store.upsert_workspace(TENANT, "project", path=str(project))
        item = (await rpc(dispatcher, "create_work_item", original_text="scope", workspace_id="project"))["result"]
        task = item["task_id"]
        approved = await rpc(dispatcher, "confirm_work_item", task_id=task, workspace_id="project", goal="scope",
                             allowed_paths=["app.txt"], aelia_managed=True, verification_command="")
        assert approved["ok"]
        unchanged = store.update_work_item(TENANT, USER, task, goal="scope", next_step="note")
        assert unchanged.allowed_paths == ("app.txt",) and unchanged.aelia_managed
        assert not store.list_pending_work_item_actions(TENANT, USER, 10)
        changed = store.update_work_item(TENANT, USER, task, goal="revised", next_step="")
        assert not changed.allowed_paths and not changed.aelia_managed and not changed.verification_command
        assert store.list_pending_work_item_actions(TENANT, USER, 10)[0]["kind"] == "work_item_scope"
        assert not (await rpc(dispatcher, "start_work_item", task_id=task, approved_model="codex"))["ok"]
    finally:
        await dispatcher.close()
        store.close()


@pytest.mark.parametrize("adopt_first", [False, True])
async def test_work_edit_rewinds_git_from_earlier_prompt_without_touching_checkout(tmp_path, project, monkeypatch, adopt_first):
    from tests.test_ha_r1_harness import setup_provider
    setup_provider(monkeypatch, [])
    service, store = service_at(tmp_path)
    dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
    store.upsert_workspace(TENANT, "project", path=str(project))
    calls = []

    async def ask(system, data, *, stage, schema):
        import json
        if stage == "triage":
            return json.dumps(dict(action="plan_directly", project_diagnosis="简单文本项目",
                                   questions=[], research_plan=None, reason="目标明确")), {}
        assert stage == "plan"
        assert not data.get("已有调研") and not data["技能"]
        calls.append(data)
        if len(calls) == 1:
            return '{"applications":{}}', {}
        return ('{"applications":{},"steps":[{"task":"更新文本","check":"内容正确"}],"trial":"查看文本",'
                '"allowed_paths":["app.txt","tests"],"verification_command":"python tests/verify.py"}'), {}

    monkeypatch.setattr("agent.project_planning._ask", ask)
    planned_versions = []

    def fake_profile(root, goal="", **kwargs):
        planned_versions.append((Path(root) / "app.txt").read_text().strip())
        return {"summary": {"total_files": 1, "total_code_lines": 1, "extensions": {".txt": 1},
                            "manifests": [], "has_web_entry": False, "image_assets": [],
                            "full_source_included": True}, "tree": ["app.txt (1L, 2B)"],
                "files": {"app.txt": "v1"}, "omitted_files": []}

    monkeypatch.setattr("agent.project_research.inspect_project_profile", fake_profile)
    monkeypatch.setattr("agent.project_planning.inspect_project_profile", fake_profile)
    baseline = git(project, "rev-parse", "HEAD")
    (project / "app.txt").write_text("my dirty checkout")
    try:
        item = (await rpc(dispatcher, "create_work_item", original_text="produce v2", workspace_id="project"))["result"]
        tid = item["task_id"]
        spec = dict(task_id=tid, research=False, skills=False, examples=False)
        async def planned(text, key, adopt=True):
            response = await rpc(dispatcher, "start_run", request_id=key, request_text=text,
                                 session_id=item["session_id"], origin_planet="sun", metadata={"project_plan":spec})
            assert response["ok"], response
            final = await stopped_run(dispatcher, response["result"])
            assert final["status"] == "COMPLETED", final
            detail = (await rpc(dispatcher, "get_work_item", task_id=tid))["result"]
            assert detail["plan_prompt"] == text and detail["plan_paths"] == ["app.txt","tests"]
            assert not detail["item"]["verification_command"]
            confirmed = await rpc(dispatcher, "confirm_work_item", task_id=tid, workspace_id="project",
                                  goal=detail["plan_text"], allowed_paths=detail["plan_paths"],
                                  verification_command=detail["plan_command"], plan_run_id=detail["plan_run_id"])
            assert confirmed["ok"], confirmed
            handle = await start(dispatcher, item, key + "-execute")
            result = await stopped_run(dispatcher, handle)
            assert result["status"] == "COMPLETED", result
            if adopt:
                adoption = await rpc(dispatcher, "adopt_work_item_version", task_id=tid, verification_run_id=handle["run_id"])
                assert adoption["ok"] and not adoption["result"]["working_commit"], adoption
            return handle["run_id"]

        first = await planned("produce v2", "first", adopt_first)
        assert "上次失败" in calls[1] and len(calls) == 2
        first_commit = store.get_work_item_verification(TENANT, tid, first).candidate_commit
        revised = await rpc(dispatcher, "revise_work_item_goal", task_id=tid, workspace_id="project",
                            new_goal="improve it", improve_run_id=first)
        assert revised["ok"], revised
        assert revised["result"]["adopted_verification_run_id"] == (first if adopt_first else None)
        assert revised["result"]["working_commit"] == ("" if adopt_first else first_commit)
        second = await planned("improve it", "second")
        assert planned_versions == ["v1", "v2"]
        before = (await rpc(dispatcher, "get_work_item", task_id=tid))["result"]
        assert [(r["run_id"], r["prompt"]) for r in before["runs"]] == [(second, "improve it"), (first, "produce v2")]
        assert before["runs"][0]["base_commit"] == first_commit
        for run_id, expected in [(second, first if adopt_first else None), (first, None)]:
            edited = await rpc(dispatcher, "revise_work_item_goal", task_id=tid, workspace_id="project",
                               new_goal="revised prompt", rewind_run_id=run_id)
            assert edited["ok"], edited
            assert edited["result"]["adopted_verification_run_id"] == expected
            assert edited["result"]["working_commit"] == (first_commit if run_id == second and not adopt_first else "")
        current = (await rpc(dispatcher, "get_work_item", task_id=tid))["result"]
        assert not current["plan_run_id"] and not current["item"]["verification_command"]
        assert current["item"]["baseline_commit"] == baseline
        assert len(current["verifications"]) == 2
        assert (project / "app.txt").read_text() == "my dirty checkout"
        assert git(project, "rev-parse", "HEAD") == baseline
    finally:
        await dispatcher.close()
        store.close()


@pytest.mark.parametrize("diverge", [False, True])
def test_apply_and_preview_verified_version(tmp_path, project, diverge):
    import shutil

    async def scenario():
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            store.upsert_workspace(TENANT, "project", path=str(project))
            item = (await rpc(dispatcher, "create_work_item", original_text="Deliver"))["result"]
            await confirm(dispatcher, item, "produce v2")
            baseline = git(project, "rev-parse", "HEAD")
            local = project / "app.txt"
            local.write_text("local edit")
            handle = await start(dispatcher, item, "deliver")
            assert (await stopped_run(dispatcher, handle))["status"] == "COMPLETED"
            task = item["task_id"]
            run = handle["run_id"]
            args = dict(task_id=task, verification_run_id=run, apply_to_workspace=True)
            # Auto-apply safely skips dirty workspace without overwriting local edits
            assert local.read_text() == "local edit"
            assert not store.get_work_item(TENANT, USER, task).adopted_verification_run_id
            dirty = await rpc(dispatcher, "adopt_work_item_version", **args)
            assert "未提交" in dirty["error"]["message"]
            assert local.read_text() == "local edit"
            for _ in range(2):
                preview = await rpc(dispatcher, "preview_work_item_version", task_id=task, run_id=run)
                assert preview["ok"], preview
                path = Path(preview["result"]["path"])
                assert path == project.with_name(project.name + "-preview-" + preview["result"]["commit"][:8])
                assert git(path, "rev-parse", "--abbrev-ref", "HEAD") == "HEAD"
                assert (path / "app.txt").read_text().strip() == "v2"
            shutil.rmtree(path)
            regenerated = await rpc(dispatcher, "preview_work_item_version", task_id=task, run_id=run)
            assert regenerated["result"] == preview["result"]
            assert (path / "app.txt").read_text().strip() == "v2"
            assert not store.get_work_item(TENANT, USER, task).adopted_verification_run_id
            if diverge:
                git(project, "commit", "-am", "local")
                refused = await rpc(dispatcher, "adopt_work_item_version", **args)
                assert "快进" in refused["error"]["message"]
                assert local.read_text() == "local edit"
                assert not store.get_work_item(TENANT, USER, task).adopted_verification_run_id
            else:
                git(project, "restore", "app.txt")
                for _ in range(2):
                    result = await rpc(dispatcher, "adopt_work_item_version", **args)
                    assert result["ok"], result
                    assert result["result"]["baseline_commit"] == baseline
                    assert result["result"]["adopted_verification_run_id"] == run
                    assert git(project, "rev-parse", "HEAD") == preview["result"]["commit"]
                    assert local.read_text().strip() == "v2"
        finally:
            await dispatcher.close()
            store.close()

    asyncio.run(scenario())


def test_create_project_directory(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))

    async def scenario():
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            made = await rpc(dispatcher, "create_directory", parent=str(home), name="新项目")
            assert made["result"]["path"] == str(home / "新项目")
            assert (home / "新项目").is_dir()
            for name in ("新项目", "", "..", ".git", "../x", "x/y", "x\\y"):
                assert not (await rpc(dispatcher, "create_directory", parent=str(home), name=name))["ok"]
            (home / "link").symlink_to(tmp_path)
            assert not (await rpc(dispatcher, "create_directory", parent=str(home / "link"), name="outside"))["ok"]
        finally:
            await dispatcher.close()
            store.close()

    asyncio.run(scenario())


@pytest.mark.parametrize(("status", "first_call"), [
    ("RUNNING", "get_work_item"),
    ("WAITING_USER", "get_work_item"),
    ("CANCELLING", "get_run"),
    ("CREATED", "stop_work_item"),
    ("RUNNING", "continue_work_item"),
])
def test_work_recovers_when_old_lease_expires_after_restart(tmp_path, project, status, first_call):
    from agent.service.contracts import StartRunRequest
    from agent.service.run_projector import encode_request_reference

    async def scenario():
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            store.upsert_workspace(TENANT, "project", path=str(project))
            item = (await rpc(dispatcher, "create_work_item", original_text="Repair"))["result"]
            await confirm(dispatcher, item, "produce v2")
            task, session = item["task_id"], item["session_id"]
            req = StartRunRequest(TENANT, USER, session, "old-request", "produce v2", task_id=task)
            old = store.reserve_service_start(
                TENANT, session, requested_run_id="old-run", request_id=req.request_id,
                request_digest="old", writer_id="old-worker", task_id=task,
                external_reference=encode_request_reference(req, run_id="old-run"),
            )
            if status == "WAITING_USER":
                store.create_approval(TENANT, session, "old-run", "qa", scope=task, action="codex.user_input")
            if status != "CREATED":
                store.save_work_item_progress(TENANT, task, "old-run", {"stage": "coding"},
                                              writer_id="old-worker", fence_token=old.head.current_fence_token)
                store._connection.execute("UPDATE run_heads SET run_status=? WHERE run_id='old-run'", (status,))
        finally:
            await dispatcher.close()
            store.close()

        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            lookup = dict(session_id=session, run_id="old-run")
            sql = []
            store._connection.set_trace_callback(sql.append)
            assert store.converge_orphaned_runs() == 0
            assert (await rpc(dispatcher, "get_run", **lookup))["result"]["status"] == status
            assert (await rpc(dispatcher, "get_work_item", task_id=task))["result"]["runs"][0]["status"] == status
            store._connection.set_trace_callback(None)
            assert not any("BEGIN IMMEDIATE" in statement for statement in sql)

            store._connection.execute("UPDATE run_worker_leases SET expires_at='2000-01-01T00:00:00Z'")
            follow = dict(task_id=task, instruction="produce v2", request_id="next-round")
            if first_call == "get_run":
                result = await rpc(dispatcher, first_call, **lookup)
                assert result["result"]["status"] == "FAILED_TERMINAL"
            elif first_call == "continue_work_item":
                result = await rpc(dispatcher, first_call, **follow)
                assert result["ok"], result
            elif first_call == "stop_work_item":
                result = await rpc(dispatcher, first_call, task_id=task)
                assert result["result"]["cancelled_run_ids"] == []
            else:
                result = await rpc(dispatcher, first_call, task_id=task)
                run = result["result"]["runs"][0]
                assert run["status"] == "FAILED_TERMINAL"
                assert run["progress"]["stage"] == "orphan"

            assert store.get_run_head(TENANT, "old-run", session_id=session).run_status == "FAILED_TERMINAL"
            failed = (await rpc(dispatcher, "get_run", **lookup))["result"]
            if status == "WAITING_USER":
                assert store.get_approval(TENANT, "old-run", "qa").status == "EXPIRED"
            assert failed["failure_summary"]["code"] == "RUN_WORKER_LOST"
            assert "工作进程已中断" in failed["output"]["text"]
            assert failed["failure_summary"]["details"]["failure_detail"] == failed["output"]["text"]
            if status != "CREATED":
                assert "隔离工作树已保留" in failed["output"]["text"]
            if first_call != "continue_work_item":
                result = await rpc(dispatcher, "continue_work_item", **follow)
                assert result["ok"], result
            assert (await stopped_run(dispatcher, result["result"]))["status"] == "COMPLETED"
        finally:
            await dispatcher.close()
            store.close()

    asyncio.run(scenario())


@pytest.mark.parametrize(("installed", "bundled", "override", "expected"), [
    ("0.146.0", "0.180.0-alpha.5.1", "", "bundle"),
    ("mock", "0.180.0", "", "path"),
    (None, "0.180.0", "", "bundle"),
    ("0.146.0", "0.180.0", "/custom/codex", "override"),
    ("0.180.0", "0.180.0-alpha.5.1", "", "path"),
    (None, None, "", "missing"),
])
def test_codex_binary(tmp_path, monkeypatch, installed, bundled, override, expected):
    from agent.service import codex_quota

    cli, app = tmp_path / "codex", tmp_path / "bundled"
    for binary, version in ((cli, installed), (app, bundled)):
        if version:
            output = "mock" if version == "mock" else f"codex-cli {version}"
            binary.write_text(f"#!/bin/sh\necho {output}\necho hit >> {binary.name}.hits\n")
            binary.chmod(0o755)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("TSAGENT_CODEX_BIN", override)
    monkeypatch.setattr(codex_quota, "_BUNDLED_CODEX", (str(app),))
    choice = {"path": str(cli), "bundle": str(app), "override": override, "missing": "codex"}[expected]
    assert codex_quota.codex_binary() == codex_quota.codex_binary() == choice
    if installed == "mock" or override:
        assert not (tmp_path / "bundled.hits").exists()
    if installed and not override:
        assert (tmp_path / "codex.hits").read_text().splitlines() == ["hit"]


async def test_confirmed_questions_dispatch_without_second_plan(tmp_path, project, monkeypatch):
    import json
    from tests.test_ha_r1_harness import setup_provider

    setup_provider(monkeypatch, [])
    question = dict(question="保留哪些记录？", options=["最近一周", "全部"], default="最近一周")
    answers = "- 保留哪些记录？ 全部"
    monkeypatch.setenv("EXPECTED_CLARIFICATION", "### 用户开工前确认\n" + answers)
    stages = []

    async def ask(system, data, *, stage, schema):
        stages.append(stage)
        if stage == "triage":
            return json.dumps(dict(action="plan_directly", project_diagnosis="简单文本项目",
                                   questions=[], research_plan=None, reason="目标明确")), {}
        assert "离线 Node" in system and "questions" in schema["required"]
        return json.dumps(dict(applications={}, steps=[dict(task="更新文本", check="检查值")],
                               trial="读取文本", questions=[question], allowed_paths=["app.txt", "tests"],
                               verification_command="python tests/verify.py")), {}

    monkeypatch.setattr("agent.project_planning._ask", ask)
    service, store = service_at(tmp_path)
    dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
    try:
        store.upsert_workspace(TENANT, "project", path=str(project))
        item = (await rpc(dispatcher, "create_work_item", original_text="produce v2", workspace_id="project"))["result"]
        tid = item["task_id"]
        spec = dict(task_id=tid, research=False, skills=False, examples=False, planner="local")
        plan = await rpc(dispatcher, "start_run", request_text="produce v2", session_id=item["session_id"],
                         origin_planet="sun", metadata={"project_plan": spec})
        final = await stopped_run(dispatcher, plan["result"])
        assert final["status"] == "COMPLETED", final
        detail = (await rpc(dispatcher, "get_work_item", task_id=tid))["result"]
        assert detail["plan_questions"] == [question]
        assert detail["plan_options"]["planner"] == "local"
        assert question["question"] not in detail["plan_text"]
        scope = dict(task_id=tid, workspace_id="project", allowed_paths=detail["plan_paths"],
                     verification_command="", plan_run_id=detail["plan_run_id"],
                     aelia_managed=True, clarifications="  " + answers + "  ")
        stale = await rpc(dispatcher, "confirm_work_item", goal=detail["plan_text"], **{**scope, "plan_run_id": "stale-plan"})
        assert not stale["ok"] and "方案已变更" in stale["error"]["message"]
        blank = await rpc(dispatcher, "confirm_work_item", goal="   ", **scope)
        assert not blank["ok"]
        edited_goal = detail["plan_text"] + "\n- 额外精简：保留原接口"
        confirmed = await rpc(dispatcher, "confirm_work_item", goal=edited_goal, **scope)
        assert confirmed["ok"], confirmed
        assert confirmed["result"]["confirmed_plan_run_id"] == detail["plan_run_id"]
        assert confirmed["result"]["goal"] == edited_goal + "\n\n### 用户开工前确认\n" + answers
        # Original plan text stays immutable in run_outputs
        original_snap = store.read_run_snapshot(TENANT, detail["plan_run_id"])
        assert original_snap.output is not None and original_snap.output.text == detail["plan_text"]
        started = await rpc(dispatcher, "start_work_item", task_id=tid, approved_model="aelia")
        result = await stopped_run(dispatcher, started["result"])
        assert result["status"] == "COMPLETED", result
        assert "未配置宿主独立核验命令" in result["output"]["text"]
        # Direct edited plan does NOT trigger a redundant second Qwen plan
        assert stages == ["triage", "plan"]
        after = (await rpc(dispatcher, "get_work_item", task_id=tid))["result"]
        assert after["runs"][0]["prompt"] == "produce v2"
    finally:
        await dispatcher.close()
        store.close()


@pytest.mark.parametrize("case", ["questions", "once", "session", "decline", "cancel", "stop", "file", "permissions", "crash", "close"])
async def test_interactive_codex(tmp_path, project, monkeypatch, case):
    import json
    from agent.service import codex_work_item
    from agent.runtime_store import DurableStoreError

    stub = tmp_path / "bin/codex"
    monkeypatch.setenv("QA_CASE", case)
    stub.write_text(stub.read_text().replace("# before changes", r'''
case = os.environ["QA_CASE"]
send(id=77, method="unsupported/request", params={})
assert receive()["error"]["code"] == -32601
method = {"questions":"tool/requestUserInput", "file":"fileChange/requestApproval",
          "permissions":"permissions/requestApproval"}.get(case, "commandExecution/requestApproval")
params = {"command":"npm install", "cwd":os.getcwd(), "reason":"test", "turnId":"t"}
if case == "questions":
    params["questions"] = [{"id":"q", "question":"choose"}, {"id":"s", "question":"secret", "isSecret":True}]
if case == "permissions":
    params["permissions"] = {"network":{"enabled":True}}
send(id="r", method="item/"+method, params=params)
if case == "crash":
    time.sleep(.2)
    sys.exit(7)
reply = receive()
if case != "stop":
    assert reply["id"] == "r"
    result = reply["result"]
    if case == "questions":
        assert result == {"answers":{"q":{"answers":["blue"]}, "s":{"answers":["private-choice"]}}}
        notify("item/completed", item={"type":"agentMessage","text":"private-choice"})
    elif case == "permissions":
        assert result == {"permissions":params["permissions"], "scope":"session"}
    else:
        assert result["decision"] == {"once":"accept","file":"accept","session":"acceptForSession",
                                      "decline":"decline","cancel":"cancel"}[case]
if case in ("stop","cancel"):
    if case == "cancel":
        reply=receive()
    assert reply["method"] == "turn/interrupt" and reply["params"]["turnId"] == "t"
    Path(os.environ["FIXTURE_CODEX_PID"]).write_text("interrupted")
    sys.exit(0)
'''))
    service, store = service_at(tmp_path)
    dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
    try:
        store.upsert_workspace(TENANT, "project", path=str(project))
        item = (await rpc(dispatcher, "create_work_item", original_text="Fix the fixture"))["result"]
        task = item["task_id"]
        await confirm(dispatcher, item, "produce v2")
        if case == "questions":
            monkeypatch.setattr(codex_work_item, "CODEX_TIMEOUT_SECONDS", 1.5)
        handle = await start(dispatcher, item, "interactive")
        ids = dict(session_id=handle["session_id"], run_id=handle["run_id"])
        async with asyncio.timeout(10):
            while True:
                snap = (await rpc(dispatcher, "get_run", **ids))["result"]
                if snap["status"] == "WAITING_USER":
                    break
                assert snap["status"] in ("CREATED", "RUNNING"), snap.get("output")
                await asyncio.sleep(.02)
        card, = (await rpc(dispatcher, "list_approvals", **ids, status="PENDING"))["result"]
        pending = await rpc(dispatcher, "list_pending_items", session_id="s")
        assert any(row["task_id"] == task and row["kind"] == "approval" for row in pending["result"])
        if case == "close":
            await asyncio.wait_for(dispatcher.close(), 3)
            assert store.get_approval(TENANT, ids["run_id"], card["approval_id"]).status == "EXPIRED"
            assert store.get_run_head(TENANT, ids["run_id"]).run_status == "CANCELLED"
            return
        if case == "stop":
            await rpc(dispatcher, "stop_work_item", task_id=task)
        elif case != "crash":
            response = {"mode": "session" if case == "permissions" else case}
            if case == "questions":
                await asyncio.sleep(1.6)
                response = {"answers":{"q":{"answers":["blue"]}, "s":{"answers":["private-choice"]}}}
            args = dict(**ids, approval_id=card["approval_id"], decision="deny" if case in ("decline","cancel") else "approve", response=response)
            decided = await rpc(dispatcher, "decide_approval", **args)
            assert decided["ok"], decided.get("error")
            assert "private-choice" not in str(decided)
            assert (await rpc(dispatcher, "decide_approval", **args))["ok"]
            with pytest.raises(DurableStoreError):
                store.decide_approval(TENANT, ids["run_id"], card["approval_id"], decision=decided["result"]["status"],
                                      decided_by=USER, response_json='{"different":true}')
        final = await stopped_run(dispatcher, handle)
        if case in ("stop", "cancel"):
            assert final["status"] == "CANCELLED", final["output"]
            assert (tmp_path / "codex.pid").read_text() == "interrupted"
        elif case == "crash":
            assert final["status"] == "FAILED_TERMINAL"
        else:
            assert final["status"] == "COMPLETED", final["output"]
            assert store.get_work_item_verification(TENANT, task, ids["run_id"]).exit_code == 0
        assert not (await rpc(dispatcher, "list_approvals", **ids, status="PENDING"))["result"]
        events = await rpc(dispatcher, "read_events", **ids, after_sequence=0, limit=100)
        assert "private-choice" not in json.dumps(events)
    finally:
        await rpc(dispatcher, "stop_work_item", task_id=task)
        await dispatcher.close()
        store.close()


@pytest.mark.parametrize("resume", ["same", "missing"])
async def test_plain_reply_continues_codex_thread(tmp_path, project, monkeypatch, resume):
    stub = tmp_path / "bin/codex"
    stub.write_text(stub.read_text().replace("# before changes", r'''
if "选 A" not in prompt:
    finish("A 蓝色还是 B 黄色？")
    sys.exit(0)
if os.getenv("EXPECT_THREAD") == "missing":
    assert "蓝色" in prompt
'''))
    service, store = service_at(tmp_path)
    dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
    try:
        store.upsert_workspace(TENANT, "project", path=str(project))
        item = (await rpc(dispatcher, "create_work_item", original_text="Fix the fixture"))["result"]
        await confirm(dispatcher, item, "produce v2")
        first = await stopped_run(dispatcher, await start(dispatcher, item, "ask"))
        assert first["status"] == "COMPLETED" and "蓝色" in first["output"]["text"]
        state = store.work_item_progress(TENANT, item["task_id"])[first["run_id"]]
        assert state["stage"] == "awaiting_reply" and state["codex_thread_id"] == "offline-thread"
        assert not store.list_work_item_verifications(TENANT, item["task_id"])
        monkeypatch.setenv("EXPECT_THREAD", resume)
        second = await rpc(dispatcher, "continue_work_item", task_id=item["task_id"], instruction="选 A")
        result = await stopped_run(dispatcher, second["result"])
        assert result["status"] == "COMPLETED", result["output"]
    finally:
        await dispatcher.close()
        store.close()


def test_sqlite_migrates_confirmed_plan_run_id_on_legacy_db(tmp_path):
    import sqlite3
    from agent.runtime_store.sqlite import SqliteRuntimeStore

    db_path = tmp_path / "legacy.db"
    store = SqliteRuntimeStore.open(db_path)
    store.close()
    # Simulate a pre-Batch-2 database missing confirmed_plan_run_id
    with sqlite3.connect(db_path) as con:
        cols = [r[1] for r in con.execute("PRAGMA table_info(work_items)")]
        assert "confirmed_plan_run_id" in cols
        keep = [c for c in cols if c != "confirmed_plan_run_id"]
        con.execute("ALTER TABLE work_items RENAME TO work_items_old")
        con.execute(
            "CREATE TABLE work_items ("
            "tenant_id TEXT NOT NULL, user_id TEXT NOT NULL, task_id TEXT NOT NULL, "
            "request_id TEXT NOT NULL, original_text TEXT NOT NULL, goal TEXT NOT NULL DEFAULT '', "
            "next_step TEXT NOT NULL DEFAULT '', adopted_verification_run_id TEXT, "
            "created_at TEXT NOT NULL, updated_at TEXT NOT NULL, "
            "baseline_commit TEXT NOT NULL DEFAULT '', repository_root TEXT NOT NULL DEFAULT '', "
            "scope_requested INTEGER NOT NULL DEFAULT 0, aelia_managed INTEGER NOT NULL DEFAULT 0, "
            "working_commit TEXT NOT NULL DEFAULT '', allowed_paths_json TEXT NOT NULL DEFAULT '[]', "
            "verification_command TEXT NOT NULL DEFAULT '', PRIMARY KEY (tenant_id, task_id))"
        )
        con.execute("DROP TABLE work_items_old")
    reopened = SqliteRuntimeStore.open(db_path)
    try:
        item = reopened.create_work_item(TENANT, USER, "migrated", "hello")
        assert item.confirmed_plan_run_id == ""
    finally:
        reopened.close()


@pytest.mark.parametrize("mode", ["unmodified", "edited", "clarified", "uncovered", "unavailable"])
def test_visual_review_drops_stale_criteria_when_user_edited_plan(tmp_path, project, monkeypatch, mode):
    from PIL import Image
    from agent import visual_review

    (project / "index.html").write_text("<html>original</html>")
    git(project, "add", "index.html")
    git(project, "commit", "-qm", "web-init")
    stub = tmp_path / "bin" / "codex"
    stub.write_text(stub.read_text().replace(
        "    Path('app.txt').write_text(value",
        "    Path('index.html').write_text(value)\n    Path('app.txt').write_text(value",
    ))

    async def ask(system, data, *, stage, schema, **kwargs):
        if stage == "skills":
            return '{"skills":[],"public_skill":"","facts":[]}', {}
        if stage == "plan":
            return (
                '{"goal":"produce v2","applications":{},"steps":[{"task":"produce v2 增加顶部状态栏","check":"verify"}],'
                '"trial":"open","visual_criteria":["必须展示顶部状态栏"],'
                '"visual_check_actions":[{"kind":"click","target":"#status-bar","wait_ms":300}]}'
            ), {}
        return '{"action":"dispatch","reason":"ok","brief":"produce v2"}', {}

    seen: list[dict] = []

    async def spy_review(
        base_root, candidate_root, output_dir, *, goal, base_commit, candidate_commit,
        visual_criteria=(), visual_check_actions=None, **kwargs,
    ):
        assert (project / "index.html").read_text() == "<html>original</html>"
        seen.append({
            "goal": goal,
            "visual_criteria": list(visual_criteria),
            "visual_check_actions": list(visual_check_actions or ()),
        })
        output_dir.mkdir(parents=True, exist_ok=True)
        for name in ("before-initial.png", "before-active.png", "after-initial.png", "after-active.png"):
            Image.new("RGB", (40, 30), "gray").save(output_dir / name)
        return visual_review.VisualReviewResult(
            status={"unavailable": "skipped", "uncovered": "uncovered"}.get(mode, "pass"), summary="ok",
            screenshots={"before_initial": "before-initial.png", "before_active": "before-active.png",
                         "after_initial": "after-initial.png", "after_active": "after-active.png"},
            base_commit=base_commit, candidate_commit=candidate_commit, model="local_vision",
        )

    monkeypatch.setattr("agent.project_planning._ask", ask)
    monkeypatch.setattr(visual_review, "review_visual_candidate", spy_review)

    async def scenario():
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            store.upsert_workspace(TENANT, "project", path=str(project))
            item = (await rpc(dispatcher, "create_work_item", original_text="美化游戏"))["result"]
            plan_run = await rpc(
                dispatcher, "start_run", session_id=item["session_id"], origin_planet="sun",
                request_text="规划", metadata={"project_plan": {"task_id": item["task_id"]}},
            )
            assert (await stopped_run(dispatcher, plan_run["result"]))["status"] == "COMPLETED"
            detail = (await rpc(dispatcher, "get_work_item", task_id=item["task_id"]))["result"]
            orig_plan = detail["plan_text"]
            confirmed_goal = "produce v2\n不要顶部状态栏，只要干净主界面" if mode == "edited" else orig_plan
            clarifications = "- 补充方向 — 取消顶部状态栏，不要渲染它" if mode == "clarified" else ""
            confirmed = await rpc(
                dispatcher, "confirm_work_item", task_id=item["task_id"], workspace_id="project",
                goal=confirmed_goal, allowed_paths=["."], verification_command="python tests/verify.py",
                aelia_managed=True, plan_run_id=plan_run["result"]["run_id"], clarifications=clarifications,
            )
            assert confirmed["ok"], confirmed
            first = (await rpc(
                dispatcher, "start_work_item", task_id=item["task_id"], request_id="run-1", approved_model="aelia",
            ))["result"]
            assert (await stopped_run(dispatcher, first))["status"] == "COMPLETED"
            async with asyncio.timeout(20):
                while service._runs:
                    await asyncio.sleep(0.05)
            assert len(seen) == 1
            if mode in ("uncovered", "unavailable"):
                assert (project / "index.html").read_text() == "<html>original</html>"
                states = store.work_item_progress(TENANT, item["task_id"])
                assert len(states) == 2 and any(x.get("decision") == "uncovered" for x in states.values())
                assert not store.get_work_item(TENANT, USER, item["task_id"]).adopted_verification_run_id
            else:
                assert (project / "index.html").read_text().strip() == "v2"
            if mode == "edited":
                assert "不要顶部状态栏" in seen[0]["goal"]
                assert seen[0]["visual_criteria"] == []
                assert seen[0]["visual_check_actions"] == []
            elif mode == "clarified":
                assert "取消顶部状态栏" in seen[0]["goal"]
                assert seen[0]["visual_criteria"] == []
                assert seen[0]["visual_check_actions"] == []
            else:
                assert seen[0]["visual_criteria"] == ["必须展示顶部状态栏"]
                assert seen[0]["visual_check_actions"] == [{"kind": "click", "target": "#status-bar", "wait_ms": 300}]
        finally:
            await dispatcher.close()
            store.close()

    asyncio.run(scenario())


def test_revert_work_item_version_guards_dirty_and_continues_from_reverted_base(tmp_path, project):
    async def scenario():
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            store.upsert_workspace(TENANT, "project", path=str(project))
            item = (await rpc(dispatcher, "create_work_item", original_text="Auto apply & revert"))["result"]
            await confirm(dispatcher, item, "produce v2")
            baseline = git(project, "rev-parse", "HEAD")

            first = await start(dispatcher, item, "r1")
            assert (await stopped_run(dispatcher, first))["status"] == "COMPLETED"
            task = item["task_id"]
            r1 = first["run_id"]
            assert (project / "app.txt").read_text().strip() == "v2"
            assert store.get_work_item(TENANT, USER, task).adopted_verification_run_id == r1

            # Refuses revert when workspace has uncommitted user edits
            (project / "app.txt").write_text("user edit")
            dirty = await rpc(dispatcher, "revert_work_item_version", task_id=task, run_id=r1)
            assert not dirty["ok"] and "未提交" in dirty["error"]["message"]
            assert (project / "app.txt").read_text() == "user edit"
            git(project, "restore", "app.txt")

            # Clean revert restores baseline on disk and clears adopted_verification_run_id
            reverted = await rpc(dispatcher, "revert_work_item_version", task_id=task, run_id=r1)
            assert reverted["ok"], reverted
            assert reverted["result"]["adopted_verification_run_id"] is None
            assert git(project, "rev-parse", "HEAD") == baseline
            assert (project / "app.txt").read_text().strip() == "v1"

            # Continuing after revert starts from reverted baseline (v1), NOT the reverted candidate (v2)
            cont = await rpc(dispatcher, "continue_work_item", task_id=task, instruction="produce v2 again")
            assert cont["ok"], cont
            assert (await stopped_run(dispatcher, cont["result"]))["status"] == "COMPLETED"
            r2_receipt = store.get_work_item_verification(TENANT, task, cont["result"]["run_id"])
            assert r2_receipt.base_commit == baseline
            assert (project / "app.txt").read_text().strip() == "v2"
        finally:
            await dispatcher.close()
            store.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("case", ["confirmed", "changed", "tampered", "lesson"])
async def test_first_turn_plan_references(tmp_path, project, monkeypatch, case):
    import json
    from PIL import Image
    from tests.test_ha_r1_harness import setup_provider

    setup_provider(monkeypatch, [])
    if case == "lesson":
        from tests.test_project_assets import make_library
        make_library(tmp_path / "library")
        monkeypatch.setenv("TSAGENT_ASSET_LIBRARY", str(tmp_path / "library"))
        monkeypatch.setattr("agent.memory.long_term.recall_failure_lessons", lambda *args, **kwargs: [
            dict(error_signature="fixture-marker", fix_summary="keep dependencies")])
    folder = project / "references" / "codex"
    folder.mkdir(parents=True)
    for name, color in [("a", "red"), ("b", "blue")]:
        Image.new("RGB", (40, 40), color).save(folder / f"{name}.png")
    Image.new("RGB", (40, 40), "yellow").save(folder.parent / "private.png")
    git(project, "add", "references")
    git(project, "commit", "-qm", "references")

    async def vision(raw, *args, **kwargs):
        with Image.open(io.BytesIO(raw)) as im:
            red, _, blue = im.getpixel((0, 0))
        return dict(relevance="同类界面" if blue else "仅风格", scene="取书预约", decision="借鉴",
                    observation="蓝色布局" if blue else "朱印" if red else "手绘",
                    reason="重点明确", check="操作突出"), {}

    async def ask(system, data, *, stage, schema):
        if stage == "triage":
            return json.dumps(dict(action="research_and_plan", project_diagnosis="已有样例",
                                   questions=[], research_plan=dict(public_topic="预约", goals=["层次"],
                                   search_angles=["信息架构"], acceptance_criteria=["易读"]), reason="方向明确")), {}
        if stage == "assignment":
            return '{"action":"dispatch","reason":"已确认"}', {}
        assert "art_direction" in system
        proposal = dict(applications={}, steps=[dict(task="更新文本", check="检查值")],
                        art_direction="以字重突出主操作", allowed_paths=["app.txt", "tests"])
        if case == "lesson":
            proposal["asset_ids"] = list(data["本地可分发素材"])
        return json.dumps(dict(action="plan", proposal=proposal)), {}

    async def offline(*args, **kwargs):
        return ""

    monkeypatch.setattr("agent.work_item_chat.WorkItemChat.research", offline)
    monkeypatch.setattr("agent.project_research.local_vision", vision)
    monkeypatch.setattr("agent.project_planning._ask", ask)
    stub = tmp_path / "bin/codex"
    stub.write_text(stub.read_text().replace("# before changes", f"""
images = [Path(i["path"]) for i in turn["input"] if i["type"] == "localImage"]
assert len(images) == {2 if case in ("confirmed", "lesson") else 0}
if {case == "lesson"}:
    assert "fixture-marker" in prompt
    assert Path("assets/sun/tile.png").exists()
    Path("assets/main.css").write_text("body{{background:url(sun/tile.png)}}")
if images:
    assert "附图 1（同类界面）蓝色布局" in prompt and "附图 2（仅风格）朱印" in prompt
    for img, name in zip(images, ["b", "a"]):
        assert img.read_bytes() == Path("references/codex", name + ".png").read_bytes()
        assert img.parent.parent == Path.cwd().parent
assert 'private.png' not in prompt
"""))
    service, store = service_at(tmp_path)
    dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
    try:
        store.upsert_workspace(TENANT, "project", path=str(project))
        item = (await rpc(dispatcher, "create_work_item", original_text="produce v2", workspace_id="project"))["result"]
        tid = item["task_id"]
        spec = dict(task_id=tid, research=False, skills=False, examples=True, planner="local")
        plan = await rpc(dispatcher, "start_run", request_text="produce v2", session_id=item["session_id"],
                         origin_planet="sun", metadata={"project_plan": spec})
        final = await stopped_run(dispatcher, plan["result"])
        assert final["status"] == "COMPLETED", final
        detail = (await rpc(dispatcher, "get_work_item", task_id=tid))["result"]
        plan_id = detail["plan_run_id"]
        assert "以字重突出主操作" in detail["plan_text"]
        refs = store.work_item_plan_proposal(TENANT, plan_id)["reference_images"]
        assert [r["source"] for r in refs] == ["references/codex/b.png", "references/codex/a.png"]
        if case == "tampered":
            for ref in refs:
                (Path(store.path).parent / "plan-references" / plan_id / (ref["sha256"] + ".png")).write_bytes(b"other")
        confirmed = await rpc(dispatcher, "confirm_work_item", task_id=tid, workspace_id="project",
                              goal=detail["plan_text"], clarifications="改成黑白" if case == "changed" else "",
                              allowed_paths=["app.txt", "tests", "assets"] if case == "lesson" else ["app.txt", "tests"],
                              verification_command="python tests/verify.py" if case == "lesson" else "",
                              plan_run_id=plan_id, aelia_managed=True)
        assert confirmed["ok"], confirmed
        started = await rpc(dispatcher, "start_work_item", task_id=tid, approved_model="aelia")
        result = await stopped_run(dispatcher, started["result"])
        assert result["status"] == "COMPLETED", result["output"]["text"]
    finally:
        await dispatcher.close()
        store.close()


@pytest.mark.parametrize("case", ["clarified", "godot"])
async def test_required_trial_cannot_adopt_or_rework_without_evidence(tmp_path, project, monkeypatch, case):
    import json
    from agent import visual_review as vr

    entry = "project.godot" if case == "godot" else "index.html"
    (project / entry).write_text("original")
    git(project, "add", entry)
    git(project, "commit", "-qm", "original")
    stub = tmp_path / "bin/codex"
    marker = "    Path('app.txt').write_text(value"
    stub.write_text(stub.read_text().replace(marker, f"    Path('{entry}').write_text(value)\n" + marker))
    seen = []

    async def ask(system, data, *, stage, **kwargs):
        if stage == "skills":
            return '{"skills":[],"public_skill":"","facts":[]}', {}
        if stage == "plan":
            return json.dumps(dict(applications={}, steps=[dict(task="produce v2", check="verify")],
                                   visual_criteria=["顶部状态栏"], visual_check_actions=[
                                       dict(kind="reload", expect="Start")])), {}
        return '{"action":"dispatch","reason":"ok","brief":"produce v2"}', {}

    async def capture(root, *args, actions, **kwargs):
        seen.append(actions[0]["kind"])
        return vr.CaptureTelemetry(error="Godot 驱动不支持浏览器刷新，未覆盖本步")

    async def skipped(base, candidate, out, **kwargs):
        seen.append((kwargs["goal"], kwargs["visual_criteria"], kwargs["visual_check_actions"]))
        return vr.VisualReviewResult(status="skipped", summary="不可用", base_commit=kwargs["base_commit"],
                                     candidate_commit=kwargs["candidate_commit"])

    monkeypatch.setattr("agent.project_planning._ask", ask)
    if case == "godot":
        monkeypatch.setattr(vr, "capture_godot_states", capture)
    else:
        monkeypatch.setattr(vr, "review_visual_candidate", skipped)
    service, store = service_at(tmp_path)
    dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
    try:
        store.upsert_workspace(TENANT, "project", path=str(project))
        item = (await rpc(dispatcher, "create_work_item", original_text="美化游戏"))["result"]
        tid = item["task_id"]
        plan = await rpc(dispatcher, "start_run", session_id=item["session_id"], origin_planet="sun",
                         request_text="规划", metadata={"project_plan": {"task_id": tid}})
        assert (await stopped_run(dispatcher, plan["result"]))["status"] == "COMPLETED"
        detail = (await rpc(dispatcher, "get_work_item", task_id=tid))["result"]
        reply = "保留顶部状态栏，必须完成视觉检查" if case == "clarified" else ""
        confirmed = await rpc(dispatcher, "confirm_work_item", task_id=tid, workspace_id="project",
                              goal=detail["plan_text"], allowed_paths=["."], verification_command="python tests/verify.py",
                              aelia_managed=True, plan_run_id=detail["plan_run_id"], clarifications=reply)
        assert confirmed["ok"], confirmed
        run = (await rpc(dispatcher, "start_work_item", task_id=tid, approved_model="aelia"))["result"]
        result = await stopped_run(dispatcher, run)
        assert result["status"] == "COMPLETED", result
        async with asyncio.timeout(20):
            while service._runs:
                await asyncio.sleep(0.05)
        if case == "godot":
            assert seen == ["reload"]
        else:
            assert len(seen) == 1 and reply in seen[0][0] and seen[0][1:] == ([], [])
        states = store.work_item_progress(TENANT, tid)
        assert len(states) == 2 and any(s.get("decision") == "uncovered" for s in states.values()), states
        assert sum(s["calls"] for s in states.values()) == 1
        assert (project / entry).read_text() == "original" and (project / "app.txt").read_text() == "v1\n"
        assert not store.get_work_item(TENANT, USER, tid).adopted_verification_run_id
        manual = await rpc(dispatcher, "adopt_work_item_version", task_id=tid, verification_run_id=run["run_id"],
                           apply_to_workspace=True)
        assert manual["ok"], manual
        assert manual["result"]["adopted_verification_run_id"] == run["run_id"]
        assert (project / entry).read_text().strip() == "v2"
    finally:
        await dispatcher.close()
        store.close()
