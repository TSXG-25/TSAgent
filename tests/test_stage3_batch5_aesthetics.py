"""Stage 3 · Batch 5 tests covering K1-K8 (aesthetic judgment and taste cultivation)."""
from __future__ import annotations

from pathlib import Path
import pytest

from agent.aesthetic import (
    AestheticStore,
    StructuredDefect,
    StyleVariant,
    build_style_pair_comparison,
    compare_with_external_opinion,
    save_public_case,
    start_independent_critique,
    visual_mentor_review_gate,
)


def test_k1_k2_k5_k7_fair_pair_real_choices_user_verdict_and_non_nagging_blind_prompt(tmp_path: Path):
    """K1: Same content & size enforced; K2: Skip != dislike; K5: No self-praise; K7: Top pair prompted once."""
    # K1: Mismatched dimensions rejected; matched pair accepted with neither/skip allowed
    a = StyleVariant(label="A", summary="留白极简卡片", content_digest="sha:same", width=390, height=844)
    b_wrong = StyleVariant(label="B", summary="紧凑表格", content_digest="sha:same", width=1280, height=720)
    with pytest.raises(ValueError, match="dimensions"):
        build_style_pair_comparison(
            comparison_id="cmp-1", project_id="trip", version="v1", scene="mobile",
            option_a=a, option_b=b_wrong, differences=["布局密度不同"], aelia_recommendation="A",
        )
    b_ok = StyleVariant(label="B", summary="紧凑双列卡片", content_digest="sha:same", width=390, height=844)
    pair = build_style_pair_comparison(
        comparison_id="cmp-1", project_id="trip", version="v1", scene="mobile",
        option_a=a, option_b=b_ok, differences=["单列留白 vs 双列紧凑"], aelia_recommendation="A",
    )
    assert "neither" in pair.allowed_choices and "skip" in pair.allowed_choices

    # K2: Skipping a comparison is NEVER recorded as a dislike or preference
    store = AestheticStore(tmp_path / "aesthetic.sqlite")
    skipped = store.record_choice(comparison_id="cmp-skip", project_id="trip", version="v1", scene="mobile", choice="skip")
    assert skipped["recorded_as_dislike"] is False and skipped["recorded_as_preference"] is False
    assert store.list_real_preferences("trip") == []

    picked = store.record_choice(comparison_id="cmp-1", project_id="trip", version="v1", scene="mobile", choice="A", reason="单列更安静")
    assert picked["recorded_as_preference"] is True and len(store.list_real_preferences("trip")) == 1

    # K5: Past feedback trial starts unevaluated; model CANNOT self-approve
    tid = store.record_feedback_trial(
        source_feedback_id="cmp-1", project_id="camp", version="v1", applied_change="沿用单列留白卡片",
    )
    with pytest.raises(PermissionError, match="只能由用户评价"):
        store.set_trial_user_verdict(tid, verdict="accepted", actor="aelia")
    verdict = store.set_trial_user_verdict(tid, verdict="accepted", actor="user")
    assert verdict["user_verdict"] == "accepted"

    # K7: Enqueue two disagreements -> pops highest importance blindly once; unanswered does NOT nag again
    store.enqueue_disagreement(pair_id="low", importance=0.3, blind_a="方案一", blind_b="方案二")
    store.enqueue_disagreement(pair_id="high", importance=0.9, blind_a="极简单卡", blind_b="多栏面板")
    first = store.next_blind_prompt()
    assert first is not None and first["pair_id"] == "high"
    # Second call does NOT repeat unanswered 'high'
    second = store.next_blind_prompt()
    assert second is not None and second["pair_id"] == "low"
    assert store.next_blind_prompt() is None


def test_k3_k4_k6_k8_independent_critique_structured_defect_license_casebook_and_honest_mentor(tmp_path: Path):
    """K3: Independent critique kept & requires evidence to flip; K4: Concrete defect; K6: Unknown license keeps link only; K8: Honest when image absent."""
    # K3
    c0 = start_independent_critique(subject="交付卡", initial_observation="缺口文字过长，建议默认折叠")
    with pytest.raises(ValueError, match="具体证据"):
        compare_with_external_opinion(c0, external_feedback="展开更好", revised_observation="全部展开")
    c1 = compare_with_external_opinion(
        c0,
        external_feedback="实测 390x844 宽度下展开会推走操作按钮",
        revised_observation="默认折叠，点开展示精简条目",
        evidence_for_change="390x844 截图实测确认按钮被推出首屏",
    )
    assert c1.initial_observation == "缺口文字过长，建议默认折叠" and c1.changed is True

    # K4
    defect = StructuredDefect(
        location="交付卡底部「查看完整记录」按钮",
        consequence="窄屏下被长缺口文本推到首屏外无法直接看到",
        viewport_size="390x844",
        reverify_action="在 390x844 视口打开事项页，确认单卡及按钮处于首屏可见区域",
    )
    assert defect.viewport_size == "390x844"

    # K6: MIT license saves local asset; unknown license stores link & description ONLY (no asset written!)
    case_mit = save_public_case(
        tmp_path / "cases", case_id="mit-card", url="https://example.org/mit",
        description="简洁卡片布局", license_spdx="MIT", asset_bytes=b"PNGDATA",
    )
    assert case_mit["asset_saved"] is True and Path(case_mit["stored_asset_path"]).is_file()

    case_unk = save_public_case(
        tmp_path / "cases", case_id="unk-card", url="https://example.org/unk",
        description="参考排版", license_spdx="", asset_bytes=b"SECRET_ASSET",
    )
    assert case_unk["asset_saved"] is False and case_unk["stored_asset_path"] == ""
    assert not (tmp_path / "cases" / "unk-card.png").exists()

    # K8: Private/unauthorized rejected; missing image declares description_only explicitly
    with pytest.raises(PermissionError, match="私人数据"):
        visual_mentor_review_gate(project_authorized=True, has_private_data=True, window_bound=True, image_attached=True)
    desc_only = visual_mentor_review_gate(project_authorized=True, has_private_data=False, window_bound=True, image_attached=False)
    assert desc_only.saw_image is False and desc_only.review_mode == "description_only" and "未看过实际画面" in desc_only.statement
