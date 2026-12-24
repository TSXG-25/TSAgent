"""Local project ledger. One integer micro-CNY balance across providers and processes."""
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING
import json
from pathlib import Path
import sqlite3
from typing import Any
from zoneinfo import ZoneInfo

LIMIT = 100_000_000
MAX_INPUT = 1_048_576
# Upper rates per million tokens. OGrouter USD caps include the cache-write tier.
USD_CNY = Decimal("8")
USD_CAPS = {"kimi-k3": ("2", "10"), "qwen3.8-max": ("2.5", "6")}


@dataclass(frozen=True)
class Ticket:
    path: Path
    ident: int
    ceiling: int
    model: str


def amount(model: str, inputs: int, outputs: int) -> int:
    if min(inputs, outputs) < 0:
        raise ValueError("Negative usage")
    if model == "deepseek-flash":
        return 2 * inputs + 8 * outputs
    price_in, price_out = USD_CAPS[model]
    total = USD_CNY * (Decimal(price_in) * inputs + Decimal(price_out) * outputs)
    return int(total.to_integral_value(rounding=ROUND_CEILING))


@dataclass(frozen=True)
class Allocation:
    month: str
    limit: int
    ledger: Path


def month_now() -> str:
    return datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m")


def _ledger_path(allocation: Allocation | None = None) -> Path:
    return allocation.ledger if allocation else Path.home() / ".tsagent" / "flash-planning.sqlite"


def _ensure_schema(db: sqlite3.Connection) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS charges(
        id INTEGER PRIMARY KEY, month TEXT, stage TEXT, amount INTEGER, settled INTEGER)""")
    cols = {row[1] for row in db.execute("PRAGMA table_info(charges)")}
    if "model" not in cols:
        db.execute("ALTER TABLE charges ADD COLUMN model TEXT NOT NULL DEFAULT 'deepseek-flash'")
    if "reserved" not in cols:
        db.execute("ALTER TABLE charges ADD COLUMN reserved INTEGER")
    if "request_digest" not in cols:
        db.execute("ALTER TABLE charges ADD COLUMN request_digest TEXT NOT NULL DEFAULT ''")
    db.execute("""CREATE TABLE IF NOT EXISTS receipts(
        request_digest TEXT PRIMARY KEY,
        month TEXT NOT NULL,
        stage TEXT NOT NULL,
        model TEXT NOT NULL,
        response_text TEXT NOT NULL,
        receipt_json TEXT NOT NULL,
        charge_id INTEGER NOT NULL,
        created_at TEXT NOT NULL
    )""")


def budget_snapshot(
    *,
    month: str | None = None,
    allocation: Allocation | None = None,
) -> dict[str, Any]:
    """H1: Inspect current monthly spent, reserved, and remaining budget."""
    target_month = month or (allocation.month if allocation else month_now())
    limit = allocation.limit if allocation else LIMIT
    path = _ledger_path(allocation)
    if not path.exists():
        return {
            "month": target_month,
            "limit_micro_cny": limit,
            "spent_micro_cny": 0,
            "reserved_micro_cny": 0,
            "remaining_micro_cny": limit,
            "unsettled_count": 0,
        }
    with closing(sqlite3.connect(path)) as db:
        _ensure_schema(db)
        spent, = db.execute(
            "SELECT COALESCE(SUM(amount),0) FROM charges WHERE month=? AND settled=1",
            (target_month,),
        ).fetchone()
        reserved, unsettled = db.execute(
            "SELECT COALESCE(SUM(amount),0), COUNT(*) FROM charges WHERE month=? AND settled=0",
            (target_month,),
        ).fetchone()
    return {
        "month": target_month,
        "limit_micro_cny": limit,
        "spent_micro_cny": int(spent),
        "reserved_micro_cny": int(reserved),
        "remaining_micro_cny": max(0, limit - int(spent) - int(reserved)),
        "unsettled_count": int(unsettled),
    }


def lookup_receipt(
    request_digest: str,
    *,
    allocation: Allocation | None = None,
) -> tuple[str, dict[str, Any]] | None:
    """H4: Return a settled response + receipt if this exact request was already paid for."""
    if not request_digest:
        return None
    path = _ledger_path(allocation)
    if not path.exists():
        return None
    with closing(sqlite3.connect(path)) as db:
        _ensure_schema(db)
        row = db.execute(
            "SELECT response_text, receipt_json FROM receipts WHERE request_digest=?",
            (request_digest,),
        ).fetchone()
    if row is None:
        return None
    return str(row[0]), dict(json.loads(str(row[1])))


def has_unsettled_request(
    request_digest: str,
    *,
    allocation: Allocation | None = None,
) -> bool:
    """H4: Detect an in-flight/crashed reservation whose provider usage is still unknown."""
    if not request_digest:
        return False
    path = _ledger_path(allocation)
    if not path.exists():
        return False
    with closing(sqlite3.connect(path)) as db:
        _ensure_schema(db)
        row = db.execute(
            "SELECT 1 FROM charges WHERE request_digest=? AND settled=0 LIMIT 1",
            (request_digest,),
        ).fetchone()
    return row is not None


def record_receipt(
    ticket: Ticket,
    request_digest: str,
    response_text: str,
    receipt: dict[str, Any],
) -> None:
    """H4: Persist a settled receipt so duplicate deliveries never pay twice."""
    if not request_digest:
        return
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    with closing(sqlite3.connect(ticket.path)) as db, db:
        _ensure_schema(db)
        db.execute(
            """INSERT OR REPLACE INTO receipts
               (request_digest, month, stage, model, response_text, receipt_json, charge_id, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                request_digest,
                month_now(),
                str(receipt.get("stage") or ""),
                ticket.model,
                response_text,
                json.dumps(receipt, ensure_ascii=False),
                ticket.ident,
                now,
            ),
        )


