"""Saturn trigger rules — normalized representation + next-fire math.

Four kinds: interval (every N seconds), daily / weekdays / weekly
(calendar time-of-day in the user's timezone).  ``compute_next_fire``
always returns the first occurrence strictly after ``now`` — a schedule
missed while the app was off fires once on claim, then resumes at the
next regular slot (no catch-up bursts).
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

VALID_KINDS = ("interval", "daily", "weekdays", "weekly")


def normalize_trigger(trigger: Any, interval_seconds: int = 0) -> dict[str, Any]:
    """Canonical trigger dict.  ``None``/empty falls back to the legacy
    interval contract so pre-rule rows and callers keep working."""
    if not trigger:
        seconds = int(interval_seconds)
        if seconds < 1:
            raise ValueError("interval_seconds must be positive")
        return {"kind": "interval", "seconds": seconds}
    if not isinstance(trigger, Mapping):
        raise ValueError("trigger must be an object")
    kind = str(trigger.get("kind", ""))
    if kind == "interval":
        seconds = int(trigger.get("seconds") or interval_seconds)
        if seconds < 1:
            raise ValueError("trigger.seconds must be positive")
        return {"kind": "interval", "seconds": seconds}
    if kind not in VALID_KINDS:
        raise ValueError(f"trigger.kind must be one of {VALID_KINDS}")
    time_text = str(trigger.get("time", ""))
    try:
        hour, minute = (int(p) for p in time_text.split(":"))
    except ValueError:
        raise ValueError("trigger.time must be 'HH:MM'") from None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError("trigger.time must be 'HH:MM'")
    tz_name = str(trigger.get("tz", "")) or "UTC"
    try:
        ZoneInfo(tz_name)
    except Exception:
        raise ValueError(f"unknown trigger.tz: {tz_name}")
    out: dict[str, Any] = {
        "kind": kind,
        "time": f"{hour:02d}:{minute:02d}",
        "tz": tz_name,
    }
    if kind == "weekly":
        weekdays = [int(d) for d in trigger.get("weekdays") or []]
        if not weekdays or any(d < 0 or d > 6 for d in weekdays):
            raise ValueError("trigger.weekdays must be a non-empty list of 0-6 (0=Sunday)")
        out["weekdays"] = sorted(set(weekdays))
    return out


def _cron_weekday(day: Any) -> int:
    """Cron convention shared with the desktop UI: 0=Sunday … 6=Saturday
    (Python's ``date.weekday()`` is 0=Monday)."""
    return (day.weekday() + 1) % 7


def trigger_interval_seconds(trigger: dict[str, Any]) -> int:
    """Nominal interval for the legacy column (query ordering only —
    ``trigger_json`` is authoritative)."""
    if trigger["kind"] == "interval":
        return int(trigger["seconds"])
    return 86400


def compute_next_fire(trigger: dict[str, Any], now: datetime) -> str:
    """First fire time strictly after ``now`` (UTC ISO 'Z')."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    if trigger["kind"] == "interval":
        return _iso(now + timedelta(seconds=int(trigger["seconds"])))
    tz = ZoneInfo(trigger["tz"])
    hour, minute = (int(p) for p in trigger["time"].split(":"))
    local = now.astimezone(tz)
    for offset in range(0, 8):
        day = local.date() + timedelta(days=offset)
        if trigger["kind"] == "weekdays" and _cron_weekday(day) in (0, 6):
            continue
        if trigger["kind"] == "weekly" and _cron_weekday(day) not in trigger["weekdays"]:
            continue
        candidate = datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz)
        if candidate > now:
            return _iso(candidate)
    raise ValueError("trigger rule yields no next fire within 7 days")


def retry_delay_seconds(base: int, attempt: int) -> int:
    """Backoff for attempt N (1-indexed): base, 2*base, 4*base, …"""
    return int(base) * (2 ** (int(attempt) - 1))


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))
