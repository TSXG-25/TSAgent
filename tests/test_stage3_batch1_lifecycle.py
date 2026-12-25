"""Stage 3 · Batch 1 tests covering A5-A8, B6, B8, C7-C8."""
from __future__ import annotations

import asyncio
from pathlib import Path

from agent.project_decision import (
    WorkPlan,
    WorkStep,
    extract_process_template,
    instantiate_process_template,
    prune_work_plan_step,
)
from agent.project_research import (
    CollaborativeResearchDraft,
    EvidenceFact,
    GoalSlotResult,
    RecommendationItem,
    diff_tracked_project_updates,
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
        finally:
            await service.close()

    asyncio.run(scenario())


def test_b6_and_b8_prune_redundant_step_and_sanitized_template_reuse():
    """B6: Prune redundant rewrite step keeping verify gate; B8: Template strips paths, commits & secrets."""
    plan = WorkPlan(
        request="构建带表格的清单",
        mode="multi_step",
        steps=[
            WorkStep(step_id="s1", kind="research", owner="researcher", goal="检查已有 /Users/alice/secret/table.tsx 组件"),
            WorkStep(step_id="s2", kind="prototype", owner="programmer", goal="重写表格组件", depends_on=["s1"]),
            WorkStep(step_id="s3", kind="prototype", owner="programmer", goal="接入清单页面 sk-1234567890abcdef1234567890 commit a1b2c3d4", depends_on=["s2"]),
            WorkStep(step_id="s4", kind="verify", owner="verifier", goal="验证清单读写", depends_on=["s3"]),
        ],
    )
    pruned, adj = prune_work_plan_step(
        plan, "s2",
        reason="已有现成表格组件可直接复用",
        saved_work="免去重写表格与样式",
        preserved_checks=["表格排序与勾选保存仍须通过核验"],
    )
    assert [s.step_id for s in pruned.steps] == ["s1", "s3", "s4"]
    s3 = next(s for s in pruned.steps if s.step_id == "s3")
    assert s3.depends_on == ["s1"]
    assert adj.cancelled_step_id == "s2" and adj.preserved_checks == ["表格排序与勾选保存仍须通过核验"]

    # Complete plan with a candidate ref, then extract sanitized B8 template
    pruned.mark_completed("s1")
    pruned.mark_completed("s3", candidate_ref="commit:deadbeef")
    pruned.mark_completed("s4")
    tpl = extract_process_template(pruned, name="标准小工具流程")
    joined = "\n".join(s.goal_template for s in tpl.steps)
    assert "/Users/alice" not in joined
    assert "sk-1234567890" not in joined
    assert "a1b2c3d4" not in joined
    assert "deadbeef" not in joined

    fresh = instantiate_process_template(tpl, "做个露营清单")
    assert all(s.status == "pending" and s.candidate_ref == "" for s in fresh.steps)


def test_c7_and_c8_reviewable_dossier_and_incremental_project_updates(tmp_path: Path):
    """C7: Reloadable dossier links conclusions to exact past version; C8: No-change skips rewrite."""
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

    # C8: Same version -> NO rewrite!
    unchanged = diff_tracked_project_updates(
        loaded,
        {"org/agent-kit": {"version": "1111aaaa", "changes": ["docs typo"]}},
        relevant_keywords=["delegation", "派工"],
    )
    assert unchanged["has_relevant_updates"] is False and unchanged["should_rewrite_report"] is False

    # C8: New version with relevant delegation change -> ONLY relevant change listed
    updated = diff_tracked_project_updates(
        loaded,
        {"org/agent-kit": {"version": "2222bbbb", "changes": ["fix logo color", "add delegation timeout guard"]}},
        relevant_keywords=["delegation", "派工"],
    )
    assert updated["has_relevant_updates"] is True and updated["should_rewrite_report"] is True
    assert updated["changes"][0]["relevant_changes"] == ["add delegation timeout guard"]
