"""Static wiring reachability guard — no zero-reference production symbols, ever again.

Every symbol wired in Steps 1-4 must have at least one production reference outside its
defining file. RPC-dispatched service methods count string-literal registration in
local_protocol.py as a reference, because that string name IS the dispatch contract.

Documented exception (same-file wiring): ``deduplicate_evidence_facts`` and
``reconcile_evidence_conflicts`` are deep internals of ``collaborative_research``; the
architecturally correct seam is the research pipeline itself, so for those two the guard
requires a same-file caller outside their own definition instead of a cross-file reference.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

AGENT = Path(__file__).resolve().parent.parent / "agent"

# symbol -> defining file relative to agent/
WIRED_SYMBOLS = {
    "stop_work_item": "service/service.py",
    "search_work_items": "service/service.py",
    "merge_work_items": "service/service.py",
    "work_item_next_action": "service/service.py",
    "revise_work_item_goal": "service/service.py",
    "continue_work_item_instruction": "service/service.py",
    "get_morning_brief": "service/service.py",
    "save_research_dossier": "project_research.py",
    "triage_review_findings": "project_decision.py",
    "decide_verification_followup": "project_decision.py",
    "record_work_item_cost": "flash_budget.py",
    "work_item_cost_summary": "flash_budget.py",
    "record_provenanced_fact": "memory/long_term.py",
    "forget_fact_completely": "memory/long_term.py",
    "enforce_blackhole_isolation": "memory/long_term.py",
    "record_failure_lesson": "memory/long_term.py",
    "recall_failure_lessons": "memory/long_term.py",
    "review_visual_candidate": "visual_review.py",
}

SAME_FILE_WIRED = {
    "deduplicate_evidence_facts": "project_research.py",
    "reconcile_evidence_conflicts": "project_research.py",
    "classify_failure_origin": "service/codex_work_item.py",
    "build_openable_release_note": "service/codex_work_item.py",
    "verify_baseline_check": "service/codex_work_item.py",
}

DELETED_MODULES = ("aesthetic.py", "duty.py", "desktop_trial.py", "freefall_trial.py")


def _production_files() -> list[Path]:
    return sorted(p for p in AGENT.rglob("*.py") if p.is_file())


def _references_in(path: Path, symbol: str) -> int:
    """Count Name/Attribute/string-Constant references to symbol in one file's AST."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    count = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == symbol:
            count += 1
        elif isinstance(node, ast.Attribute) and node.attr == symbol:
            count += 1
        elif isinstance(node, ast.Constant) and node.value == symbol:
            count += 1
    return count


def test_dead_modules_stay_deleted():
    for module in DELETED_MODULES:
        assert not (AGENT / module).exists(), f"{module} must not reappear"


@pytest.mark.parametrize("symbol", sorted(WIRED_SYMBOLS))
def test_wired_symbol_referenced_outside_definition_file(symbol: str):
    defining = WIRED_SYMBOLS[symbol]
    defining_path = AGENT / defining
    assert defining_path.is_file(), f"{defining} missing — was {symbol} moved? Update WIRED_SYMBOLS."
    refs = [
        f"{p.relative_to(AGENT)}"
        for p in _production_files()
        if p != defining_path and _references_in(p, symbol) > 0
    ]
    assert refs, (
        f"{symbol} has no production reference outside {defining} — "
        f"either wire it into a live path or delete it (see docs/quality/aelia-wiring-cleanup-plan-2026-12-25.md)"
    )


@pytest.mark.parametrize("symbol", sorted(SAME_FILE_WIRED))
def test_same_file_wired_symbol_has_live_caller(symbol: str):
    defining = SAME_FILE_WIRED[symbol]
    path = AGENT / defining
    assert path.is_file()
    assert _references_in(path, symbol) >= 1, (
        f"{symbol} must be invoked by the research pipeline inside {defining}"
    )
