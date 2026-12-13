"""Saturn step-3 contract tests: trigger rules, fire records, retry +
final-failure notification, cross-session pending items."""

import asyncio
from datetime import datetime, timezone

import pytest

import tests.test_ha_r1_harness as harness
from agent.service.schedule_rules import (
    compute_next_fire, normalize_trigger, retry_delay_seconds,
)


class TestTriggerRules:
    def test_legacy_interval_fallback(self):
        assert normalize_trigger(None, 300) == {"kind": "interval", "seconds": 300}

    def test_invalid_kinds_rejected(self):
        for bad in ({"kind": "cron"}, {"kind": "daily", "time": "9点"},
                    {"kind": "weekly", "time": "09:00", "tz": "UTC", "weekdays": []},
                    {"kind": "daily", "time": "09:00", "tz": "Mars/Olympus"}):
            with pytest.raises(ValueError):
                normalize_trigger(bad)

    def test_interval_next_fire(self):
        now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
        assert compute_next_fire({"kind": "interval", "seconds": 600}, now) == "2026-01-01T12:10:00Z"

    def test_daily_next_fire_respects_tz(self):
        # 2026-01-01 02:00 UTC = 10:00 Asia/Shanghai — 09:00 already passed.
        now = datetime(2026, 1, 1, 2, 0, tzinfo=timezone.utc)
        nxt = compute_next_fire({"kind": "daily", "time": "09:00", "tz": "Asia/Shanghai"}, now)
        assert nxt == "2026-01-02T01:00:00Z"

    def test_weekdays_skips_weekend(self):
        # Friday 2026-01-02 20:00 UTC → next weekday 09:00 UTC is Monday.
        now = datetime(2026, 1, 2, 20, 0, tzinfo=timezone.utc)
        assert compute_next_fire({"kind": "weekdays", "time": "09:00", "tz": "UTC"}, now) == "2026-01-05T09:00:00Z"

    def test_weekly_picks_listed_days(self):
        now = datetime(2026, 1, 5, 10, 0, tzinfo=timezone.utc)  # Monday 10:00
        nxt = compute_next_fire(
            {"kind": "weekly", "time": "09:00", "tz": "UTC", "weekdays": [1, 3]}, now)
        assert nxt == "2026-01-07T09:00:00Z"  # cron convention: 1=Mon 3=Wed

    def test_retry_backoff_doubles(self):
        assert [retry_delay_seconds(30, a) for a in (1, 2, 3)] == [30, 60, 120]


