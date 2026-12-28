"""Work item persistence and adoption through the local service contract."""

import asyncio
import io
import json
import threading
from pathlib import Path

import pytest

from agent.runtime_store import DurableStoreError, SqliteRuntimeStore, StoreErrorCode
from agent.service.local_protocol import LocalRpcRequest, encode_response
from agent.service.local_sidecar.dispatcher import SidecarDispatcher
from tests.test_ha_r1_harness import service_at


TENANT = "ha-tenant"
USER = "ha-user"


async def rpc(dispatcher, method, **params):
    request = LocalRpcRequest.from_dict({
        "id": method,
        "method": method,
        "params": {"tenant_id": TENANT, "user_id": USER, "request_id": method, **params},
    })
    return json.loads(encode_response(await dispatcher.dispatch(request)))


def test_slow_folder_picker_does_not_block_health(tmp_path, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    folder = tmp_path / "picker"
    (folder / "Example").mkdir(parents=True)
    iterdir = Path.iterdir

    def slow_read(path):
        if path == folder:
            entered.set()
            release.wait(2)
        return iterdir(path)

    async def scenario():
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        monkeypatch.setattr(Path, "iterdir", slow_read)
        listing = asyncio.create_task(rpc(dispatcher, "list_directory", path=str(folder)))
        try:
            assert await asyncio.to_thread(entered.wait, 1)
            health = await dispatcher.dispatch(LocalRpcRequest.from_dict({"id": "check", "method": "health", "params": {}}))
            assert health.to_dict()["result"]["service"] == "ready"
            assert not listing.done(), "health had to wait for the directory scan"
            release.set()
            assert (await listing)["result"]["dirs"] == ["Example/"]
        finally:
            release.set()
            await listing
            await dispatcher.close()
            store.close()

    asyncio.run(scenario())


def test_capture_creates_one_task_and_session_per_item(tmp_path):
    async def scenario():
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            first = await rpc(dispatcher, "create_work_item", original_text=" 记下原话\n")
            item = first["result"]
            assert item["original_text"] == " 记下原话\n"
            assert await rpc(dispatcher, "create_work_item", original_text=" 记下原话\n") == first
            conflict = await rpc(dispatcher, "create_work_item", original_text="另一件事")
            assert conflict["error"]["code"] == "IDEMPOTENCY_CONFLICT"
            second = (await rpc(
                dispatcher, "create_work_item", request_id="second", original_text="另一件事",
            ))["result"]
            assert second["session_id"] != item["session_id"]
            assert store.connection.execute("SELECT COUNT(*) FROM session_heads").fetchone()[0] == 2
            root = store.get_task_head(TENANT, item["task_id"])
            assert root.session_id == item["session_id"]
            assert root.origin_planet == "sun"
            assert not root.parent_task_id
            assert store.list_participants(TENANT, root.session_id)[0].role == "owner"

            modified = (await rpc(
                dispatcher, "update_work_item", task_id=root.task_id,
                goal="修复任务详情", next_step="加离线回归",
            ))["result"]
            assert modified["goal"] == "修复任务详情"
            assert modified["next_step"] == "加离线回归"
            assert modified["original_text"] == item["original_text"]
            for scope in ({"user_id": "another-user"}, {"tenant_id": "another-tenant"}):
                assert (await rpc(dispatcher, "list_work_items", **scope))["result"] == []
                error = await rpc(dispatcher, "get_work_item", task_id=root.task_id, **scope)
                assert error["error"]["code"] == "WORK_ITEM_NOT_FOUND"
                error = await rpc(
                    dispatcher, "update_work_item", task_id=root.task_id, goal="改掉", next_step="", **scope,
                )
                assert error["error"]["code"] == "WORK_ITEM_NOT_FOUND"
            assert (await rpc(dispatcher, "list_work_items"))["result"] == [modified, second]
            rejected = await rpc(dispatcher, "delete_session", session_id=root.session_id)
            assert rejected["error"]["code"] == "INVALID_REQUEST"
            assert (await rpc(dispatcher, "get_work_item", task_id=root.task_id))["result"]["item"] == modified
        finally:
            await dispatcher.close()
            store.close()

    asyncio.run(scenario())


def test_item_and_delegated_sessions_stay_off_the_session_list(tmp_path):
    async def scenario():
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            store.ensure_session(TENANT, "chat", USER, role="owner", planet="sun")
            item = (await rpc(dispatcher, "create_work_item", original_text="想法"))["result"]
            store.ensure_session(
                TENANT, f"chat:subtask:{item['task_id']}", USER, role="owner", planet="mars",
            )
            listed = (await rpc(dispatcher, "list_sessions", limit=1))["result"]
            assert [entry["session_id"] for entry in listed] == ["chat"]
        finally:
            await dispatcher.close()
            store.close()

    asyncio.run(scenario())


def test_inbox_separates_reading_a_result_from_adopting_its_commit(tmp_path):
    async def scenario():
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())

        async def pending(**scope):
            reply = await rpc(dispatcher, "list_pending_items", session_id="omni", **scope)
            assert reply["ok"], reply
            return [(x["kind"], x["task_id"], x["run_id"]) for x in reply["result"]]

        try:
            item = (await rpc(dispatcher, "create_work_item", original_text="Investigate the parser"))["result"]
            task = item["task_id"]
            assert await pending() == []
            begun = await rpc(dispatcher, "request_work_item_scope", task_id=task)
            assert begun["result"]["scope_requested"] and not store.list_work_item_runs(TENANT, task)
            assert await pending() == [("work_item_scope", task, "")]
            store.upsert_workspace(TENANT, "repo", path=str(tmp_path))
            store.confirm_work_item(TENANT, USER, task, workspace_id="repo", registered_path=str(tmp_path),
                                    repository_root=str(tmp_path), baseline_commit="1" * 40, goal="Fix parsing",
                                    allowed_paths=("parser.py",), verification_command="pytest")
            assert (await rpc(dispatcher, "get_work_item", task_id=task))["result"]["item"]["workspace_id"] == "repo"
            assert await pending() == []
            child = (await rpc(dispatcher, "create_task", session_id=item["session_id"], parent_task_id=task, origin_planet="mars"))["result"]
            for run, status in [("v2", "COMPLETED"), ("v3", "FAILED_TERMINAL"), ("v4", "RUNNING")]:
                store.initialize_run(TENANT, "child-session", run, request_id=run, task_id=child["task_id"], run_status=status)
            store.record_work_item_verification(TENANT, task, "v2", base_commit="1" * 40,
                                                candidate_commit="2" * 40, command="pytest", exit_code=0)
            assert set(await pending()) == {("work_item_result", task, "v2"), ("work_item_result", task, "v3")}
            assert await pending(user_id="someone-else") == []
            assert await pending(tenant_id="other-tenant") == []
            wrong_owner = await rpc(dispatcher, "review_work_item_result", task_id=task, run_id="v3", user_id="someone-else")
            assert wrong_owner["error"]["code"] == "WORK_ITEM_NOT_FOUND"
            active = await rpc(dispatcher, "review_work_item_result", task_id=task, run_id="v4")
            assert active["error"]["code"] == "INVALID_REQUEST"
            other = (await rpc(dispatcher, "create_work_item", original_text="Different target", request_id="other"))["result"]
            misplaced = await rpc(dispatcher, "review_work_item_result", task_id=other["task_id"], run_id="v3")
            assert misplaced["error"]["code"] == "INVALID_REQUEST"
            assert (await rpc(dispatcher, "adopt_work_item_version", task_id=task, verification_run_id="v2"))["ok"]
            reviewed = await rpc(dispatcher, "review_work_item_result", task_id=task, run_id="v3")
            assert reviewed["result"]["adopted_verification_run_id"] == "v2"
        finally:
            await dispatcher.close()
            store.close()
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            assert await pending() == []
            assert (await rpc(dispatcher, "get_work_item", task_id=task))["result"]["item"]["adopted_verification_run_id"] == "v2"
        finally:
            await dispatcher.close()
            store.close()
    asyncio.run(scenario())


