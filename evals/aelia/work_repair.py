"""Live decision and Git verification, with only the paid coding executable replaced by a fixture.

Run explicitly with python -m pytest -s evals/aelia/work_repair.py and the local Qwen endpoint.
"""
import asyncio
import io
import shutil

import pytest

from agent.service.local_sidecar.dispatcher import SidecarDispatcher
from tests.conftest import codex_quota
from tests.test_codex_work_item import git, project
from tests.test_work_items import TENANT, rpc, service_at


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["version", "quoted_error", "service_down"])
async def test_live_work_repair(tmp_path, project, codex_quota, monkeypatch, case):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("OPENAI_API_KEY", "")
    stub = tmp_path / "bin/codex"
    assert shutil.which("codex") == str(stub)
    stub.write_text(stub.read_text().replace("elif 'produce v3' in prompt:", "elif 'app.txt' in prompt:"))
    (project / "app.txt").write_text("v2\n")
    verify = project / "tests/verify.py"
    if case == "quoted_error":
        verify.write_text(verify.read_text().replace("bad candidate", "expected ConnectError: bad candidate"))
    elif case == "service_down":
        verify.write_text("raise ConnectionError('external test server unavailable: connection refused')\n")
    git(project, "commit", "-qam", "project baseline")
    service, store = service_at(tmp_path)
    dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
    try:
        store.upsert_workspace(TENANT, "project", path=str(project))
        prompt = "请把 app.txt 中的版本号从 v2 升级到 v4。保留末尾换行，确保现有的离线检查通过。"
        item = (await rpc(dispatcher, "create_work_item", original_text=prompt))["result"]
        tid = item["task_id"]
        approved = await rpc(dispatcher, "confirm_work_item", task_id=tid, goal=prompt, workspace_id="project",
                             allowed_paths=["app.txt", "tests/test_extra.py"], verification_command="python tests/verify.py",
                             aelia_managed=True)
        assert approved["ok"], approved
        run = await rpc(dispatcher, "start_work_item", task_id=tid, approved_model="aelia")
        assert run["ok"], run
        async with asyncio.timeout(420):
            while service._runs:
                await asyncio.sleep(.2)
        detail = (await rpc(dispatcher, "get_work_item", task_id=tid))["result"]
        print(case, prompt)
        for attempt in reversed(detail["runs"]):
            events = await rpc(dispatcher, "read_events", session_id=item["session_id"], run_id=attempt["run_id"],
                               after_sequence=0, limit=100)
            print(attempt["status"], attempt["progress"].get("detail", ""))
            for event in events["result"]:
                if event["event_type"] == "project.assignment":
                    print(event["payload"]["action"], event["payload"]["reason"])
        assert git(project, "show", "HEAD:app.txt") == "v2"
        assert not detail["item"]["adopted_verification_run_id"]
        second, first = detail["runs"]
        if case == "service_down":
            assert first["progress"]["baseline_exit_code"] == 1
            assert len(detail["verifications"]) == 1 and detail["verifications"][0]["exit_code"] != 0
            assert second["progress"]["error"] == "AELIA_NEEDS_DECISION"
            assert second["progress"]["calls"] == 0
            return
        assert first["progress"]["baseline_exit_code"] == 0
        fixed, failed = detail["verifications"]
        assert failed["exit_code"] != 0 and fixed["exit_code"] == 0
        assert detail["runs"][0]["progress"]["source"] == failed["candidate_commit"]
        assert git(project, "show", f"{fixed['candidate_commit']}:app.txt") == "v4"
    finally:
        await dispatcher.close()
        store.close()