class TestFireStore:
    def test_claim_writes_fire_atomically(self, tmp_path):
        """Claim and fire record share one transaction — a claimed
        schedule always leaves a history row behind."""
        from agent.runtime_store.sqlite import SqliteRuntimeStore

        store = SqliteRuntimeStore.open(tmp_path / "r.sqlite")
        store.create_schedule("t", "s1", "sess", "task", 60,
                              next_fire_at="2020-01-01T00:00:00Z")
        claimed = store.claim_due_schedules("t", "2021-01-01T00:00:00Z")
        assert len(claimed) == 1
        schedule, fire = claimed[0]
        assert fire.schedule_id == "s1" and fire.status == "RUNNING"
        # 历史已经落账 —— 即使 start_run 尚未发生。
        assert [f.fire_id for f in store.list_schedule_fires("t", "s1")] == [fire.fire_id]
        assert fire.session_id == "sess:sched:s1"

    def test_fire_lifecycle_and_unacked(self, tmp_path):
        from agent.runtime_store.sqlite import SqliteRuntimeStore

        store = SqliteRuntimeStore.open(tmp_path / "r.sqlite")
        store.create_schedule("t", "s1", "sess", "task", 60)
        fire = store.record_schedule_fire("t", "f1", "s1", kind="scheduled", session_id="sess:sched:s1")
        assert fire.status == "RUNNING" and fire.attempt == 1

        fire = store.update_schedule_fire("t", "f1", status="RETRYING", attempt=2,
                                          retry_due_at="2020-01-01T00:00:00Z", error="boom")
        assert store.list_dispatchable_schedule_fires("2021-01-01T00:00:00Z")[0].fire_id == "f1"

        store.update_schedule_fire("t", "f1", status="FAILED", notified=True, finished_at="2021-01-01T00:01:00Z")
        assert [f.fire_id for f in store.list_unacked_fire_failures("t")] == ["f1"]
        store.update_schedule_fire("t", "f1", acknowledged=True)
        assert store.list_unacked_fire_failures("t") == []

    def test_edit_schedule_fields(self, tmp_path):
        import json

        from agent.runtime_store.sqlite import SqliteRuntimeStore

        store = SqliteRuntimeStore.open(tmp_path / "r.sqlite")
        store.create_schedule("t", "s1", "sess", "task", 60)
        rec = store.update_schedule_fields(
            "t", "s1", request_text="renamed", retry_max=3,
            trigger_json=json.dumps({"kind": "daily", "time": "09:00", "tz": "UTC"}),
            next_fire_at="2027-01-01T09:00:00Z")
        assert rec.request_text == "renamed" and rec.retry_max == 3
        assert json.loads(rec.trigger_json)["kind"] == "daily"

    def test_pending_approvals_across_sessions(self, tmp_path):
        from agent.runtime_store.sqlite import SqliteRuntimeStore

        store = SqliteRuntimeStore.open(tmp_path / "r.sqlite")
        for session in ("sess-a", "sess-b"):
            store.ensure_session("t", session, "u1")
            store.reserve_service_start(
                "t", session, requested_run_id=f"run-{session}",
                request_id=f"req-{session}", request_digest="d",
                writer_id="w", external_reference="{}")
            store.create_approval("t", session, f"run-{session}", f"appr-{session}",
                                  action="file.write", scope="workspace:")
        pending = store.list_pending_approvals("t", user_id="u1")
        assert {a.session_id for a in pending} == {"sess-a", "sess-b"}
        # 其他用户的 session 不出现在当前用户的待处理里。
        store.ensure_session("t", "sess-c", "u2")
        store.reserve_service_start(
            "t", "sess-c", requested_run_id="run-sess-c",
            request_id="req-sess-c", request_digest="d",
            writer_id="w", external_reference="{}")
        store.create_approval("t", "sess-c", "run-sess-c", "appr-sess-c",
                              action="file.write", scope="workspace:")
        assert {a.session_id for a in store.list_pending_approvals("t", user_id="u1")} == {"sess-a", "sess-b"}


def _await(predicate, timeout=8.0):
    async def _wait():
        for _ in range(int(timeout * 20)):
            result = predicate()
            if result:
                return result
            await asyncio.sleep(0.05)
        raise AssertionError("timed out waiting for condition")
    return _wait