def test_failed_item_insert_rolls_back_the_task_session_and_owner(tmp_path):
    with SqliteRuntimeStore.open(tmp_path / "runtime.sqlite") as store:
        store.connection.execute("""
            CREATE TRIGGER fail_work_item BEFORE INSERT ON work_items
            BEGIN SELECT RAISE(ABORT, 'injected work item insert failure'); END;
        """)
        with pytest.raises(DurableStoreError) as error:
            store.create_work_item(TENANT, USER, "capture", "想法")
        assert error.value.code is StoreErrorCode.INVALID_ARGUMENT
        for table in ("work_items", "task_heads", "session_heads", "session_participants"):
            assert store.connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
        store.connection.execute("DROP TRIGGER fail_work_item")
        item = store.create_work_item(TENANT, USER, "capture", "想法")
        assert store.get_work_item(TENANT, USER, item.task_id) == item


def test_adoption_keeps_the_exact_passing_receipt_after_restart(tmp_path):
    async def scenario():
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            item = (await rpc(dispatcher, "create_work_item", original_text="修复"))["result"]
            other = (await rpc(
                dispatcher, "create_work_item", request_id="other-item", original_text="另一件事",
            ))["result"]
            mars = (await rpc(
                dispatcher, "create_task", session_id=item["session_id"],
                parent_task_id=item["task_id"], origin_planet="mars",
            ))["result"]
            mars_session = f"{item['session_id']}:subtask:{mars['task_id']}"
            for run_id, session_id, owner_task, status in (
                ("v2", mars_session, mars["task_id"], "COMPLETED"),
                ("v3", item["session_id"], item["task_id"], "FAILED_TERMINAL"),
                ("other", other["session_id"], other["task_id"], "COMPLETED"),
            ):
                store.initialize_run(
                    TENANT, session_id, run_id, request_id=run_id, task_id=owner_task, run_status=status,
                )
            task_id = item["task_id"]
            v2 = store.record_work_item_verification(
                TENANT, task_id, "v2", base_commit="1" * 40, candidate_commit="2" * 40,
                command="pytest -q", exit_code=0,
            )
            approved = (await rpc(
                dispatcher, "adopt_work_item_version", task_id=task_id, verification_run_id="v2",
            ))["result"]
            assert approved["adopted_verification_run_id"] == v2.run_id
            store.record_work_item_verification(
                TENANT, task_id, "v3", base_commit=v2.candidate_commit, candidate_commit="3" * 40,
                command="pytest -q", exit_code=1,
            )
            store.record_work_item_verification(
                TENANT, other["task_id"], "other", base_commit="4" * 40, candidate_commit="5" * 40,
                command="pytest -q", exit_code=0,
            )
            for rejected_run in ("v3", "other"):
                result = await rpc(
                    dispatcher, "adopt_work_item_version", task_id=task_id, verification_run_id=rejected_run,
                )
                assert result["error"]["code"] == "INVALID_REQUEST"
            unauthorized = await rpc(
                dispatcher, "adopt_work_item_version", task_id=task_id,
                verification_run_id="v2", user_id="another-user",
            )
            assert unauthorized["error"]["code"] == "WORK_ITEM_NOT_FOUND"
            with pytest.raises(DurableStoreError) as duplicate:
                store.record_work_item_verification(
                    TENANT, task_id, "v2", base_commit="1" * 40, candidate_commit="9" * 40,
                    command="pytest -q", exit_code=0,
                )
            assert duplicate.value.code is StoreErrorCode.INVALID_ARGUMENT
            with pytest.raises(DurableStoreError) as mismatch:
                store.record_work_item_verification(
                    TENANT, task_id, "other", base_commit="4" * 40, candidate_commit="5" * 40,
                    command="pytest -q", exit_code=0,
                )
            assert mismatch.value.code is StoreErrorCode.IDENTITY_MISMATCH
        finally:
            await dispatcher.close()
            store.close()

        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            detail = (await rpc(dispatcher, "get_work_item", task_id=task_id))["result"]
            assert detail["item"] == approved
            assert {run["run_id"]: run["session_id"] for run in detail["runs"]} == {
                "v2": mars_session, "v3": item["session_id"],
            }
            receipts = {entry["run_id"]: entry for entry in detail["verifications"]}
            adopted = receipts[detail["item"]["adopted_verification_run_id"]]
            assert adopted["candidate_commit"] == v2.candidate_commit
            assert adopted["exit_code"] == 0
            assert receipts["v3"]["exit_code"] == 1
        finally:
            await dispatcher.close()
            store.close()

    asyncio.run(scenario())