def reserve(stage: str, output_limit: int, *, model: str = "deepseek-flash",
            input_limit: int = MAX_INPUT, allocation: Allocation | None = None,
            request_digest: str = "") -> Ticket:
    return _hold(stage, model, amount(model, input_limit, output_limit), allocation, request_digest=request_digest)


def allocate_mini(stage: str, ceiling: int) -> Ticket:
    """Reserve once on the primary. Repacking the same project never doubles its allocation."""
    if ceiling <= 0:
        raise ValueError("Expected a positive allocation")
    return _hold(stage, "mini-allocation", ceiling, None)


def _hold(stage: str, model: str, ceiling: int, allocation: Allocation | None, *, request_digest: str = "") -> Ticket:
    path = _ledger_path(allocation)
    month = month_now()
    if allocation and month != allocation.month:
        raise ValueError("Mini allocation expired")
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        _ensure_schema(db)
        if model == "mini-allocation":
            existing = db.execute("SELECT id,amount FROM charges WHERE month=? AND stage=? AND model=?",
                                  (month, stage, model)).fetchone()
            if existing:
                if existing[1] != ceiling:
                    raise ValueError("Allocation amount changed")
                return Ticket(path, existing[0], ceiling, model)
        spent, = db.execute("SELECT COALESCE(SUM(amount),0) FROM charges WHERE month=?", (month,)).fetchone()
        if spent + ceiling > (allocation.limit if allocation else LIMIT):
            raise ValueError("本月剩余额度不足以预留项目调用费用")
        row = db.execute(
            "INSERT INTO charges(month,stage,amount,settled,model,reserved,request_digest) VALUES(?,?,?,0,?,?,?)",
            (month, stage, ceiling, model, ceiling, request_digest),
        )
        assert row.lastrowid is not None
        return Ticket(path, row.lastrowid, ceiling, model)


def settle(ticket: Ticket, usage: dict) -> int:
    reasoning = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens", 0) if ticket.model in USD_CAPS else 0
    counts = (usage["prompt_tokens"], usage["completion_tokens"], reasoning)
    if any(type(n) is not int or n < 0 for n in counts):
        raise ValueError("Invalid usage")
    cost = amount(ticket.model, counts[0], counts[1] + counts[2])
    with closing(sqlite3.connect(ticket.path)) as db, db:
        if not db.execute("UPDATE charges SET amount=?,settled=1 WHERE id=? AND settled=0",
                          (cost, ticket.ident)).rowcount:
            raise ValueError("Reservation already settled")
    if cost > ticket.ceiling:
        raise ValueError("Reported cost exceeded reservation")
    return cost


# ── Stage 3 · Batch 3 (H5, H6, H7): Per-project accounting, reviewer ROI & offline continuation ──


