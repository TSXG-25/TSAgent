"""Stage 3 · Batch 2 tests covering D2, E6, F7."""
from __future__ import annotations

from agent.project_research import (
    EvidenceFact,
    deduplicate_evidence_facts,
)
from agent.service.codex_work_item import (
    build_openable_release_note,
    classify_failure_origin,
)


def test_d2_dedup_repost_quotes_collapse_to_primary_source():
    """D2: Duplicate repost quotes collapse to 1 source, preferring the primary project URL."""
    # D2
    f_mirror = EvidenceFact(
        fact="转载页称支持单写者锁", quote="Single writer lock prevents overwrite.",
        url="https://blog.repost.example/post-1", kind="web", version="2026-12-20", accessed_at="2026-12-24T00:00:00Z",
    )
    f_primary = EvidenceFact(
        fact="原仓库支持单写者锁", quote="Single writer lock prevents overwrite!",
        url="https://github.com/org/repo/blob/abc123/README.md", kind="project", version="abc123", accessed_at="2026-12-24T00:00:00Z", repo="org/repo",
    )
    deduped, merged = deduplicate_evidence_facts([f_mirror, f_primary])
    assert len(deduped) == 1 and deduped[0].url == f_primary.url and len(merged) == 1


def test_e6_and_f7_release_note_and_failure_origin_classification():
    """E6: Open/rollback guide renders; F7: Network fault != code bug."""
    # E6
    note = build_openable_release_note(
        candidate_commit="abcdef123456", base_commit="000011112222",
        open_command="python3 checklist.py add 护照",
        sample_data="内置样例条目\n\n- 护照\n- 充电器",
    )
    md = note.render_markdown()
    assert md.index("#### 完成说明") < md.index("#### 如何打开与测试") < md.index("#### 回退方式")
    assert f"\n\n{note.sample_data}\n\n" in md
    assert "python3 checklist.py add 护照" in md and "git checkout 000011112222" in md

    # F7: Network / missing module fault is NOT sent back to programmer as a code defect
    env_res = classify_failure_origin(exit_code=1, output="httpx.ConnectError: network is unreachable")
    assert env_res["origin"] == "environment_fault" and env_res["send_to_programmer"] is False
    code_res = classify_failure_origin(exit_code=1, output="AssertionError: expected checked, got unchecked")
    assert code_res["origin"] == "code_defect" and code_res["send_to_programmer"] is True
    timeout = classify_failure_origin(exit_code=1, output="AssertionError: payment timed out")
    assert timeout["origin"] == "code_defect"
