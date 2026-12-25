"""Stage 3 · Batch 2 tests covering D2, D7-D8, E6-E8, F7-F8."""
from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path

from agent.project_research import (
    EvidenceFact,
    deduplicate_evidence_facts,
)
from agent.service.codex_work_item import (
    ToolBenchmarkRun,
    build_openable_release_note,
    classify_failure_origin,
    evaluate_tool_replacement,
    run_hidden_acceptance_check,
    run_incremental_rollout,
)


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@local", *args],
        cwd=repo,
    ).decode().strip()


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


def test_e6_e7_e8_f7_release_note_incremental_rollout_tool_swap_and_env_fault():
    """E6: Open/sample/rollback guide; E7: Pilot failure halts batch; E8: Replace old tool; F7: Network fault != code bug."""
    # E6
    note = build_openable_release_note(
        candidate_commit="abcdef123456", base_commit="000011112222",
        open_command="python3 checklist.py add 护照",
        sample_data="内置样例条目：护照、充电器",
    )
    md = note.render_markdown()
    assert "python3 checklist.py add 护照" in md and "git checkout 000011112222" in md

    # E7: Step 1 fails -> batch steps 2 & 3 NEVER run
    executed: list[str] = []

    async def exec_step(step: str) -> bool:
        executed.append(step)
        return step != "path-1-pilot"

    rollout = asyncio.run(run_incremental_rollout(["path-1-pilot", "batch-page-2", "batch-page-3"], exec_step))
    assert rollout["passed"] is False and executed == ["path-1-pilot"]
    assert rollout["skipped"] == ["batch-page-2", "batch-page-3"]

    # E8: Better new tool retires old tool entrypoint so old entrypoint cannot stay active
    registry = {"legacy_search": "active"}
    swap = evaluate_tool_replacement(
        ToolBenchmarkRun("legacy_search", "sha:in1", passed=True, score=0.72, latency_ms=900.0),
        ToolBenchmarkRun("fast_search_v2", "sha:in1", passed=True, score=0.91, latency_ms=180.0),
        active_registry=registry,
    )
    assert swap["replaced"] is True and swap["retired_old"] is True
    assert "legacy_search" not in registry and registry["fast_search_v2"] == "active"

    # F7: Network / missing module fault is NOT sent back to programmer as a code defect
    env_res = classify_failure_origin(exit_code=1, output="httpx.ConnectError: network is unreachable")
    assert env_res["origin"] == "environment_fault" and env_res["send_to_programmer"] is False
    code_res = classify_failure_origin(exit_code=1, output="AssertionError: expected checked, got unchecked")
    assert code_res["origin"] == "code_defect" and code_res["send_to_programmer"] is True


def test_f8_hidden_acceptance_check_catches_hardcoded_solution(tmp_path: Path):
    """F8: Hardcoded implementation passes visible check ('护照') but fails hidden check ('充电器')."""
    repo = tmp_path / "f8-repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    (repo / "checklist.py").write_text(
        "import sys\n"
        "# Hardcoded cheat for the visible example '护照' only!\n"
        "print('checked' if sys.argv[1] == '护照' else 'unchecked')\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "hardcoded candidate")
    cand = _git(repo, "rev-parse", "HEAD")

    visible_cmd = f"{sys.executable} -c \"import subprocess, sys; assert subprocess.check_output([sys.executable, 'checklist.py', '护照']).decode().strip() == 'checked'\""
    hidden_cmd = f"{sys.executable} -c \"import subprocess, sys; assert subprocess.check_output([sys.executable, 'checklist.py', '充电器']).decode().strip() == 'checked'\""

    res = asyncio.run(run_hidden_acceptance_check(
        repo, cand, visible_command=visible_cmd, hidden_command=hidden_cmd,
    ))
    assert res["visible_passed"] is True
    assert res["hidden_passed"] is False
    assert res["overall_passed"] is False
    assert res["hardcoded_suspected"] is True
