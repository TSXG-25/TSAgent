"""Local project ledger. One integer micro-CNY balance across providers and processes."""
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, ROUND_CEILING
from pathlib import Path
import sqlite3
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


def reserve(stage: str, output_limit: int, *, model: str = "deepseek-flash",
            input_limit: int = MAX_INPUT, allocation: Allocation | None = None) -> Ticket:
    return _hold(stage, model, amount(model, input_limit, output_limit), allocation)


def allocate_mini(stage: str, ceiling: int) -> Ticket:
    """Reserve once on the primary. Repacking the same project never doubles its allocation."""
    if ceiling <= 0:
        raise ValueError("Expected a positive allocation")
    return _hold(stage, "mini-allocation", ceiling, None)


def _hold(stage: str, model: str, ceiling: int, allocation: Allocation | None) -> Ticket:
    path = Path.home() / ".tsagent" / "flash-planning.sqlite"
    month = month_now()
    if allocation:
        if month != allocation.month:
            raise ValueError("Mini allocation expired")
        path = allocation.ledger
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS charges(
            id INTEGER PRIMARY KEY, month TEXT, stage TEXT, amount INTEGER, settled INTEGER)""")
        if "model" not in {row[1] for row in db.execute("PRAGMA table_info(charges)")}:
            db.execute("ALTER TABLE charges ADD COLUMN model TEXT NOT NULL DEFAULT 'deepseek-flash'")
            db.execute("ALTER TABLE charges ADD COLUMN reserved INTEGER")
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
        row = db.execute("INSERT INTO charges(month,stage,amount,settled,model,reserved) VALUES(?,?,?,0,?,?)",
                         (month, stage, ceiling, model, ceiling))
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
