"""Stage 3 · Batch 1 tests covering A5-A8, B6, B8, C7-C8."""
from __future__ import annotations

import asyncio
from pathlib import Path

from agent.project_research import (
    CollaborativeResearchDraft,
    EvidenceFact,
    GoalSlotResult,
    RecommendationItem,
    load_research_dossier,
    save_research_dossier,
)
from agent.service.contracts import (
    MergeWorkItemsRequest,
    ReviseWorkItemGoalRequest,
    SearchWorkItemsRequest,
    WorkItemLookupRequest,
)
from tests.test_ha_r1_harness import service_at


def test_a5_a6_a7_a8_next_action_search_revision_and_merge_redirect(tmp_path: Path):
    """A5-A8: Next action names user decision, search finds by quote, goal revision keeps history, merge redirects old link."""
    async def scenario():
        service, store = service_at(tmp_path)
        try:
            trip = store.create_work_item("t", "u", "trip-1", "出门旅行老忘带东西，想做个旅行清单")
            trip_dup = store.create_work_item("t", "u", "trip-2", "旅行清单顺便支持勾选护照")
            store.create_work_item("t", "u", "coffee", "记录手冲咖啡参数")

            # A5: Unstarted item explicitly states what user needs to decide
            next_act = await service.work_item_next_action(WorkItemLookupRequest("t", "u", "na-1", trip.task_id))
            assert next_act.waiting_decision and next_act.status == "waiting_user"
            assert "开工" in next_act.next_action

            # A6: Searching "出门" finds "旅行清单", not coffee
            found = await service.search_work_items(SearchWorkItemsRequest("t", "u", "se-1", "出门"))
            assert [f.task_id for f in found] == [trip.task_id]

            # A7: Revising goal keeps old goal in the revision history file
            revised = await service.revise_work_item_goal(ReviseWorkItemGoalRequest(
                "t", "u", "rev-1", trip.task_id,
                "只做桌面端旅行清单，暂不做手机端",
                "先别做手机端",
                ("mobile-layout", "ios-sync"),
            ))
            assert revised.goal == "只做桌面端旅行清单，暂不做手机端"
            rev_file = service._work_item_meta_dir() / f"{trip.task_id}-revisions.json"
            import json as _json
            history = _json.loads(rev_file.read_text(encoding="utf-8"))
            assert len(history) == 1
            assert "出门旅行" in history[0]["old_goal"]
            assert history[0]["cancelled_steps"] == ["mobile-layout", "ios-sync"]

            # A8: Merging duplicate idea preserves both original texts & old link resolves to primary!
            merged = await service.merge_work_items(MergeWorkItemsRequest(
                "t", "u", "mg-1", trip.task_id, trip_dup.task_id,
            ))
            assert merged.primary_task_id == trip.task_id
            assert merged.merged_task_id == trip_dup.task_id
            assert trip_dup.original_text in merged.item.goal

            # Looking up the OLD duplicate task_id redirects cleanly to the merged primary item!
            via_old_link = await service.get_work_item(WorkItemLookupRequest("t", "u", "lk-old", trip_dup.task_id))
            assert via_old_link.item.task_id == trip.task_id
            assert trip_dup.original_text in via_old_link.item.goal
            stop = await service.stop_work_item(WorkItemLookupRequest("t", "u", "old-stop", trip_dup.task_id))
            assert stop.task_id == trip.task_id
            for i in range(201):
                store.create_work_item("t", "u", f"extra-{i}", f"unrelated-{i}")
            old = await service.search_work_items(SearchWorkItemsRequest("t", "u", "old", "出门"))
            assert [f.task_id for f in old] == [trip.task_id]
        finally:
            await service.close()

    asyncio.run(scenario())


def test_c7_reviewable_dossier_links_conclusions_to_exact_version(tmp_path: Path):
    """C7: Reloadable dossier links conclusions to exact past version."""
    url = "https://github.com/org/agent-kit/blob/1111aaaa/README.md"
    draft = CollaborativeResearchDraft(
        topic="个人 Agent 协调器",
        status="completed",
        rounds_completed=1,
        goal_slots=[
            GoalSlotResult(goal_id="G1", goal="派工机制", status="covered", evidence_urls=[url]),
        ],
        accepted_facts={
            1: EvidenceFact(
                fact="支持按目录隔离派工",
                quote="Per-directory isolated delegation",
                url=url,
                kind="project",
                version="1111aaaa",
                accessed_at="2026-12-24T00:00:00Z",
                repo="org/agent-kit",
            ),
        },
        recommendations=[
            RecommendationItem(decision="复用隔离目录派工", rationale="低风险", verify_check="越界测试", evidence_refs=[1]),
        ],
    )
    dossier_path = tmp_path / "dossiers" / "agent-kit.json"
    save_research_dossier(draft, dossier_path)
    loaded = load_research_dossier(dossier_path)
    assert loaded["grouped_by_goal"]["G1: 派工机制"][0]["version"] == "1111aaaa"
    assert loaded["sources"][url]["accessed_at"] == "2026-12-24T00:00:00Z"


def test_a8_merged_items_hidden_from_listing_but_redirect_with_primary_plan(tmp_path: Path):
    """Patch-4: after merging dup into primary, list/search/morning surfaces hide dup;
    the old dup link still redirects and now resolves the PRIMARY's plan (not the raw request id)."""
    from agent.service.contracts import ListWorkItemsRequest

    async def scenario():
        service, store = service_at(tmp_path)
        try:
            primary = store.create_work_item("t", "u", "p-1", "旅行清单工具")
            dup = store.create_work_item("t", "u", "d-1", "出行勾选清单应用")
            # primary has a registered plan run; dup has none
            store.initialize_run("t", "s", "run-plan-p", "req-plan-p")
            store.begin_work_item_plan("t", "u", primary.task_id, "run-plan-p")

            from agent.service.contracts import MergeWorkItemsRequest, SearchWorkItemsRequest, WorkItemLookupRequest
            await service.merge_work_items(MergeWorkItemsRequest("t", "u", "mg-1", primary.task_id, dup.task_id))

            from agent.work_item_chat import WorkItemChat
            chat = WorkItemChat(store, "t", "u", "turn", "查看事项", merged=service._merged_redirect_sources())
            assert [row["id"] for row in chat.candidates()] == [primary.task_id]
            listed = await service.list_work_items(ListWorkItemsRequest("t", "u", "li-1", 1))
            assert [i.task_id for i in listed] == [primary.task_id]

            hits = await service.search_work_items(SearchWorkItemsRequest("t", "u", "se-1", "勾选清单"))
            assert all(h.task_id != dup.task_id for h in hits)

            via_old = await service.get_work_item(WorkItemLookupRequest("t", "u", "lk-1", dup.task_id))
            assert via_old.item.task_id == primary.task_id
            assert via_old.plan_run_id == "run-plan-p"
        finally:
            await service.close()

    asyncio.run(scenario())