def test_codex_catalog_is_separate_from_settings(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock
    from agent.service import codex_quota

    query = AsyncMock(return_value=[{"data": [
        {"id": "fixture-model", "isDefault": True,
         "supportedReasoningEfforts": [{"reasoningEffort": "low"}, {"reasoningEffort": "high"}]},
        {"hidden": True},
    ]}])
    monkeypatch.setattr(codex_quota, "_query", query)

    async def scenario():
        service, store = service_at(tmp_path)
        dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
        try:
            assert (await rpc(dispatcher, "get_settings", session_id="s"))["ok"]
            query.assert_not_called()
            listing = await rpc(dispatcher, "list_codex_models", session_id="s")
            query.assert_awaited_once_with("model/list", 15)
            assert listing["result"] == {"models": [
                {"id": "fixture-model", "is_default": True, "supported_reasoning_efforts": ["low", "high"]}
            ], "error": ""}
            query.side_effect = FileNotFoundError()
            failed = await rpc(dispatcher, "list_codex_models", session_id="s")
            assert failed["result"]["models"] == [] and "Codex" in failed["result"]["error"]
        finally:
            await dispatcher.close()
            store.close()

    asyncio.run(scenario())


def test_directory_picker_projects_root_and_privacy_timeout(tmp_path, monkeypatch):
    async def scenario():
        service, store = service_at(tmp_path)
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.delenv("TSAGENT_PROJECTS_ROOT", raising=False)
        projects = tmp_path / "Projects"
        projects.mkdir()
        try:
            listing = await service.list_directory("")
            assert listing["path"] == str(projects) and listing["parent"] == str(tmp_path)
            monkeypatch.setenv("TSAGENT_PROJECTS_ROOT", str(tmp_path))
            assert (await service.list_directory(""))["path"] == str(tmp_path)

            def timeout(path):
                raise asyncio.TimeoutError

            monkeypatch.setattr(Path, "iterdir", timeout)
            for name in ("Desktop", "Downloads", "Documents/nested"):
                result = await service.list_directory(str(tmp_path / name))
                assert "TCC" in result["error"] and "~/Projects" in result["error"]
            assert "TCC" not in (await service.list_directory(str(projects)))["error"]
        finally:
            await service.close()
            store.close()

    asyncio.run(scenario())
