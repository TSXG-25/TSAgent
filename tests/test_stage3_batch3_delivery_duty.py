"""Stage 3 · Batch 3 tests — per-work-item cost ledger through the live flash_budget path.

The orphan delivery/duty/backup helpers (G2, G6-G8, I3-I8) and duty.py were removed in the
wiring cleanup; what remains here is the wired per-item cost accounting surface.
"""
from __future__ import annotations

from pathlib import Path

from agent import flash_budget


def test_h5_per_project_ledger_isolates_costs(tmp_path: Path):
    """H5: Isolated per-project ledger; totals stay separate per work item."""
    alloc = flash_budget.Allocation(month=flash_budget.month_now(), limit=100_000_000, ledger=tmp_path / "ledger.sqlite")
    flash_budget.record_work_item_cost("task-A", model_micro_cny=20_000, search_credits=4, codex_calls=1, elapsed_ms=1500, allocation=alloc)
    flash_budget.record_work_item_cost("task-B", model_micro_cny=5_000, search_credits=1, codex_calls=0, elapsed_ms=400, allocation=alloc)
    sum_a = flash_budget.work_item_cost_summary("task-A", allocation=alloc)
    sum_b = flash_budget.work_item_cost_summary("task-B", allocation=alloc)
    assert sum_a["model_micro_cny"] == 20_000 and sum_a["search_credits"] == 4
    assert sum_b["model_micro_cny"] == 5_000 and sum_b["search_credits"] == 1