class TestServiceFires:
    def test_restart_admits_the_already_claimed_fire(self, monkeypatch, tmp_path):
        from agent.runtime_store.sqlite import SqliteRuntimeStore
        from agent.service.factory import create_default_agent_service

        tenant, schedule_id = "ha-tenant", "sched-claimed"
        path = tmp_path / "runtime.sqlite"
        text = "领取后重启的任务"
        harness.setup_provider(monkeypatch, [
            (text, harness.intent(text, artifact=False)), (text, "完成"),
        ])
        store = SqliteRuntimeStore.open(path)
        store.create_schedule(
            tenant, schedule_id, "ha-session", text, 3600,
            user_id="ha-user", next_fire_at="2020-01-01T00:00:00Z",
        )
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        [(schedule, queued)] = store.claim_due_schedules(tenant, now)
        assert schedule.next_fire_at > now and not queued.run_id
        store.close()

        async def scenario():
            service = create_default_agent_service(
                path, workspace_root=tmp_path, defer_context_creation=True
            )
            store = service._store
            try:
                def succeeded():
                    [fire] = store.list_schedule_fires(tenant, schedule_id)
                    return fire if fire.status == "SUCCEEDED" else None

                fire = await _await(succeeded)()
                assert fire.fire_id == queued.fire_id
                assert fire.run_id
                [head] = store.list_run_heads(tenant, fire.session_id)
                assert head.run_id == fire.run_id and head.run_status == "COMPLETED"
            finally:
                await service.close()

        asyncio.run(scenario())

    def test_delete_cancels_unstarted_retries(self, tmp_path):
        from agent.service.contracts import UpdateScheduleRequest

        async def scenario():
            service, store = harness.service_at(tmp_path)
            try:
                store.create_schedule(
                    "ha-tenant", "sched-delete", "ha-session", "任务", 3600,
                    user_id="ha-user", retry_max=1,
                )
                fire = store.record_schedule_fire(
                    "ha-tenant", "due-retry", "sched-delete", kind="manual",
                    session_id="ha-session:sched:sched-delete",
                )
                store.update_schedule_fire(
                    "ha-tenant", fire.fire_id, status="RETRYING",
                    retry_due_at="2000-01-01T00:00:00Z",
                )
                await service.update_schedule(UpdateScheduleRequest(
                    tenant_id="ha-tenant", user_id="ha-user", session_id="ha-session",
                    request_id="delete", schedule_id="sched-delete", status="DELETED",
                ))
                stopped = store.get_schedule_fire("ha-tenant", fire.fire_id)
                assert stopped.status == "CANCELLED" and stopped.attempt == 1
                assert stopped.finished_at and not stopped.retry_due_at
                assert store.list_dispatchable_schedule_fires("2026-12-03T12:00:00Z") == []
                assert store.list_run_heads("ha-tenant", fire.session_id) == []
            finally:
                await service.close()

        asyncio.run(scenario())

    def test_success_and_manual_fire(self, monkeypatch, tmp_path):
        text = "定时成功的任务"
        harness.setup_provider(monkeypatch, [
            (text, harness.intent(text, artifact=False)),
            (text, "完成"),
            (text, harness.intent(text, artifact=False)),
            (text, "完成"),
        ])

        async def scenario():
            service, store = harness.service_at(tmp_path)
            try:
                store.create_schedule(
                    "ha-tenant", "sched-ok", "ha-session", text, 3600,
                    user_id="ha-user", next_fire_at="2020-01-01T00:00:00Z")
                wait = _await(lambda: store.list_schedule_fires("ha-tenant", "sched-ok")
                              and store.list_schedule_fires("ha-tenant", "sched-ok")[0].status == "SUCCEEDED")
                await wait()
                fire = store.list_schedule_fires("ha-tenant", "sched-ok")[0]
                assert fire.kind == "scheduled" and fire.run_id

                from agent.service.contracts import RunScheduleNowRequest
                manual = await service.run_schedule_now(RunScheduleNowRequest(
                    tenant_id="ha-tenant", user_id="ha-user", session_id="ha-session",
                    request_id="r1", schedule_id="sched-ok"))
                assert manual.kind == "manual"
            finally:
                await service.close()
        asyncio.run(scenario())

    def test_final_failure_notifies_once(self, monkeypatch, tmp_path):
        text = "必然失败的计划"
        harness.setup_provider(monkeypatch, [
            (text, RuntimeError("provider down")),
        ])

        async def scenario():
            service, store = harness.service_at(tmp_path)
            try:
                store.create_schedule(
                    "ha-tenant", "sched-fail", "ha-session", text, 3600,
                    user_id="ha-user", next_fire_at="2020-01-01T00:00:00Z")
                # 无重试 — 第一次失败即最终失败，提醒一次。
                wait = _await(lambda: store.list_unacked_fire_failures("ha-tenant"))
                failures = await wait()
                assert len(failures) == 1
                assert failures[0].status == "FAILED" and failures[0].notified
            finally:
                await service.close()
        asyncio.run(scenario())

    def test_retry_then_final_failure(self, monkeypatch, tmp_path):
        text = "重试后仍失败"
        harness.setup_provider(monkeypatch, [
            (text, RuntimeError("down-1")),
            (text, RuntimeError("down-2")),
        ])

        async def scenario():
            service, store = harness.service_at(tmp_path)
            try:
                store.create_schedule(
                    "ha-tenant", "sched-retry", "ha-session", text, 3600,
                    user_id="ha-user", next_fire_at="2020-01-01T00:00:00Z",
                    retry_max=1, retry_interval_seconds=1)
                # 途中处于 RETRYING — 此时不应出现在未确认失败里。
                retrying = _await(lambda: [
                    f for f in store.list_schedule_fires("ha-tenant", "sched-retry")
                    if f.status == "RETRYING"])()
                await retrying
                assert store.list_unacked_fire_failures("ha-tenant") == []

                final = await _await(lambda: store.list_unacked_fire_failures("ha-tenant"))()
                assert len(final) == 1 and final[0].attempt == 2
                # 每次尝试的 Run 链接都保留，不只是最后一次。
                import json as _json
                assert len(_json.loads(final[0].runs_json)) == 2
            finally:
                await service.close()
        asyncio.run(scenario())

    def test_pending_items_union(self, monkeypatch, tmp_path):
        text = "汇总项"
        harness.setup_provider(monkeypatch, [
            (text, RuntimeError("down")),
        ])

        async def scenario():
            from agent.service.contracts import AcknowledgeScheduleFireRequest, ListPendingItemsRequest
            from agent.service.errors import AgentServiceError, ServiceErrorCode

            service, store = harness.service_at(tmp_path)
            try:
                store.create_schedule(
                    "ha-tenant", "sched-p", "ha-session", text, 3600,
                    user_id="ha-user", next_fire_at="2020-01-01T00:00:00Z",
                    target_planet="saturn")
                store.ensure_session("ha-tenant", "other-session", "ha-user", planet="sun")
                store.create_task_head("ha-tenant", "other-session", "task-x", origin_planet="mars")
                store.reserve_service_start(
                    "ha-tenant", "other-session", requested_run_id="run-x",
                    request_id="req-x", request_digest="d",
                    writer_id="w", external_reference="{}", task_id="task-x")
                store.create_approval("ha-tenant", "other-session", "run-x", "appr-x",
                                      action="file.write", scope="workspace:")
                await _await(lambda: store.list_unacked_fire_failures("ha-tenant"))()
                items = await service.list_pending_items(ListPendingItemsRequest(
                    tenant_id="ha-tenant", user_id="ha-user",
                    session_id="ha-session", request_id="p1"))
                kinds = {i.kind for i in items}
                assert kinds == {"approval", "schedule_failure"}
                approval = next(i for i in items if i.kind == "approval")
                assert (approval.planet, approval.session_id, approval.run_id) == (
                    "mars", "other-session", "run-x")
                failure = next(i for i in items if i.kind == "schedule_failure")
                assert (failure.schedule_id, failure.session_id) == (
                    "sched-p", "ha-session:sched:sched-p")
                assert failure.planet == "saturn"
                with pytest.raises(AgentServiceError) as denied:
                    await service.acknowledge_schedule_fire(AcknowledgeScheduleFireRequest(
                        tenant_id="ha-tenant", user_id="another-user", session_id="another-session",
                        request_id="ack-other", fire_id=failure.fire_id))
                assert denied.value.code == ServiceErrorCode.IDENTITY_MISMATCH
                assert {f.fire_id for f in store.list_unacked_fire_failures("ha-tenant", "ha-user")} == {
                    failure.fire_id}
                await service.acknowledge_schedule_fire(AcknowledgeScheduleFireRequest(
                    tenant_id="ha-tenant", user_id="ha-user", session_id="ha-session",
                    request_id="ack-owner", fire_id=failure.fire_id))
                assert store.list_unacked_fire_failures("ha-tenant", "ha-user") == []
            finally:
                await service.close()
        asyncio.run(scenario())


@pytest.mark.asyncio
async def test_sidecar_accepts_structured_schedule_rules(tmp_path):
    import io

    from agent.service.local_sidecar.dispatcher import SidecarDispatcher
    from tests.test_work_items import rpc

    service, store = harness.service_at(tmp_path)
    dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
    try:
        weekly = {"kind": "weekly", "time": "09:00", "tz": "UTC", "weekdays": [1, 3]}
        created = await rpc(
            dispatcher, "create_schedule", session_id="saturn", request_text="report",
            trigger=weekly, interval_seconds=0,
        )
        assert created["ok"], created
        assert created["result"]["trigger"] == weekly
        updated = await rpc(
            dispatcher, "update_schedule", session_id="saturn",
            schedule_id=created["result"]["schedule_id"], status="PAUSED",
            trigger={"kind": "interval", "seconds": 90},
        )
        assert updated["ok"], updated
        assert updated["result"]["trigger"] == {"kind": "interval", "seconds": 90}
    finally:
        await dispatcher.close()
        store.close()
