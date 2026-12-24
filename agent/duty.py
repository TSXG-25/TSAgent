"""Mini duty helpers (Stage 3 Batch 3: I3, I4, I5, I6).

Keeps overnight status checks, unread folder indexing, foreground yield,
and single-host schedule leases simple, deterministic, and fail-fast.
"""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
from typing import Any


def check_repo_changes_before_brief(
    repo: Path,
    *,
    last_commit: str,
    last_test_ok: bool | None = None,
    current_test_ok: bool | None = None,
) -> dict[str, Any]:
    """I3: Run deterministic Git/test diff first; skip LLM daily rewrite when nothing changed."""
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo).decode().strip()
    dirty = subprocess.check_output(["git", "status", "--porcelain"], cwd=repo).decode().strip()
    changed_files: list[str] = []
    if last_commit and head != last_commit:
        out = subprocess.check_output(["git", "diff", "--name-only", last_commit, head], cwd=repo).decode().strip()
        changed_files = [line for line in out.splitlines() if line.strip()]
    test_changed = last_test_ok != current_test_ok
    has_changes = bool(changed_files or dirty or test_changed)
    return {
        "head_commit": head,
        "changed_files": changed_files,
        "dirty": bool(dirty),
        "test_changed": test_changed,
        "has_changes": has_changes,
        "should_call_llm": has_changes,
    }


class OvernightFolderIndexer:
    """I4: Fingerprint files in a watched folder so night 2 skips already-processed files."""

    def __init__(self, state_path: Path) -> None:
        self._state_path = state_path

    def _load(self) -> dict[str, str]:
        if not self._state_path.is_file():
            return {}
        return dict(json.loads(self._state_path.read_text(encoding="utf-8")))

    def _save(self, state: dict[str, str]) -> None:
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self._state_path)

    def scan_new_or_changed(self, folder: Path, *, mark_processed: bool = True) -> list[Path]:
        seen = self._load()
        pending: list[Path] = []
        updated = dict(seen)
        for path in sorted(p for p in folder.rglob("*") if p.is_file()):
            rel = str(path.relative_to(folder))
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if seen.get(rel) != digest:
                pending.append(path)
                updated[rel] = digest
        if mark_processed and pending:
            self._save(updated)
        return pending


class ForegroundActivityGuard:
    """I5: Yield background inference immediately whenever foreground work is active."""

    def __init__(self) -> None:
        self._active_tasks: set[str] = set()

    def begin_foreground(self, task_id: str) -> None:
        self._active_tasks.add(task_id)

    def end_foreground(self, task_id: str) -> None:
        self._active_tasks.discard(task_id)

    def allow_background_inference(self) -> bool:
        return not self._active_tasks


@dataclass(frozen=True)
class LeaseAcquisition:
    acquired: bool
    owner_host: str
    schedule_id: str
    fire_slot: str


class SingleHostScheduleLease:
    """I6: Exclusive SQLite lease ensuring two online machines emit only one run per schedule slot."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self._db_path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS schedule_leases(
                schedule_id TEXT NOT NULL,
                fire_slot TEXT NOT NULL,
                owner_host TEXT NOT NULL,
                acquired_at TEXT NOT NULL,
                PRIMARY KEY(schedule_id, fire_slot)
            )""")

    def try_acquire(self, schedule_id: str, fire_slot: str, host_id: str) -> LeaseAcquisition:
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with closing(sqlite3.connect(self._db_path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT owner_host FROM schedule_leases WHERE schedule_id=? AND fire_slot=?",
                (schedule_id, fire_slot),
            ).fetchone()
            if existing is not None:
                return LeaseAcquisition(
                    acquired=False,
                    owner_host=str(existing[0]),
                    schedule_id=schedule_id,
                    fire_slot=fire_slot,
                )
            db.execute(
                "INSERT INTO schedule_leases(schedule_id, fire_slot, owner_host, acquired_at) VALUES(?,?,?,?)",
                (schedule_id, fire_slot, host_id, now),
            )
            return LeaseAcquisition(
                acquired=True,
                owner_host=host_id,
                schedule_id=schedule_id,
                fire_slot=fire_slot,
            )