def _ensure_project_ledger(db: sqlite3.Connection) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS work_item_costs(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id TEXT NOT NULL,
        model_micro_cny INTEGER NOT NULL DEFAULT 0,
        search_credits INTEGER NOT NULL DEFAULT 0,
        codex_calls INTEGER NOT NULL DEFAULT 0,
        elapsed_ms INTEGER NOT NULL DEFAULT 0,
        note TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL
    )""")


def record_work_item_cost(
    task_id: str,
    *,
    model_micro_cny: int = 0,
    search_credits: int = 0,
    codex_calls: int = 0,
    elapsed_ms: int = 0,
    note: str = "",
    allocation: Allocation | None = None,
) -> None:
    """H5: Record isolated per-work-item costs; search credits are never converted to model CNY."""
    if not task_id.strip():
        raise ValueError("task_id is required")
    if min(model_micro_cny, search_credits, codex_calls, elapsed_ms) < 0:
        raise ValueError("Costs cannot be negative")
    path = _ledger_path(allocation)
    path.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    with closing(sqlite3.connect(path)) as db, db:
        _ensure_project_ledger(db)
        db.execute(
            """INSERT INTO work_item_costs
               (task_id, model_micro_cny, search_credits, codex_calls, elapsed_ms, note, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (task_id.strip(), int(model_micro_cny), int(search_credits), int(codex_calls), int(elapsed_ms), note, now),
        )


def work_item_cost_summary(task_id: str, *, allocation: Allocation | None = None) -> dict[str, Any]:
    """H5: Return separate totals for model spend, search credits, coding calls, and elapsed time."""
    path = _ledger_path(allocation)
    if not path.exists():
        return {
            "task_id": task_id,
            "model_micro_cny": 0,
            "search_credits": 0,
            "codex_calls": 0,
            "elapsed_ms": 0,
        }
    with closing(sqlite3.connect(path)) as db:
        _ensure_project_ledger(db)
        row = db.execute(
            """SELECT COALESCE(SUM(model_micro_cny),0), COALESCE(SUM(search_credits),0),
                      COALESCE(SUM(codex_calls),0), COALESCE(SUM(elapsed_ms),0)
               FROM work_item_costs WHERE task_id=?""",
            (task_id.strip(),),
        ).fetchone()
    return {
        "task_id": task_id.strip(),
        "model_micro_cny": int(row[0]),
        "search_credits": int(row[1]),
        "codex_calls": int(row[2]),
        "elapsed_ms": int(row[3]),
    }


def evaluate_reviewer_roi(reviews: list[dict[str, Any]]) -> dict[str, Any]:
    """H6: Track what extra reviews actually discovered vs cost/time; flag paraphrase-only stages."""
    total_cost = sum(int(r.get("cost_micro_cny", 0)) for r in reviews)
    total_ms = sum(int(r.get("elapsed_ms", 0)) for r in reviews)
    total_new_findings = sum(int(r.get("new_findings_count", 0)) for r in reviews)
    consecutive_empty = 0
    for r in reversed(reviews):
        if int(r.get("new_findings_count", 0)) == 0:
            consecutive_empty += 1
        else:
            break
    recommend_prune = len(reviews) >= 3 and consecutive_empty >= 3
    return {
        "reviews_count": len(reviews),
        "total_new_findings": total_new_findings,
        "total_cost_micro_cny": total_cost,
        "total_elapsed_ms": total_ms,
        "consecutive_no_value_reviews": consecutive_empty,
        "recommend_prune": recommend_prune,
    }


def plan_offline_execution(
    steps: list[dict[str, Any]],
    *,
    online: bool,
    completed_step_ids: set[str] | None = None,
) -> dict[str, Any]:
    """H7: Keep running local steps while offline; defer cloud steps and skip finished local steps on reconnect."""
    done = set(completed_step_ids or ())
    run_now: list[str] = []
    blocked_offline: list[str] = []
    skipped_done: list[str] = []
    for step in steps:
        sid = str(step["step_id"])
        if sid in done:
            skipped_done.append(sid)
            continue
        if bool(step.get("requires_network")) and not online:
            blocked_offline.append(sid)
        else:
            run_now.append(sid)
    return {
        "online": online,
        "run_now": run_now,
        "blocked_offline": blocked_offline,
        "skipped_done": skipped_done,
    }
