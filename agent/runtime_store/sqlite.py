"""SQLite implementation of the v2.3B durable Runtime Store primitives.

The implementation deliberately contains no Provider, Tool, Workspace or
asyncio calls.  Every write transaction is short, synchronous and uses
``BEGIN IMMEDIATE``.  External side effects belong after a PREPARED intent and
before a later Finalization Bundle transaction (v2.3B-3/B-4).
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import sqlite3
import threading
import typing
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterator, Mapping, Sequence

from .contracts import (
    ArtifactCommitFact,
    DurableEventHead,
    DurableEventRecord,
    FenceGrant,
    FinalizationBundle,
    FinalizationFailurePoint,
    FinalizationResult,
    PreparedOperation,
    RevisionRecord,
    RunHead,
    AgentProfileRecord,
    ApprovalRecord,
    SessionParticipantRecord,
    EvaluationRecord,
    GraphExecutionNodeRecord,
    ModelEntryRecord,
    MotifRecord,
    PersonaDraftRecord,
    PersonaSuggestionRecord,
    PersonaVersionRecord,
    WorkflowGraphRecord,
    WorkspaceRecord,
    HandoffRecord,
    ScheduledFireRecord,
    ScheduledTaskRecord,
    ServiceStartReservation,
    SessionHead,
    RunReadSnapshot,
    RunOutputRecord,
    TaskHead,
    WorkItemRecord,
    WorkItemVerificationRecord,
)
from .errors import DurableStoreError, StoreErrorCode


if TYPE_CHECKING:
    from agent.interruption.contracts import CancellationIntent, InterruptionPhase
    from agent.interruption.store import DurableInterruptionRecord, InterruptionFailurePoint


SCHEMA_VERSION = "v2.3H4"
_MIGRATABLE_SCHEMA_VERSIONS = frozenset({
    "v2.3B-3",
    "v2.3C-3",
    "v2.3D-2",
    "v2.3H3",
})
# evaluations.verdict — two explicit categories share the column: scheduled
# execution outcomes (Saturn writes pass/fail/neutral internally) and human
# experiment verdicts (Earth submits keep_*/inconclusive via record_evaluation).
EXECUTION_EVALUATION_VERDICTS = ("pass", "fail", "neutral")
HUMAN_EVALUATION_VERDICTS = ("keep_candidate", "keep_baseline", "inconclusive")
EVALUATION_VERDICTS = EXECUTION_EVALUATION_VERDICTS + HUMAN_EVALUATION_VERDICTS

DEFAULT_BUSY_TIMEOUT_MS = 5_000
DEFAULT_WAL_AUTOCHECKPOINT = 1_000
WORKER_LEASE_SECONDS = 45
# Derived delegated-run sessions share this id marker — one canonical
# convention used at construction and anywhere they must be filtered out.
SUBTASK_SESSION_MARKER = ":subtask:"
_MAX_BUSY_TIMEOUT_MS = 60_000
_MAX_WAL_AUTOCHECKPOINT = 100_000

_WORK_ITEM_ROWS = """
    SELECT item.*, task.session_id, session.workspace_id
    FROM work_items AS item
    JOIN task_heads AS task
      ON task.tenant_id = item.tenant_id AND task.task_id = item.task_id
    JOIN session_heads AS session
      ON session.tenant_id = task.tenant_id AND session.session_id = task.session_id
"""

_WORK_ITEM_TASKS = """
    WITH RECURSIVE item_tasks(task_id) AS (
        SELECT task_id FROM work_items WHERE tenant_id = :tenant_id AND task_id = :task_id
        UNION ALL
        SELECT child.task_id FROM task_heads AS child
        JOIN item_tasks AS parent ON child.parent_task_id = parent.task_id
        WHERE child.tenant_id = :tenant_id
    )
"""

_FINISHED_ITEM_RUN = "run.run_status IN ('COMPLETED','FAILED_TERMINAL','TIMED_OUT','CANCELLED')"

_TERMINAL_RUN_STATUSES = frozenset({
    "COMPLETED",
    "FAILED_TERMINAL",
    "CANCELLED",
    "TIMED_OUT",
})

_EXPECTED_EVENT_FOR_STATUS: dict[str, frozenset[str]] = {
    "RUNNING": frozenset({"run_started", "run_resumed"}),
    "CANCELLING": frozenset({"run_cancelling"}),
    "COMPLETED": frozenset({"run_completed"}),
    "FAILED_TERMINAL": frozenset({"run_failed"}),
    "BLOCKED": frozenset({"run_blocked"}),
    "WAITING_USER": frozenset({"run_waiting_user"}),
    "SUSPENDED": frozenset({"run_suspended"}),
    "CANCELLED": frozenset({"run_cancelled"}),
    "TIMED_OUT": frozenset({"run_timed_out"}),
}

_ALLOWED_RUN_TRANSITIONS: dict[str, frozenset[str]] = {
    "CREATED": frozenset({"RUNNING", "CANCELLING", "FAILED_TERMINAL"}),
    "RUNNING": frozenset({
        "RUNNING", "CANCELLING", "COMPLETED", "FAILED_TERMINAL",
        "BLOCKED", "WAITING_USER", "SUSPENDED",
    }),
    "SUSPENDED": frozenset({"RUNNING", "CANCELLING"}),
    "WAITING_USER": frozenset({"RUNNING", "CANCELLING"}),
    "FAILED_RECOVERABLE": frozenset({"RUNNING", "CANCELLING"}),
    "CANCELLING": frozenset({"CANCELLED", "TIMED_OUT"}),
    "COMPLETED": frozenset({"COMPLETED"}),
    "FAILED_TERMINAL": frozenset({"FAILED_TERMINAL"}),
    "BLOCKED": frozenset({"RUNNING", "BLOCKED"}),
    "CANCELLED": frozenset({"CANCELLED"}),
    "TIMED_OUT": frozenset({"TIMED_OUT"}),
}

_ROW_RECORD_SPECS: dict[type, tuple[tuple[str, type], ...]] = {}


def _row_to_record(cls: type, row: sqlite3.Row) -> Any:
    specs = _ROW_RECORD_SPECS.get(cls)
    if specs is None:
        hints = typing.get_type_hints(cls)
        specs = tuple(
            (
                f.name,
                bool if hints.get(f.name) is bool
                else int if hints.get(f.name) is int
                else str,
            )
            for f in dataclasses.fields(cls)
        )
        _ROW_RECORD_SPECS[cls] = specs
    return cls(**{name: coerce(row[name]) for name, coerce in specs})


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _next_fire_for_row(row: sqlite3.Row, now_iso: str) -> str:
    """Next fire after claim — trigger rule is authoritative; rows
    without one keep the legacy interval semantics."""
    from ..service.schedule_rules import compute_next_fire, normalize_trigger

    trigger = normalize_trigger(
        json.loads(row["trigger_json"]) if row["trigger_json"] else None,
        int(row["interval_seconds"]),
    )
    return compute_next_fire(trigger, datetime.fromisoformat(now_iso.replace("Z", "+00:00")))


def _worker_lease_expiry() -> str:
    return (
        datetime.now(timezone.utc) + timedelta(seconds=WORKER_LEASE_SECONDS)
    ).isoformat().replace("+00:00", "Z")


def _digest_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _canonical_json(value: Any) -> str:
    """Encode only JSON-shaped data and reject process-local live objects."""

    def validate(item: Any, path: str) -> None:
        if item is None or isinstance(item, (str, int, bool)):
            return
        if isinstance(item, float):
            if item != item or item in (float("inf"), float("-inf")):
                raise DurableStoreError(
                    StoreErrorCode.INVALID_ARGUMENT,
                    f"non-finite float at {path}",
                )
            return
        if isinstance(item, Mapping):
            for key, child in item.items():
                if not isinstance(key, str):
                    raise DurableStoreError(
                        StoreErrorCode.INVALID_ARGUMENT,
                        f"JSON object key at {path} must be str",
                    )
                validate(child, f"{path}.{key}")
            return
        if isinstance(item, (list, tuple)):
            for index, child in enumerate(item):
                validate(child, f"{path}[{index}]")
            return
        raise DurableStoreError(
            StoreErrorCode.INVALID_ARGUMENT,
            f"live or non-JSON object at {path}: {type(item).__name__}",
        )

    validate(value, "payload")
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise DurableStoreError(
            StoreErrorCode.INVALID_ARGUMENT,
            "payload is not canonical JSON",
        ) from exc


def _require_text(value: str, label: str) -> str:
    result = str(value).strip()
    if not result:
        raise DurableStoreError(
            StoreErrorCode.INVALID_ARGUMENT,
            f"{label} must be non-empty",
        )
    return result


def _json_text_equal(left: str, right: str) -> bool:
    """Type-strict JSON equality — Python ``==`` conflates ``true``/``1``
    and ``false``/``0``, so canonical encodings are compared instead."""
    try:
        return _canonical_json(json.loads(left)) == _canonical_json(
            json.loads(right)
        )
    except DurableStoreError:
        return False
    except (TypeError, ValueError):
        return left == right


def _verify_store_identity(
    row: sqlite3.Row,
    *,
    schema_version: str,
    expected_store_generation: str | None,
) -> str:
    """Reject a store whose recorded identity may not be opened or
    migrated.  Returns the stored schema version."""
    stored_schema = str(row["schema_version"])
    if stored_schema != schema_version and not (
        stored_schema in _MIGRATABLE_SCHEMA_VERSIONS
        and schema_version == SCHEMA_VERSION
    ):
        raise DurableStoreError(
            StoreErrorCode.SCHEMA_INCOMPATIBLE,
            f"schema version mismatch: stored={stored_schema} expected={schema_version}",
        )
    if (
        expected_store_generation is not None
        and str(row["store_generation"]) != expected_store_generation
    ):
        raise DurableStoreError(
            StoreErrorCode.STORE_GENERATION_MISMATCH,
            "database generation differs from the expected generation",
        )
    return stored_schema


def _is_busy(error: BaseException) -> bool:
    return isinstance(error, sqlite3.OperationalError) and any(
        marker in str(error).lower()
        for marker in (
            "database is locked",
            "database table is locked",
            "database is busy",
        )
    )


def _busy_error(error: BaseException) -> DurableStoreError:
    return DurableStoreError(
        StoreErrorCode.STORE_BUSY,
        "SQLite writer lock exceeded the bounded busy timeout",
    )


# Concurrent first opens can collide while switching a new database to WAL.
# Serialize only the journal-mode switch, never normal reads or writes.
_wal_setup_lock = threading.Lock()


class SqliteRuntimeStore:
    """Single-database durable primitives with one connection per instance.

    A Store instance owns its SQLite connection.  It may be used by threads in
    the same process, but no connection is shared across processes.  Callers
    should create a new instance after process restart with the same database
    path and store generation.
    """

    def __init__(
        self,
        connection: sqlite3.Connection,
        *,
        path: str,
        schema_version: str,
        store_generation: str,
        busy_timeout_ms: int,
        wal_autocheckpoint: int,
    ) -> None:
        self._connection = connection
        connection.create_function("casefold", 1, str.casefold, deterministic=True)
        self._lock = threading.RLock()
        self.path = path
        self.schema_version = schema_version
        self.store_generation = store_generation
        self.busy_timeout_ms = busy_timeout_ms
        self.wal_autocheckpoint = wal_autocheckpoint
        self._closed = False

    @classmethod
    def open(
        cls,
        path: str | Path,
        *,
        expected_store_generation: str | None = None,
        schema_version: str = SCHEMA_VERSION,
        busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
        wal_autocheckpoint: int = DEFAULT_WAL_AUTOCHECKPOINT,
    ) -> "SqliteRuntimeStore":
        """Open or bootstrap a file-backed SQLite Runtime Store."""

        if isinstance(path, str) and path == ":memory:":
            raise DurableStoreError(
                StoreErrorCode.INVALID_ARGUMENT,
                "v2.3B requires a file-backed SQLite database",
            )
        if not 1 <= busy_timeout_ms <= _MAX_BUSY_TIMEOUT_MS:
            raise DurableStoreError(
                StoreErrorCode.INVALID_ARGUMENT,
                f"busy_timeout_ms must be between 1 and {_MAX_BUSY_TIMEOUT_MS}",
            )
        if not 1 <= wal_autocheckpoint <= _MAX_WAL_AUTOCHECKPOINT:
            raise DurableStoreError(
                StoreErrorCode.INVALID_ARGUMENT,
                f"wal_autocheckpoint must be between 1 and {_MAX_WAL_AUTOCHECKPOINT}",
            )
        schema_version = _require_text(schema_version, "schema_version")
        expected_generation = (
            _require_text(expected_store_generation, "expected_store_generation")
            if expected_store_generation is not None
            else None
        )

        database_path = Path(path)
        database_path.parent.mkdir(parents=True, exist_ok=True)
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(
                str(database_path),
                timeout=busy_timeout_ms / 1000.0,
                isolation_level=None,
                check_same_thread=False,
            )
            connection.row_factory = sqlite3.Row
            cls._configure_connection(
                connection,
                busy_timeout_ms=busy_timeout_ms,
                wal_autocheckpoint=wal_autocheckpoint,
            )
            stored_schema, generation = cls._bootstrap_schema(
                connection,
                schema_version=schema_version,
                expected_store_generation=expected_generation,
            )
            return cls(
                connection,
                path=str(database_path),
                schema_version=stored_schema,
                store_generation=generation,
                busy_timeout_ms=busy_timeout_ms,
                wal_autocheckpoint=wal_autocheckpoint,
            )
        except DurableStoreError:
            if connection is not None:
                connection.close()
            raise
        except sqlite3.OperationalError as exc:
            if connection is not None:
                connection.close()
            if _is_busy(exc):
                raise _busy_error(exc) from exc
            raise DurableStoreError(
                StoreErrorCode.SCHEMA_INCOMPATIBLE,
                f"SQLite bootstrap failed: {exc}",
            ) from exc
        except sqlite3.Error as exc:
            if connection is not None:
                connection.close()
            raise DurableStoreError(
                StoreErrorCode.SCHEMA_INCOMPATIBLE,
                f"SQLite bootstrap failed: {exc}",
            ) from exc

    @staticmethod
    def _configure_connection(
        connection: sqlite3.Connection,
        *,
        busy_timeout_ms: int,
        wal_autocheckpoint: int,
    ) -> None:
        with _wal_setup_lock:
            journal_mode = connection.execute("PRAGMA journal_mode = WAL").fetchone()[0]
        if journal_mode != "wal":
            raise DurableStoreError(
                StoreErrorCode.SCHEMA_INCOMPATIBLE,
                f"journal_mode must be WAL, got {journal_mode}",
            )
        connection.execute("PRAGMA synchronous = FULL")
        synchronous = int(connection.execute("PRAGMA synchronous").fetchone()[0])
        if synchronous != 2:
            raise DurableStoreError(
                StoreErrorCode.SCHEMA_INCOMPATIBLE,
                f"synchronous must be FULL(2), got {synchronous}",
            )
        connection.execute("PRAGMA foreign_keys = ON")
        foreign_keys = int(connection.execute("PRAGMA foreign_keys").fetchone()[0])
        if foreign_keys != 1:
            raise DurableStoreError(
                StoreErrorCode.SCHEMA_INCOMPATIBLE,
                "foreign_keys must be ON",
            )
        connection.execute(f"PRAGMA busy_timeout = {busy_timeout_ms}")
        actual_busy_timeout = int(
            connection.execute("PRAGMA busy_timeout").fetchone()[0]
        )
        if actual_busy_timeout != busy_timeout_ms:
            raise DurableStoreError(
                StoreErrorCode.SCHEMA_INCOMPATIBLE,
                f"busy_timeout mismatch: {actual_busy_timeout}",
            )
        connection.execute(f"PRAGMA wal_autocheckpoint = {wal_autocheckpoint}")
        actual_autocheckpoint = int(
            connection.execute("PRAGMA wal_autocheckpoint").fetchone()[0]
        )
        if actual_autocheckpoint != wal_autocheckpoint:
            raise DurableStoreError(
                StoreErrorCode.SCHEMA_INCOMPATIBLE,
                f"wal_autocheckpoint mismatch: {actual_autocheckpoint}",
            )
        # Durability-preserving performance pragmas: 64 MB page cache,
        # in-memory temp B-trees, and 256 MB mmap for faster reads.
        connection.execute("PRAGMA cache_size = -64000")
        connection.execute("PRAGMA temp_store = MEMORY")
        connection.execute("PRAGMA mmap_size = 268435456")

    @staticmethod
    def _bootstrap_schema(
        connection: sqlite3.Connection,
        *,
        schema_version: str,
        expected_store_generation: str | None,
    ) -> tuple[str, str]:
        try:
            # Identity check, schema DDL, column migrations and the metadata
            # write commit atomically in one writer transaction — a rejected
            # or failed bootstrap leaves no partial schema behind.
            schema_ddl = (
                """
                CREATE TABLE IF NOT EXISTS runtime_meta (
                    meta_id INTEGER PRIMARY KEY CHECK (meta_id = 1),
                    schema_version TEXT NOT NULL,
                    store_generation TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS session_heads (
                    tenant_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    user_id TEXT NOT NULL DEFAULT '',
                    store_generation TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    planet TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY (tenant_id, session_id)
                );

                CREATE TABLE IF NOT EXISTS task_heads (
                    tenant_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    parent_task_id TEXT NOT NULL DEFAULT '',
                    origin_planet TEXT NOT NULL DEFAULT '',
                    owner_profile_id TEXT NOT NULL DEFAULT '',
                    store_generation TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, task_id)
                );

                CREATE TABLE IF NOT EXISTS run_heads (
                    tenant_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    request_id TEXT NOT NULL,
                    task_id TEXT NOT NULL DEFAULT '',
                    current_revision INTEGER NOT NULL CHECK (current_revision >= 0),
                    current_digest TEXT NOT NULL,
                    current_writer_id TEXT NOT NULL DEFAULT '',
                    current_fence_token INTEGER NOT NULL CHECK (current_fence_token >= 0),
                    store_generation TEXT NOT NULL,
                    run_status TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, run_id)
                );

                CREATE TABLE IF NOT EXISTS work_items (
                    tenant_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    request_id TEXT NOT NULL,
                    original_text TEXT NOT NULL,
                    goal TEXT NOT NULL DEFAULT '',
                    next_step TEXT NOT NULL DEFAULT '',
                    adopted_verification_run_id TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    baseline_commit TEXT NOT NULL DEFAULT '',
                    repository_root TEXT NOT NULL DEFAULT '',
                    scope_requested INTEGER NOT NULL DEFAULT 0,
                    aelia_managed INTEGER NOT NULL DEFAULT 0,
                    working_commit TEXT NOT NULL DEFAULT '',
                    confirmed_plan_run_id TEXT NOT NULL DEFAULT '',
                    allowed_paths_json TEXT NOT NULL DEFAULT '[]',
                    verification_command TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY (tenant_id, task_id),
                    UNIQUE (tenant_id, user_id, request_id),
                    FOREIGN KEY (tenant_id, task_id)
                        REFERENCES task_heads (tenant_id, task_id),
                    FOREIGN KEY (tenant_id, task_id, adopted_verification_run_id)
                        REFERENCES work_item_verifications (tenant_id, task_id, run_id)
                );

                CREATE TABLE IF NOT EXISTS work_item_progress (
                    tenant_id TEXT NOT NULL, task_id TEXT NOT NULL, run_id TEXT NOT NULL,
                    progress_json TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, task_id, run_id),
                    FOREIGN KEY (tenant_id, task_id) REFERENCES work_items (tenant_id, task_id)
                );
                CREATE TABLE IF NOT EXISTS work_item_plans (
                    tenant_id TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, task_id),
                    FOREIGN KEY (tenant_id, task_id) REFERENCES work_items (tenant_id, task_id),
                    FOREIGN KEY (tenant_id, run_id) REFERENCES run_heads (tenant_id, run_id)
                );

                CREATE TABLE IF NOT EXISTS work_item_verifications (
                    tenant_id TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    base_commit TEXT NOT NULL,
                    candidate_commit TEXT NOT NULL,
                    command TEXT NOT NULL,
                    exit_code INTEGER NOT NULL,
                    checked_at TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, task_id, run_id),
                    FOREIGN KEY (tenant_id, task_id)
                        REFERENCES work_items (tenant_id, task_id),
                    FOREIGN KEY (tenant_id, run_id)
                        REFERENCES run_heads (tenant_id, run_id)
                );

                CREATE TABLE IF NOT EXISTS work_item_result_reviews (
                    tenant_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, run_id),
                    FOREIGN KEY (tenant_id, run_id) REFERENCES run_heads (tenant_id, run_id)
                );

                CREATE TABLE IF NOT EXISTS session_summaries (
                    tenant_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    through_updated_at TEXT NOT NULL,
                    through_run_id TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, session_id)
                );

                CREATE TABLE IF NOT EXISTS run_resume_revisions (
                    tenant_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    revision INTEGER NOT NULL CHECK (revision > 0),
                    parent_digest TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    payload_digest TEXT NOT NULL,
                    request_id TEXT NOT NULL,
                    writer_id TEXT NOT NULL,
                    fence_token INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, run_id, revision),
                    FOREIGN KEY (tenant_id, run_id)
                        REFERENCES run_heads (tenant_id, run_id)
                );

                CREATE TABLE IF NOT EXISTS checkpoints (
                    tenant_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    workflow_id TEXT NOT NULL,
                    checkpoint_id TEXT NOT NULL,
                    sequence_number INTEGER NOT NULL CHECK (sequence_number >= 0),
                    parent_checkpoint_id TEXT,
                    activation_attempt_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    payload_digest TEXT NOT NULL,
                    request_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, run_id, checkpoint_id),
                    UNIQUE (tenant_id, run_id, workflow_id, sequence_number),
                    FOREIGN KEY (tenant_id, run_id)
                        REFERENCES run_heads (tenant_id, run_id)
                );

                CREATE TABLE IF NOT EXISTS artifact_metadata (
                    tenant_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    artifact_id TEXT NOT NULL,
                    artifact_type TEXT NOT NULL,
                    digest TEXT NOT NULL,
                    reference TEXT NOT NULL,
                    exists_flag INTEGER NOT NULL CHECK (exists_flag IN (0, 1)),
                    verified INTEGER NOT NULL CHECK (verified IN (0, 1)),
                    verification_evidence_digest TEXT NOT NULL DEFAULT '',
                    producer_workflow_id TEXT NOT NULL,
                    producer_stage_id TEXT NOT NULL,
                    producer_task_id TEXT NOT NULL DEFAULT '',
                    created_revision INTEGER NOT NULL,
                    last_updated_revision INTEGER NOT NULL,
                    request_id TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, run_id, artifact_id),
                    FOREIGN KEY (tenant_id, run_id)
                        REFERENCES run_heads (tenant_id, run_id)
                );

                CREATE TABLE IF NOT EXISTS idempotency_ledger (
                    tenant_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    operation_id TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    operation_type TEXT NOT NULL,
                    request_digest TEXT NOT NULL,
                    expected_effect_digest TEXT NOT NULL,
                    effect_state TEXT NOT NULL CHECK (
                        effect_state IN ('PREPARED', 'STARTED', 'COMMITTED', 'FAILED', 'UNKNOWN')
                    ),
                    fence_token INTEGER NOT NULL CHECK (fence_token > 0),
                    external_reference TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    result_digest TEXT NOT NULL,
                    prepared_revision INTEGER NOT NULL,
                    committed_revision INTEGER,
                    request_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, run_id, idempotency_key),
                    UNIQUE (tenant_id, run_id, operation_id),
                    FOREIGN KEY (tenant_id, run_id)
                        REFERENCES run_heads (tenant_id, run_id)
                );

                CREATE TABLE IF NOT EXISTS run_fences (
                    tenant_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    writer_id TEXT NOT NULL,
                    fence_token INTEGER NOT NULL CHECK (fence_token > 0),
                    fence_epoch INTEGER NOT NULL CHECK (fence_epoch > 0),
                    acquired_at TEXT NOT NULL,
                    released_at TEXT,
                    PRIMARY KEY (tenant_id, run_id, fence_token),
                    UNIQUE (tenant_id, run_id, fence_epoch),
                    FOREIGN KEY (tenant_id, run_id)
                        REFERENCES run_heads (tenant_id, run_id)
                );

                CREATE TABLE IF NOT EXISTS run_worker_leases (
                    tenant_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    writer_id TEXT NOT NULL,
                    fence_token INTEGER NOT NULL CHECK (fence_token > 0),
                    heartbeat_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, run_id),
                    FOREIGN KEY (tenant_id, run_id)
                        REFERENCES run_heads (tenant_id, run_id)
                );

                CREATE TABLE IF NOT EXISTS run_event_heads (
                    tenant_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    latest_sequence INTEGER NOT NULL CHECK (latest_sequence >= 0),
                    retained_from_sequence INTEGER NOT NULL CHECK (
                        retained_from_sequence >= 0
                    ),
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, run_id),
                    FOREIGN KEY (tenant_id, run_id)
                        REFERENCES run_heads (tenant_id, run_id)
                );

                CREATE TABLE IF NOT EXISTS run_events (
                    tenant_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    sequence_number INTEGER NOT NULL CHECK (sequence_number > 0),
                    event_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    workflow_id TEXT,
                    stage_id TEXT,
                    task_id TEXT,
                    timestamp TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    payload_digest TEXT NOT NULL,
                    run_revision INTEGER NOT NULL CHECK (run_revision >= 0),
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, run_id, sequence_number),
                    UNIQUE (tenant_id, run_id, event_id),
                    FOREIGN KEY (tenant_id, run_id)
                        REFERENCES run_heads (tenant_id, run_id)
                );

                CREATE TABLE IF NOT EXISTS motifs (
                    tenant_id TEXT NOT NULL,
                    motif_id TEXT NOT NULL,
                    text TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'user',
                    status TEXT NOT NULL DEFAULT 'open',
                    assigned_task_id TEXT NOT NULL DEFAULT '',
                    resolution_run_id TEXT NOT NULL DEFAULT '',
                    resolution TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    store_generation TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, motif_id)
                );

                CREATE TABLE IF NOT EXISTS graph_execution_nodes (
                    tenant_id TEXT NOT NULL,
                    execution_id TEXT NOT NULL,
                    node_id TEXT NOT NULL,
                    graph_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    position INTEGER NOT NULL DEFAULT 0,
                    task_id TEXT NOT NULL DEFAULT '',
                    run_id TEXT NOT NULL DEFAULT '',
                    child_session_id TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    detail TEXT NOT NULL DEFAULT '',
                    driver_writer_id TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    store_generation TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, execution_id, node_id)
                );

                CREATE TABLE IF NOT EXISTS workflow_graphs (
                    tenant_id TEXT NOT NULL,
                    graph_id TEXT NOT NULL,
                    name TEXT NOT NULL DEFAULT '',
                    definition_json TEXT NOT NULL DEFAULT '{}',
                    owner TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    store_generation TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, graph_id)
                );

                CREATE TABLE IF NOT EXISTS evaluations (
                    tenant_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    eval_id TEXT NOT NULL,
                    name TEXT NOT NULL DEFAULT '',
                    run_id TEXT NOT NULL DEFAULT '',
                    baseline_ref TEXT NOT NULL DEFAULT '',
                    candidate_ref TEXT NOT NULL DEFAULT '',
                    score REAL NOT NULL DEFAULT 0.0,
                    verdict TEXT NOT NULL DEFAULT 'neutral',
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    store_generation TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, eval_id)
                );

                CREATE TABLE IF NOT EXISTS session_participants (
                    tenant_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    participant_id TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'member',
                    joined_at TEXT NOT NULL,
                    store_generation TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, session_id, participant_id)
                );

                CREATE TABLE IF NOT EXISTS workspace_registry (
                    tenant_id TEXT NOT NULL,
                    workspace_id TEXT NOT NULL,
                    display_name TEXT NOT NULL DEFAULT '',
                    path TEXT NOT NULL DEFAULT '',
                    paths_json TEXT NOT NULL DEFAULT '[]',
                    capabilities_json TEXT NOT NULL DEFAULT '[]',
                    default_profile_id TEXT NOT NULL DEFAULT '',
                    description TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    store_generation TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, workspace_id)
                );

                CREATE TABLE IF NOT EXISTS agent_profiles (
                    tenant_id TEXT NOT NULL,
                    profile_id TEXT NOT NULL,
                    display_name TEXT NOT NULL DEFAULT '',
                    planet_affinity TEXT NOT NULL DEFAULT '',
                    model_ref TEXT NOT NULL DEFAULT '',
                    skill_refs_json TEXT NOT NULL DEFAULT '[]',
                    permission_policy_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    store_generation TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, profile_id)
                );

                CREATE TABLE IF NOT EXISTS scheduled_tasks (
                    tenant_id TEXT NOT NULL,
                    schedule_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    request_text TEXT NOT NULL,
                    user_id TEXT NOT NULL DEFAULT '',
                    auto_eval INTEGER NOT NULL DEFAULT 0,
                    target_planet TEXT NOT NULL DEFAULT '',
                    interval_seconds INTEGER NOT NULL CHECK (interval_seconds > 0),
                    status TEXT NOT NULL DEFAULT 'ACTIVE',
                    next_fire_at TEXT NOT NULL,
                    last_fired_at TEXT NOT NULL DEFAULT '',
                    last_run_id TEXT NOT NULL DEFAULT '',
                    fire_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    store_generation TEXT NOT NULL,
                    trigger_json TEXT NOT NULL DEFAULT '',
                    retry_max INTEGER NOT NULL DEFAULT 0,
                    retry_interval_seconds INTEGER NOT NULL DEFAULT 60,
                    PRIMARY KEY (tenant_id, schedule_id)
                );

                CREATE TABLE IF NOT EXISTS scheduled_fires (
                    tenant_id TEXT NOT NULL,
                    fire_id TEXT NOT NULL,
                    schedule_id TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'scheduled',
                    run_id TEXT NOT NULL DEFAULT '',
                    session_id TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'RUNNING',
                    attempt INTEGER NOT NULL DEFAULT 1,
                    error TEXT NOT NULL DEFAULT '',
                    fired_at TEXT NOT NULL,
                    finished_at TEXT NOT NULL DEFAULT '',
                    retry_due_at TEXT NOT NULL DEFAULT '',
                    notified INTEGER NOT NULL DEFAULT 0,
                    acknowledged INTEGER NOT NULL DEFAULT 0,
                    runs_json TEXT NOT NULL DEFAULT '[]',
                    store_generation TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, fire_id)
                );

                CREATE TABLE IF NOT EXISTS persona_versions (
                    tenant_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    version_id TEXT NOT NULL,
                    core_json TEXT NOT NULL,
                    expression_json TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'manual',
                    suggestion_id TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '',
                    published_at TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    store_generation TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, version_id)
                );

                CREATE TABLE IF NOT EXISTS persona_drafts (
                    tenant_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    core_json TEXT NOT NULL,
                    expression_json TEXT NOT NULL,
                    base_version_id TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    store_generation TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, user_id)
                );

                CREATE TABLE IF NOT EXISTS persona_suggestions (
                    tenant_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    suggestion_id TEXT NOT NULL,
                    expression_json TEXT NOT NULL,
                    changed_fields_json TEXT NOT NULL,
                    quote TEXT NOT NULL DEFAULT '',
                    session_id TEXT NOT NULL DEFAULT '',
                    run_id TEXT NOT NULL DEFAULT '',
                    fact_id TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    created_at TEXT NOT NULL,
                    resolved_at TEXT NOT NULL DEFAULT '',
                    store_generation TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, suggestion_id)
                );

                CREATE TABLE IF NOT EXISTS venus_styles (
                    tenant_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    style_text TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, user_id)
                );

                CREATE TABLE IF NOT EXISTS user_settings (
                    tenant_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, user_id, key)
                );

                CREATE TABLE IF NOT EXISTS model_entries (
                    tenant_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    entry_id TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    model_id TEXT NOT NULL,
                    is_default INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    store_generation TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, entry_id)
                );

                CREATE TABLE IF NOT EXISTS run_handoffs (
                    tenant_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    handoff_id TEXT NOT NULL,
                    source_run_id TEXT NOT NULL,
                    source_task_id TEXT NOT NULL DEFAULT '',
                    target_task_id TEXT NOT NULL DEFAULT '',
                    target_run_id TEXT NOT NULL DEFAULT '',
                    target_planet TEXT NOT NULL DEFAULT '',
                    context_refs_json TEXT NOT NULL DEFAULT '[]',
                    approval_state TEXT NOT NULL DEFAULT 'not_required',
                    created_at TEXT NOT NULL,
                    store_generation TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, handoff_id)
                );

                CREATE TABLE IF NOT EXISTS run_approvals (
                    tenant_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    approval_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    scope TEXT NOT NULL DEFAULT '',
                    params_json TEXT NOT NULL DEFAULT '{}',
                    risk_level TEXT NOT NULL DEFAULT 'R1',
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    decided_by TEXT NOT NULL DEFAULT '',
                    decided_at TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    store_generation TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, run_id, approval_id),
                    FOREIGN KEY (tenant_id, run_id)
                        REFERENCES run_heads (tenant_id, run_id)
                );

                CREATE TABLE IF NOT EXISTS run_interruption_intents (
                    tenant_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    cancel_request_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    requested_by TEXT NOT NULL,
                    requested_at TEXT NOT NULL,
                    intent_phase TEXT NOT NULL CHECK (
                        intent_phase IN ('REQUESTED', 'OBSERVED', 'CANCELLING', 'FINALIZED')
                    ),
                    request_digest TEXT NOT NULL,
                    details_json TEXT NOT NULL,
                    details_digest TEXT NOT NULL,
                    created_revision INTEGER NOT NULL CHECK (created_revision > 0),
                    updated_revision INTEGER NOT NULL CHECK (updated_revision >= created_revision),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, run_id),
                    UNIQUE (tenant_id, cancel_request_id),
                    FOREIGN KEY (tenant_id, run_id)
                        REFERENCES run_heads (tenant_id, run_id)
                );

                CREATE TABLE IF NOT EXISTS run_outputs (
                    tenant_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    revision INTEGER NOT NULL CHECK (revision >= 0),
                    text TEXT NOT NULL,
                    evidence_ids_json TEXT NOT NULL,
                    artifact_ids_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, run_id, revision),
                    FOREIGN KEY (tenant_id, run_id)
                        REFERENCES run_heads (tenant_id, run_id)
                );

                CREATE INDEX IF NOT EXISTS idx_run_revisions_latest
                    ON run_resume_revisions (tenant_id, run_id, revision DESC);
                CREATE INDEX IF NOT EXISTS idx_run_fences_current
                    ON run_fences (tenant_id, run_id, fence_token DESC);
                CREATE INDEX IF NOT EXISTS idx_run_approvals_pending
                    ON run_approvals (tenant_id, session_id, status, created_at ASC);
                CREATE INDEX IF NOT EXISTS idx_run_events_replay
                    ON run_events (tenant_id, run_id, sequence_number ASC);
                CREATE INDEX IF NOT EXISTS idx_run_events_type
                    ON run_events (tenant_id, run_id, event_type, sequence_number DESC);
                CREATE INDEX IF NOT EXISTS idx_run_interruptions_request
                    ON run_interruption_intents (tenant_id, cancel_request_id);
                CREATE INDEX IF NOT EXISTS idx_run_outputs_session_latest
                    ON run_outputs (tenant_id, session_id, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_task_heads_session
                    ON task_heads (tenant_id, session_id, created_at ASC);
                CREATE INDEX IF NOT EXISTS idx_task_heads_parent
                    ON task_heads (tenant_id, parent_task_id);
                CREATE INDEX IF NOT EXISTS idx_run_heads_session
                    ON run_heads (tenant_id, session_id, updated_at DESC);
                CREATE INDEX IF NOT EXISTS idx_run_heads_status
                    ON run_heads (tenant_id, run_status);
                CREATE INDEX IF NOT EXISTS idx_session_heads_user
                    ON session_heads (tenant_id, user_id, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_artifact_metadata_session
                    ON artifact_metadata (tenant_id, session_id, updated_at DESC);
                CREATE INDEX IF NOT EXISTS idx_scheduled_tasks_due
                    ON scheduled_tasks (status, next_fire_at ASC);
                CREATE INDEX IF NOT EXISTS idx_scheduled_fires_schedule
                    ON scheduled_fires (tenant_id, schedule_id, fired_at DESC);
                CREATE INDEX IF NOT EXISTS idx_run_handoffs_target_run
                    ON run_handoffs (tenant_id, target_run_id);
                CREATE INDEX IF NOT EXISTS idx_run_handoffs_session
                    ON run_handoffs (tenant_id, session_id);
                CREATE INDEX IF NOT EXISTS idx_run_worker_leases_expires
                    ON run_worker_leases (expires_at ASC);
                CREATE INDEX IF NOT EXISTS idx_checkpoints_run_seq
                    ON checkpoints (tenant_id, run_id, sequence_number DESC);
                """
            )
            connection.execute("BEGIN IMMEDIATE")
            meta_table = connection.execute(
                "SELECT 1 FROM sqlite_master"
                " WHERE type = 'table' AND name = 'runtime_meta'"
            ).fetchone()
            row = (
                connection.execute(
                    """
                    SELECT schema_version, store_generation
                    FROM runtime_meta
                    WHERE meta_id = 1
                    """
                ).fetchone()
                if meta_table is not None
                else None
            )
            # Rejection must precede any schema mutation: an incompatible
            # version or foreign generation aborts before the first DDL.
            stored_schema = (
                _verify_store_identity(
                    row,
                    schema_version=schema_version,
                    expected_store_generation=expected_store_generation,
                )
                if row is not None
                else ""
            )
            # ``CREATE TABLE IF NOT EXISTS`` does not evolve existing
            # databases; column migrations below cover stores created
            # before a later column existed.
            for statement in schema_ddl.split(";"):
                statement = statement.strip()
                if statement:
                    connection.execute(statement)
            if "response_json" not in {row["name"] for row in connection.execute("PRAGMA table_info(run_approvals)")}:
                connection.execute("ALTER TABLE run_approvals ADD COLUMN response_json TEXT NOT NULL DEFAULT '{}'")
            head_columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(run_heads)")
            }
            if "task_id" not in head_columns:
                connection.execute(
                    "ALTER TABLE run_heads ADD COLUMN task_id TEXT NOT NULL DEFAULT ''"
                )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_run_heads_task"
                " ON run_heads (tenant_id, task_id, updated_at DESC)"
            )
            graph_node_columns = {
                str(row["name"])
                for row in connection.execute(
                    "PRAGMA table_info(graph_execution_nodes)"
                )
            }
            if "driver_writer_id" not in graph_node_columns:
                connection.execute(
                    "ALTER TABLE graph_execution_nodes ADD COLUMN driver_writer_id TEXT NOT NULL DEFAULT ''"
                )
            schedule_columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(scheduled_tasks)")
            }
            if schedule_columns and "user_id" not in schedule_columns:
                connection.execute(
                    "ALTER TABLE scheduled_tasks ADD COLUMN user_id TEXT NOT NULL DEFAULT ''"
                )
            if schedule_columns and "auto_eval" not in schedule_columns:
                connection.execute(
                    "ALTER TABLE scheduled_tasks ADD COLUMN auto_eval INTEGER NOT NULL DEFAULT 0"
                )
            if schedule_columns and "trigger_json" not in schedule_columns:
                connection.execute(
                    "ALTER TABLE scheduled_tasks ADD COLUMN trigger_json TEXT NOT NULL DEFAULT ''"
                )
            if schedule_columns and "retry_max" not in schedule_columns:
                connection.execute(
                    "ALTER TABLE scheduled_tasks ADD COLUMN retry_max INTEGER NOT NULL DEFAULT 0"
                )
            if schedule_columns and "retry_interval_seconds" not in schedule_columns:
                connection.execute(
                    "ALTER TABLE scheduled_tasks ADD COLUMN retry_interval_seconds INTEGER NOT NULL DEFAULT 60"
                )
            fire_columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(scheduled_fires)")
            }
            if fire_columns and "runs_json" not in fire_columns:
                connection.execute(
                    "ALTER TABLE scheduled_fires ADD COLUMN runs_json TEXT NOT NULL DEFAULT '[]'"
                )
            model_columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(model_entries)")
            }
            if "user_id" not in model_columns:
                # The old table recorded no owner. Keep the rows unassigned.
                connection.execute(
                    "ALTER TABLE model_entries ADD COLUMN user_id TEXT NOT NULL DEFAULT ''"
                )
            # Retired models stay visible for removal but cannot drive new runs.
            from agent.model_policy import is_deepseek_pro

            for entry in connection.execute(
                "SELECT tenant_id, entry_id, model_id FROM model_entries WHERE provider='deepseek' AND is_default=1"
            ).fetchall():
                if is_deepseek_pro(entry["model_id"]):
                    connection.execute(
                        "UPDATE model_entries SET is_default=0 WHERE tenant_id=? AND entry_id=?",
                        (entry["tenant_id"], entry["entry_id"]),
                    )
            ws_columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(workspace_registry)")
            }
            if ws_columns and "path" not in ws_columns:
                connection.execute(
                    "ALTER TABLE workspace_registry ADD COLUMN path TEXT NOT NULL DEFAULT ''"
                )
            if ws_columns and "paths_json" not in ws_columns:
                connection.execute(
                    "ALTER TABLE workspace_registry ADD COLUMN paths_json TEXT NOT NULL DEFAULT '[]'"
                )
            head_columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(session_heads)")
            }
            if head_columns and "workspace_id" not in head_columns:
                connection.execute(
                    "ALTER TABLE session_heads ADD COLUMN workspace_id TEXT NOT NULL DEFAULT ''"
                )
            if head_columns and "planet" not in head_columns:
                connection.execute(
                    "ALTER TABLE session_heads ADD COLUMN planet TEXT NOT NULL DEFAULT ''"
                )
            item_columns = {row["name"] for row in connection.execute("PRAGMA table_info(work_items)")}
            for name, default in (
                ("baseline_commit", "''"),
                ("working_commit", "''"),
                ("confirmed_plan_run_id", "''"),
                ("repository_root", "''"),
                ("allowed_paths_json", "'[]'"),
                ("verification_command", "''"),
            ):
                if name not in item_columns:
                    connection.execute(f"ALTER TABLE work_items ADD COLUMN {name} TEXT NOT NULL DEFAULT {default}")
            if "aelia_managed" not in item_columns:
                connection.execute("ALTER TABLE work_items ADD COLUMN aelia_managed INTEGER NOT NULL DEFAULT 0")
            if "scope_requested" not in item_columns:
                connection.execute("ALTER TABLE work_items ADD COLUMN scope_requested INTEGER NOT NULL DEFAULT 0")
                connection.execute("UPDATE work_items SET scope_requested = 1 WHERE baseline_commit <> ''")
            now = _now()
            if row is None:
                generation = expected_store_generation or uuid.uuid4().hex
                connection.execute(
                    """
                    INSERT INTO runtime_meta
                        (meta_id, schema_version, store_generation, created_at, updated_at)
                    VALUES (1, ?, ?, ?, ?)
                    """,
                    (schema_version, generation, now, now),
                )
                stored_schema = schema_version
            else:
                generation = str(row["store_generation"])
                if stored_schema != schema_version:
                    # Later versions add idempotent tables/indexes only;
                    # existing durable Run facts remain unchanged.
                    stored_schema = schema_version
                    connection.execute(
                        """
                        UPDATE runtime_meta
                        SET schema_version = ?, updated_at = ?
                        WHERE meta_id = 1
                        """,
                        (schema_version, now),
                    )
                connection.execute(
                    "UPDATE runtime_meta SET updated_at = ? WHERE meta_id = 1",
                    (now,),
                )
            connection.execute("COMMIT")
            return stored_schema, generation
        except sqlite3.OperationalError as exc:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            if _is_busy(exc):
                raise _busy_error(exc) from exc
            raise
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def connection(self) -> sqlite3.Connection:
        """Return the owned connection for diagnostics/tests only."""

        self._ensure_open()
        return self._connection

    def pragma_snapshot(self) -> dict[str, int | str]:
        """Return the verified connection settings."""

        with self._lock:
            self._ensure_open()
            return {
                "journal_mode": str(
                    self._connection.execute("PRAGMA journal_mode").fetchone()[0]
                ).lower(),
                "synchronous": int(
                    self._connection.execute("PRAGMA synchronous").fetchone()[0]
                ),
                "foreign_keys": int(
                    self._connection.execute("PRAGMA foreign_keys").fetchone()[0]
                ),
                "busy_timeout": int(
                    self._connection.execute("PRAGMA busy_timeout").fetchone()[0]
                ),
                "wal_autocheckpoint": int(
                    self._connection.execute("PRAGMA wal_autocheckpoint").fetchone()[0]
                ),
            }

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._connection.close()
            self._closed = True

    def __enter__(self) -> "SqliteRuntimeStore":
        self._ensure_open()
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def _ensure_open(self) -> None:
        if self._closed:
            raise DurableStoreError(
                StoreErrorCode.STORE_CLOSED,
                "SQLite Runtime Store is closed",
            )

    @contextmanager
    def _write_transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._ensure_open()
            try:
                self._connection.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as exc:
                if _is_busy(exc):
                    raise _busy_error(exc) from exc
                raise
            try:
                yield self._connection
                self._connection.execute("COMMIT")
            except Exception as exc:
                if self._connection.in_transaction:
                    self._connection.execute("ROLLBACK")
                if _is_busy(exc):
                    raise _busy_error(exc) from exc
                if isinstance(exc, sqlite3.IntegrityError):
                    raise DurableStoreError(
                        StoreErrorCode.INVALID_ARGUMENT,
                        "SQLite constraint rejected the Store operation",
                    ) from exc
                raise

    def _check_generation(self, expected_store_generation: str | None) -> None:
        if expected_store_generation is not None and expected_store_generation != self.store_generation:
            raise DurableStoreError(
                StoreErrorCode.STORE_GENERATION_MISMATCH,
                "store generation does not match this database",
            )

    def _fetch_head_tx(
        self,
        connection: sqlite3.Connection,
        tenant_id: str,
        run_id: str,
        *,
        session_id: str | None = None,
    ) -> sqlite3.Row:
        row = connection.execute(
            """
            SELECT tenant_id, session_id, run_id, request_id, task_id,
                   current_revision, current_digest, current_writer_id,
                   current_fence_token, store_generation, run_status, updated_at
            FROM run_heads
            WHERE tenant_id = ? AND run_id = ?
            """,
            (tenant_id, run_id),
        ).fetchone()
        if row is None:
            other_scope = connection.execute(
                "SELECT 1 FROM run_heads WHERE run_id = ? LIMIT 1",
                (run_id,),
            ).fetchone()
            if other_scope is not None:
                raise DurableStoreError(
                    StoreErrorCode.IDENTITY_MISMATCH,
                    "run belongs to another tenant scope",
                )
            raise DurableStoreError(
                StoreErrorCode.RUN_NOT_FOUND,
                f"run not found: {run_id}",
            )
        if session_id is not None and str(row["session_id"]) != session_id:
            raise DurableStoreError(
                StoreErrorCode.IDENTITY_MISMATCH,
                "session does not match the Run identity",
            )
        if str(row["store_generation"]) != self.store_generation:
            raise DurableStoreError(
                StoreErrorCode.STORE_GENERATION_MISMATCH,
                "Run head belongs to another store generation",
            )
        return row

    @staticmethod
    def _head_contract(row: sqlite3.Row) -> RunHead:
        return RunHead(
            tenant_id=str(row["tenant_id"]),
            session_id=str(row["session_id"]),
            run_id=str(row["run_id"]),
            request_id=str(row["request_id"]),
            current_revision=int(row["current_revision"]),
            current_digest=str(row["current_digest"]),
            current_writer_id=str(row["current_writer_id"]),
            current_fence_token=int(row["current_fence_token"]),
            store_generation=str(row["store_generation"]),
            run_status=str(row["run_status"]),
            updated_at=str(row["updated_at"]),
            task_id=str(row["task_id"]),
        )

    def initialize_run(
        self,
        tenant_id: str,
        session_id: str,
        run_id: str,
        request_id: str = "",
        *,
        task_id: str = "",
        run_status: str = "RUNNING",
        expected_store_generation: str | None = None,
    ) -> RunHead:
        tenant_id = _require_text(tenant_id, "tenant_id")
        session_id = _require_text(session_id, "session_id")
        run_id = _require_text(run_id, "run_id")
        run_status = _require_text(run_status, "run_status")
        self._check_generation(expected_store_generation)
        with self._write_transaction() as connection:
            try:
                connection.execute(
                    """
                    INSERT INTO run_heads
                        (tenant_id, session_id, run_id, request_id, task_id,
                         current_revision, current_digest, current_writer_id,
                         current_fence_token, store_generation, run_status, updated_at)
                    VALUES (?, ?, ?, ?, ?, 0, '', '', 0, ?, ?, ?)
                    """,
                    (
                        tenant_id,
                        session_id,
                        run_id,
                        str(request_id),
                        str(task_id),
                        self.store_generation,
                        run_status,
                        _now(),
                    ),
                )
            except sqlite3.IntegrityError:
                # Re-read inside the same transaction and make duplicate
                # creation idempotent only for the exact Run identity.
                row = self._fetch_head_tx(
                    connection,
                    tenant_id,
                    run_id,
                    session_id=session_id,
                )
                return self._head_contract(row)
            return self._head_contract(
                self._fetch_head_tx(connection, tenant_id, run_id, session_id=session_id)
            )

    def reserve_service_start(
        self,
        tenant_id: str,
        session_id: str,
        *,
        requested_run_id: str | None,
        request_id: str,
        request_digest: str,
        writer_id: str,
        external_reference: str,
        task_id: str = "",
        expected_store_generation: str | None = None,
        schedule_fire: ScheduledFireRecord | None = None,
        work_item: tuple[str, WorkItemRecord] | None = None,
        continuation: tuple[str, str] | None = None,
        verification_command: str = "",
    ) -> ServiceStartReservation:
        """Atomically reserve a public ``start_run`` request.

        The reservation reuses the durable idempotency ledger but performs
        request lookup, Run creation, first fence acquisition, and PREPARED
        intent publication in one ``BEGIN IMMEDIATE`` transaction.  This is
        what makes an omitted client run_id safe under concurrent callers.
        """

        tenant_id = _require_text(tenant_id, "tenant_id")
        session_id = _require_text(session_id, "session_id")
        request_id = _require_text(request_id, "request_id")
        request_digest = _require_text(request_digest, "request_digest")
        writer_id = _require_text(writer_id, "writer_id")
        self._check_generation(expected_store_generation)
        with self._write_transaction() as connection:
            existing = connection.execute(
                """
                SELECT tenant_id, session_id, run_id, operation_id,
                       idempotency_key, operation_type, request_digest,
                       expected_effect_digest, effect_state, fence_token,
                       external_reference, result_json, result_digest,
                       prepared_revision, committed_revision, request_id,
                       created_at, updated_at
                FROM idempotency_ledger
                WHERE tenant_id = ? AND idempotency_key = ?
                ORDER BY prepared_revision ASC
                LIMIT 1
                """,
                (tenant_id, request_id),
            ).fetchone()
            if existing is not None:
                if (
                    str(existing["operation_type"]) != "service.start_run"
                    or str(existing["request_digest"]) != request_digest
                ):
                    raise DurableStoreError(
                        StoreErrorCode.IDEMPOTENCY_CONFLICT,
                        "request_id is bound to a different Service operation",
                    )
                if str(existing["session_id"]) != session_id:
                    raise DurableStoreError(
                        StoreErrorCode.IDENTITY_MISMATCH,
                        "request_id belongs to another session scope",
                    )
                head = self._head_contract(
                    self._fetch_head_tx(
                        connection,
                        tenant_id,
                        str(existing["run_id"]),
                        session_id=session_id,
                    )
                )
                if schedule_fire is not None:
                    self._link_schedule_fire_tx(
                        connection, schedule_fire, head.run_id, required=False
                    )
                return ServiceStartReservation(
                    head=head,
                    intent=self._prepared_contract(
                        existing,
                        store_generation=self.store_generation,
                    ),
                    created=False,
                )

            run_id = _require_text(
                requested_run_id or f"run-{uuid.uuid4().hex}",
                "run_id",
            )
            if schedule_fire is not None:
                self._link_schedule_fire_tx(
                    connection, schedule_fire, run_id, required=True
                )
            occupied = connection.execute(
                "SELECT 1 FROM run_heads WHERE tenant_id = ? AND run_id = ?",
                (tenant_id, run_id),
            ).fetchone()
            if occupied is not None:
                raise DurableStoreError(
                    StoreErrorCode.RUN_INDEX_CONFLICT,
                    "requested run_id is already occupied",
                )

            self._converge_orphans_tx(
                connection,
                tenant_id,
                session_id,
            )

            if work_item is not None:
                user_id, approved = work_item
                if self._read_work_item(connection, tenant_id, user_id, approved.task_id) != approved:
                    raise DurableStoreError(
                        StoreErrorCode.INVALID_ARGUMENT, "work item changed before dispatch",
                    )
                if continuation:
                    connection.execute(
                        """UPDATE work_items SET working_commit=?, next_step=?, updated_at=?
                           WHERE tenant_id=? AND user_id=? AND task_id=?""",
                        (*continuation, _now(), tenant_id, user_id, approved.task_id),
                    )
                if verification_command:
                    connection.execute(
                        """UPDATE work_items SET verification_command=?, updated_at=?
                           WHERE tenant_id=? AND user_id=? AND task_id=?""",
                        (verification_command, _now(), tenant_id, user_id, approved.task_id),
                    )
                self._insert_task_head_tx(
                    connection, tenant_id, session_id, task_id,
                    parent_task_id=approved.task_id, origin_planet="mars",
                )

            now = _now()
            connection.execute(
                """
                INSERT INTO run_heads
                    (tenant_id, session_id, run_id, request_id, task_id,
                     current_revision, current_digest, current_writer_id,
                     current_fence_token, store_generation, run_status, updated_at)
                VALUES (?, ?, ?, ?, ?, 0, '', ?, 1, ?, 'CREATED', ?)
                """,
                (
                    tenant_id,
                    session_id,
                    run_id,
                    request_id,
                    task_id,
                    writer_id,
                    self.store_generation,
                    now,
                ),
            )
            connection.execute(
                """
                INSERT INTO run_fences
                    (tenant_id, session_id, run_id, writer_id, fence_token,
                     fence_epoch, acquired_at, released_at)
                VALUES (?, ?, ?, ?, 1, 1, ?, NULL)
                """,
                (tenant_id, session_id, run_id, writer_id, now),
            )
            self._put_worker_lease_tx(
                connection,
                tenant_id,
                session_id,
                run_id,
                writer_id,
                1,
            )

            operation_id = uuid.uuid4().hex
            intent_payload = {
                "effect_state": "PREPARED",
                "expected_effect_digest": "",
                "external_reference": external_reference,
                "idempotency_key": request_id,
                "operation_id": operation_id,
                "operation_type": "service.start_run",
                "request_digest": request_digest,
            }
            payload_json = _canonical_json(intent_payload)
            payload_digest = _digest_text(payload_json)
            connection.execute(
                """
                INSERT INTO idempotency_ledger
                    (tenant_id, session_id, run_id, operation_id,
                     idempotency_key, operation_type, request_digest,
                     expected_effect_digest, effect_state, fence_token,
                     external_reference, result_json, result_digest,
                     prepared_revision, committed_revision, request_id,
                     created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 'service.start_run', ?, '', 'PREPARED',
                        1, ?, 'null', ?, 1, NULL, ?, ?, ?)
                """,
                (
                    tenant_id,
                    session_id,
                    run_id,
                    operation_id,
                    request_id,
                    request_digest,
                    external_reference,
                    _digest_text("null"),
                    request_id,
                    now,
                    now,
                ),
            )
            connection.execute(
                """
                INSERT INTO run_resume_revisions
                    (tenant_id, session_id, run_id, revision, parent_digest,
                     payload_json, payload_digest, request_id, writer_id,
                     fence_token, created_at)
                VALUES (?, ?, ?, 1, '', ?, ?, ?, ?, 1, ?)
                """,
                (
                    tenant_id,
                    session_id,
                    run_id,
                    payload_json,
                    payload_digest,
                    request_id,
                    writer_id,
                    now,
                ),
            )
            connection.execute(
                """
                UPDATE run_heads
                SET current_revision = 1, current_digest = ?, updated_at = ?
                WHERE tenant_id = ? AND run_id = ? AND current_revision = 0
                """,
                (payload_digest, now, tenant_id, run_id),
            )
            created_payload = {
                "request_id": request_id,
                "request_digest": request_digest,
            }
            created_payload_json = _canonical_json(created_payload)
            self._append_event_tx(
                connection,
                tenant_id=tenant_id,
                session_id=session_id,
                run_id=run_id,
                event_id=f"run-created:{run_id}:{request_id}",
                event_type_value="run_created",
                timestamp=now,
                optional_ids={
                    "workflow_id": None,
                    "stage_id": None,
                    "task_id": None,
                },
                payload_json=created_payload_json,
                payload_digest=_digest_text(created_payload_json),
                run_revision=1,
            )
            row = self._fetch_head_tx(
                connection,
                tenant_id,
                run_id,
                session_id=session_id,
            )
            intent_row = connection.execute(
                """
                SELECT tenant_id, session_id, run_id, operation_id,
                       idempotency_key, operation_type, request_digest,
                       expected_effect_digest, effect_state, fence_token,
                       external_reference, result_json, result_digest,
                       prepared_revision, committed_revision, request_id,
                       created_at, updated_at
                FROM idempotency_ledger
                WHERE tenant_id = ? AND run_id = ? AND idempotency_key = ?
                """,
                (tenant_id, run_id, request_id),
            ).fetchone()
            assert intent_row is not None
            return ServiceStartReservation(
                head=self._head_contract(row),
                intent=self._prepared_contract(
                    intent_row,
                    store_generation=self.store_generation,
                ),
                created=True,
            )

    def get_run_head(
        self,
        tenant_id: str,
        run_id: str,
        *,
        session_id: str | None = None,
    ) -> RunHead | None:
        tenant_id = _require_text(tenant_id, "tenant_id")
        run_id = _require_text(run_id, "run_id")
        if session_id is not None:
            session_id = _require_text(session_id, "session_id")
        with self._lock:
            self._ensure_open()
            row = self._connection.execute(
                """
                SELECT tenant_id, session_id, run_id, request_id, task_id,
                       current_revision, current_digest, current_writer_id,
                       current_fence_token, store_generation, run_status, updated_at
                FROM run_heads
                WHERE tenant_id = ? AND run_id = ?
                """,
                (tenant_id, run_id),
            ).fetchone()
            if row is None:
                return None
            if session_id is not None and str(row["session_id"]) != session_id:
                raise DurableStoreError(
                    StoreErrorCode.IDENTITY_MISMATCH,
                    "session does not match the Run identity",
                )
            if str(row["store_generation"]) != self.store_generation:
                raise DurableStoreError(
                    StoreErrorCode.STORE_GENERATION_MISMATCH,
                    "Run head belongs to another store generation",
                )
            return self._head_contract(row)

    def session_run_stats(
        self,
        tenant_id: str,
    ) -> dict[str, tuple[int, "RunHead"]]:
        """Per-session run count + latest run (by updated_at) in one query —
        the session catalog's aggregate, avoiding one list_run_heads per
        session row."""
        tenant_id = _require_text(tenant_id, "tenant_id")
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                """
                SELECT tenant_id, session_id, run_id, request_id, task_id,
                       current_revision, current_digest, current_writer_id,
                       current_fence_token, store_generation, run_status, updated_at,
                       run_count
                FROM (
                    SELECT *, COUNT(*) OVER (PARTITION BY session_id) AS run_count,
                           ROW_NUMBER() OVER (
                               PARTITION BY session_id ORDER BY updated_at DESC
                           ) AS rn
                    FROM run_heads
                    WHERE tenant_id = ? AND store_generation = ?
                )
                WHERE rn = 1
                """,
                (tenant_id, self.store_generation),
            ).fetchall()
            return {
                str(row["session_id"]): (int(row["run_count"]), self._head_contract(row))
                for row in rows
            }

    def list_run_heads(
        self,
        tenant_id: str,
        session_id: str,
        *,
        task_id: str | None = None,
        limit: int = 100,
    ) -> list[RunHead]:
        tenant_id = _require_text(tenant_id, "tenant_id")
        session_id = _require_text(session_id, "session_id")
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                """
                SELECT tenant_id, session_id, run_id, request_id, task_id,
                       current_revision, current_digest, current_writer_id,
                       current_fence_token, store_generation, run_status, updated_at
                FROM run_heads
                WHERE tenant_id = ? AND session_id = ?
                  AND (? = '' OR task_id = ?)
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (
                    tenant_id,
                    session_id,
                    str(task_id or ""),
                    str(task_id or ""),
                    int(limit),
                ),
            ).fetchall()
            return [
                self._head_contract(row)
                for row in rows
                if str(row["store_generation"]) == self.store_generation
            ]

    def list_run_heads_tenant(
        self,
        tenant_id: str,
        *,
        origin_planet: "str | None" = None,
        limit: int = 100,
    ) -> list[RunHead]:
        """Tenant-wide run catalog across all sessions — Omni's aggregate
        view. ``origin_planet`` filters durable workstation ownership when
        given ("" = runs without a workstation claim)."""
        tenant_id = _require_text(tenant_id, "tenant_id")
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                """
                SELECT rh.tenant_id, rh.session_id, rh.run_id, rh.request_id, rh.task_id,
                       rh.current_revision, rh.current_digest, rh.current_writer_id,
                       rh.current_fence_token, rh.store_generation, rh.run_status, rh.updated_at
                FROM run_heads rh
                LEFT JOIN task_heads th
                  ON th.tenant_id = rh.tenant_id AND th.task_id = rh.task_id
                WHERE rh.tenant_id = ?
                  AND (? IS NULL OR COALESCE(th.origin_planet, '') = ?)
                ORDER BY rh.updated_at DESC
                LIMIT ?
                """,
                (
                    tenant_id,
                    origin_planet,
                    "" if origin_planet is None else origin_planet,
                    int(limit),
                ),
            ).fetchall()
            return [
                self._head_contract(row)
                for row in rows
                if str(row["store_generation"]) == self.store_generation
            ]

    def list_runs_for_task(
        self,
        tenant_id: str,
        task_id: str,
        *,
        limit: int = 200,
    ) -> list[RunHead]:
        """Runs attached to a Task regardless of session — delegated Runs
        execute in derived child sessions."""
        tenant_id = _require_text(tenant_id, "tenant_id")
        task_id = _require_text(task_id, "task_id")
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                """
                SELECT tenant_id, session_id, run_id, request_id, task_id,
                       current_revision, current_digest, current_writer_id,
                       current_fence_token, store_generation, run_status, updated_at
                FROM run_heads
                WHERE tenant_id = ? AND task_id = ?
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (tenant_id, task_id, int(limit)),
            ).fetchall()
            return [
                self._head_contract(row)
                for row in rows
                if str(row["store_generation"]) == self.store_generation
            ]

    def create_task_head(
        self,
        tenant_id: str,
        session_id: str,
        task_id: str,
        *,
        parent_task_id: str = "",
        origin_planet: str = "",
        owner_profile_id: str = "",
    ) -> "TaskHead":
        tenant_id = _require_text(tenant_id, "tenant_id")
        session_id = _require_text(session_id, "session_id")
        task_id = _require_text(task_id, "task_id")
        with self._write_transaction() as connection:
            existing = connection.execute(
                """
                SELECT tenant_id, session_id, task_id, parent_task_id,
                       origin_planet, owner_profile_id, store_generation, created_at
                FROM task_heads
                WHERE tenant_id = ? AND task_id = ?
                """,
                (tenant_id, task_id),
            ).fetchone()
            if existing is not None:
                return self._task_contract(existing)
            return self._insert_task_head_tx(
                connection, tenant_id, session_id, task_id,
                parent_task_id=str(parent_task_id),
                origin_planet=str(origin_planet),
                owner_profile_id=str(owner_profile_id),
            )

    def _insert_task_head_tx(
        self,
        connection: sqlite3.Connection,
        tenant_id: str,
        session_id: str,
        task_id: str,
        *,
        parent_task_id: str = "",
        origin_planet: str = "",
        owner_profile_id: str = "",
    ) -> TaskHead:
        created_at = _now()
        connection.execute(
            """
            INSERT INTO task_heads
                (tenant_id, session_id, task_id, parent_task_id, origin_planet,
                 owner_profile_id, store_generation, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (tenant_id, session_id, task_id, parent_task_id, origin_planet,
             owner_profile_id, self.store_generation, created_at),
        )
        return TaskHead(
            tenant_id=tenant_id,
            session_id=session_id,
            task_id=task_id,
            parent_task_id=parent_task_id,
            origin_planet=origin_planet,
            owner_profile_id=owner_profile_id,
            store_generation=self.store_generation,
            created_at=created_at,
        )

    def get_task_head(
        self,
        tenant_id: str,
        task_id: str,
        *,
        session_id: str | None = None,
    ) -> "TaskHead | None":
        tenant_id = _require_text(tenant_id, "tenant_id")
        task_id = _require_text(task_id, "task_id")
        with self._lock:
            self._ensure_open()
            row = self._connection.execute(
                """
                SELECT tenant_id, session_id, task_id, parent_task_id,
                       origin_planet, owner_profile_id, store_generation, created_at
                FROM task_heads
                WHERE tenant_id = ? AND task_id = ?
                """,
                (tenant_id, task_id),
            ).fetchone()
            if row is None:
                return None
            if session_id is not None and str(row["session_id"]) != session_id:
                return None
            if str(row["store_generation"]) != self.store_generation:
                return None
            return self._task_contract(row)

    def create_work_item(
        self, tenant_id: str, user_id: str, request_id: str, original_text: str, *,
        workspace_id: str = "", repository_root: str = "", baseline_commit: str = "",
    ) -> WorkItemRecord:
        with self._write_transaction() as connection:
            existing = connection.execute(
                _WORK_ITEM_ROWS + " WHERE item.tenant_id = ? AND item.user_id = ?"
                " AND item.request_id = ?",
                (tenant_id, user_id, request_id),
            ).fetchone()
            if existing is not None:
                if existing["original_text"] != original_text or (workspace_id and existing["workspace_id"] != workspace_id):
                    raise DurableStoreError(
                        StoreErrorCode.IDEMPOTENCY_CONFLICT,
                        "work item request was already used with different text",
                    )
                return self._work_item_contract(existing)

            suffix = uuid.uuid4().hex
            session_id, task_id = f"item-{suffix}", f"task-{suffix}"
            self._insert_session_tx(
                connection, tenant_id, session_id, user_id, role="owner", planet="sun",
            )
            self._insert_task_head_tx(
                connection, tenant_id, session_id, task_id, origin_planet="sun",
            )
            now = _now()
            connection.execute(
                """
                INSERT INTO work_items
                    (tenant_id, user_id, task_id, request_id, original_text, created_at, updated_at,
                     repository_root, baseline_commit)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (tenant_id, user_id, task_id, request_id, original_text, now, now, repository_root, baseline_commit),
            )
            if workspace_id:
                self._assign_session_workspace_tx(connection, tenant_id, session_id, workspace_id)
            return self._read_work_item(connection, tenant_id, user_id, task_id)

    def list_work_items(
        self, tenant_id: str, user_id: str, *, limit: int = 100,
        exclude: set[str] | None = None, query: str = "",
    ) -> list[WorkItemRecord]:
        sql = _WORK_ITEM_ROWS + " WHERE item.tenant_id = :tenant AND item.user_id = :user"
        params: dict[str, Any] = {"tenant": tenant_id, "user": user_id, "limit": limit}
        if exclude:
            sql += " AND item.task_id NOT IN (SELECT value FROM json_each(:hidden))"
            params["hidden"] = json.dumps(list(exclude))
        if query:
            params["needle"] = query.casefold()
            sql += """
                AND (instr(casefold(item.original_text), :needle)
                  OR instr(casefold(item.goal), :needle)
                  OR instr(casefold(item.next_step), :needle)
                  OR instr(casefold(item.repository_root), :needle)
                  OR EXISTS (
                      SELECT 1 FROM work_item_verifications v
                      WHERE v.tenant_id = item.tenant_id AND v.task_id = item.task_id
                        AND (instr(casefold(v.command), :needle)
                          OR instr(casefold(v.candidate_commit), :needle)))
                  OR EXISTS (
                      SELECT 1 FROM artifact_metadata a
                      WHERE a.tenant_id = item.tenant_id AND a.session_id = task.session_id
                        AND (instr(casefold(a.reference), :needle)
                          OR instr(casefold(a.artifact_id), :needle))))
            """
        sql += " ORDER BY item.updated_at DESC, item.task_id LIMIT :limit"
        with self._lock:
            self._ensure_open()
            return [self._work_item_contract(row) for row in self._connection.execute(sql, params)]

    def get_work_item(self, tenant_id: str, user_id: str, task_id: str) -> WorkItemRecord:
        with self._lock:
            self._ensure_open()
            return self._read_work_item(self._connection, tenant_id, user_id, task_id)

    def prepare_work_item(
        self, tenant_id: str, user_id: str, task_id: str, *, prompt: str, note: str,
        workspace_id: str, repository_root: str, baseline_commit: str, rewind_base: str,
        improve_run_id: str, rewind_draft: str | None,
    ) -> WorkItemRecord:
        """Edit the instruction before planning. Moving the adopted pointer never rewrites the user's checkout."""
        with self._write_transaction() as connection:
            item = self._read_work_item(connection, tenant_id, user_id, task_id)
            if item.repository_root and item.repository_root != repository_root:
                raise DurableStoreError(StoreErrorCode.INVALID_ARGUMENT, "work item already belongs to a repository")
            self._assign_session_workspace_tx(connection, tenant_id, item.session_id, workspace_id)
            adopted = item.adopted_verification_run_id
            working = item.working_commit
            if improve_run_id:
                receipt = self.get_work_item_verification(tenant_id, task_id, improve_run_id)
                if receipt.exit_code:
                    raise DurableStoreError(StoreErrorCode.INVALID_ARGUMENT, "choose a passing version to improve")
                working = receipt.candidate_commit if improve_run_id != adopted else ""
            elif rewind_draft is not None:
                # Editing an optimization restores its draft base without adopting it.
                working, adopted = rewind_base, rewind_draft or None
            elif rewind_base:
                working = ""
                adopted = None
                if rewind_base != item.baseline_commit:
                    row = connection.execute(
                        """SELECT run_id FROM work_item_verifications
                           WHERE tenant_id=? AND task_id=? AND exit_code=0 AND candidate_commit=?""",
                        (tenant_id, task_id, rewind_base),
                    ).fetchone()
                    if row is None:
                        raise DurableStoreError(StoreErrorCode.INVALID_ARGUMENT, "missing verified start version")
                    adopted = row["run_id"]
            connection.execute("DELETE FROM work_item_plans WHERE tenant_id=? AND task_id=?", (tenant_id, task_id))
            connection.execute(
                """UPDATE work_items SET goal=?, next_step=?, repository_root=?, baseline_commit=?,
                   adopted_verification_run_id=?, working_commit=?, confirmed_plan_run_id='', allowed_paths_json='[]', verification_command='', aelia_managed=0,
                   scope_requested=1, updated_at=? WHERE tenant_id=? AND task_id=?""",
                (prompt, note, repository_root, item.baseline_commit or baseline_commit,
                 adopted, working, _now(), tenant_id, task_id),
            )
            return self._read_work_item(connection, tenant_id, user_id, task_id)

    def work_item_plan_proposal(self, tenant_id: str, run_id: str) -> dict[str, Any]:
        with self._lock:
            row = self._connection.execute(
                """SELECT payload_json FROM run_events
                   WHERE tenant_id=? AND run_id=? AND event_type='project.planned'""",
                (tenant_id, run_id),
            ).fetchone()
            return json.loads(row["payload_json"]) if row else {}

    def work_item_run_requests(self, tenant_id: str, task_id: str) -> dict[str, str]:
        """Load the recorded prompts and bases in one query without materializing run snapshots."""
        with self._lock:
            rows = self._connection.execute(
                _WORK_ITEM_TASKS + """
                SELECT run.run_id, intent.external_reference FROM run_heads run
                JOIN item_tasks t ON t.task_id=run.task_id
                JOIN idempotency_ledger intent ON intent.tenant_id=run.tenant_id AND intent.run_id=run.run_id
                WHERE run.tenant_id=:tenant_id AND run.store_generation=:generation
                AND intent.operation_type='service.start_run'""",
                {"tenant_id": tenant_id, "task_id": task_id, "generation": self.store_generation},
            )
            return {row["run_id"]:row["external_reference"] for row in rows}

    def begin_work_item_plan(self, tenant_id: str, user_id: str, task_id: str, run_id: str) -> WorkItemRecord:
        with self._write_transaction() as connection:
            item = self._read_work_item(connection, tenant_id, user_id, task_id)
            if item.repository_root and not item.allowed_paths:
                connection.execute(
                    """UPDATE work_items SET scope_requested=1, goal=CASE WHEN goal='' THEN original_text ELSE goal END
                       WHERE tenant_id=? AND task_id=?""", (tenant_id, task_id),
                )
                item = self._read_work_item(connection, tenant_id, user_id, task_id)
            connection.execute(
                """UPDATE work_items SET confirmed_plan_run_id = '' WHERE tenant_id = ? AND task_id = ?""",
                (tenant_id, task_id),
            )
            connection.execute(
                """INSERT INTO work_item_plans (tenant_id, task_id, run_id) VALUES (?, ?, ?)
                   ON CONFLICT(tenant_id, task_id) DO UPDATE SET run_id = excluded.run_id""",
                (tenant_id, task_id, run_id),
            )
            return item

    def work_item_plan(self, tenant_id: str, user_id: str, task_id: str) -> str:
        with self._lock:
            self._ensure_open()
            row = self._connection.execute(
                """SELECT p.run_id FROM work_item_plans p JOIN work_items w USING (tenant_id, task_id)
                   WHERE p.tenant_id = ? AND w.user_id = ? AND p.task_id = ?""",
                (tenant_id, user_id, task_id),
            ).fetchone()
            return row["run_id"] if row else ""

    def read_work_item_plan_text(
        self, tenant_id: str, user_id: str, task_id: str, plan_run_id: str,
    ) -> str:
        """Read a historical plan run's text only if it belongs to this user's work item."""
        with self._lock:
            self._ensure_open()
            item = self._read_work_item(self._connection, tenant_id, user_id, task_id)
            row = self._connection.execute(
                """SELECT 1 FROM run_events
                   WHERE tenant_id = ? AND run_id = ? AND event_type = 'project.planned'
                     AND json_extract(payload_json, '$.task_id') = ?
                   LIMIT 1""",
                (tenant_id, plan_run_id, item.task_id),
            ).fetchone()
            if row is None:
                raise DurableStoreError(
                    StoreErrorCode.IDENTITY_MISMATCH,
                    "previous_plan_run_id does not belong to this work item",
                )
        snap = self.read_run_snapshot(tenant_id, plan_run_id)
        return snap.output.text if snap.output and snap.output.text else ""

    def latest_work_item_research(self, tenant_id: str, task_id: str) -> dict[str, Any] | None:
        """Return the latest durable project.research event metadata for a work item."""
        with self._lock:
            self._ensure_open()
            row = self._connection.execute(
                """SELECT run_id, session_id, payload_json
                   FROM run_events
                   WHERE tenant_id = ? AND event_type = 'project.research'
                     AND json_extract(payload_json, '$.task_id') = ?
                   ORDER BY created_at DESC, sequence_number DESC
                   LIMIT 1""",
                (tenant_id, task_id),
            ).fetchone()
            if row is None:
                return None
            return {
                "run_id": str(row["run_id"]),
                "session_id": str(row["session_id"]),
                "payload": json.loads(str(row["payload_json"])),
            }

    def request_work_item_scope(self, tenant_id: str, user_id: str, task_id: str) -> WorkItemRecord:
        with self._write_transaction() as connection:
            connection.execute(
                """UPDATE work_items SET scope_requested = 1, updated_at = ?
                   WHERE tenant_id = ? AND user_id = ? AND task_id = ? AND scope_requested = 0""",
                (_now(), tenant_id, user_id, task_id),
            )
            return self._read_work_item(connection, tenant_id, user_id, task_id)

    def append_work_item_note(self, tenant_id: str, user_id: str, task_id: str, text: str) -> None:
        # A chat note must not write back a stale goal or reset confirmed scope.
        with self._write_transaction() as connection:
            connection.execute(
                """UPDATE work_items SET next_step =
                   CASE WHEN next_step = '' THEN ? ELSE next_step || char(10) || ? END,
                   updated_at = ? WHERE tenant_id = ? AND user_id = ? AND task_id = ?""",
                (text, text, _now(), tenant_id, user_id, task_id),
            )

    def update_work_item(
        self, tenant_id: str, user_id: str, task_id: str, *, goal: str, next_step: str,
        draft_if_empty: bool = False,
    ) -> WorkItemRecord:
        with self._write_transaction() as connection:
            if draft_if_empty:
                # Research must never replace an edit, clear a note or revoke confirmed scope.
                item = self._read_work_item(connection, tenant_id, user_id, task_id)
                if item.goal.strip() or item.allowed_paths:
                    return item
                next_step = item.next_step
            connection.execute(
                """
                UPDATE work_items SET
                    aelia_managed = CASE WHEN goal = ? THEN aelia_managed ELSE 0 END,
                    confirmed_plan_run_id = CASE WHEN goal = ? THEN confirmed_plan_run_id ELSE '' END,
                    allowed_paths_json = CASE WHEN goal = ? THEN allowed_paths_json ELSE '[]' END,
                    verification_command = CASE WHEN goal = ? THEN verification_command ELSE '' END,
                    goal = ?, next_step = ?, updated_at = ?
                WHERE tenant_id = ? AND user_id = ? AND task_id = ?
                """,
                (goal, goal, goal, goal, goal, next_step, _now(), tenant_id, user_id, task_id),
            )
            return self._read_work_item(connection, tenant_id, user_id, task_id)

    def confirm_work_item(
        self,
        tenant_id: str,
        user_id: str,
        task_id: str,
        *,
        workspace_id: str,
        registered_path: str,
        repository_root: str,
        baseline_commit: str,
        goal: str,
        allowed_paths: tuple[str, ...],
        verification_command: str,
        aelia_managed: bool = False,
        confirmed_plan_run_id: str = "",
    ) -> WorkItemRecord:
        with self._write_transaction() as connection:
            item = self._read_work_item(connection, tenant_id, user_id, task_id)
            workspace = connection.execute(
                "SELECT path FROM workspace_registry WHERE tenant_id = ? AND workspace_id = ?",
                (tenant_id, workspace_id),
            ).fetchone()
            if workspace is None or workspace["path"] != registered_path:
                raise DurableStoreError(StoreErrorCode.INVALID_ARGUMENT, "workspace changed during confirmation")
            if item.repository_root and item.repository_root != repository_root:
                raise DurableStoreError(StoreErrorCode.INVALID_ARGUMENT, "work item already belongs to a repository")
            self._assign_session_workspace_tx(connection, tenant_id, item.session_id, workspace_id)
            connection.execute(
                """
                UPDATE work_items SET scope_requested = 1, repository_root = ?, baseline_commit = ?, goal = ?,
                    allowed_paths_json = ?, verification_command = ?, aelia_managed = ?, confirmed_plan_run_id = ?, updated_at = ?
                WHERE tenant_id = ? AND user_id = ? AND task_id = ?
                """,
                (repository_root, item.baseline_commit or baseline_commit, goal,
                 _canonical_json(allowed_paths), verification_command, aelia_managed, confirmed_plan_run_id, _now(), tenant_id, user_id, task_id),
            )
            return self._read_work_item(connection, tenant_id, user_id, task_id)

    def work_item_progress(self, tenant_id: str, task_id: str) -> dict[str, dict]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT run_id, progress_json FROM work_item_progress WHERE tenant_id=? AND task_id=?",
                (tenant_id, task_id),
            )
            return {row["run_id"]: json.loads(row["progress_json"]) for row in rows}

    def save_work_item_progress(self, tenant_id: str, task_id: str, run_id: str, progress: dict,
                                artifact: ArtifactCommitFact | None = None, *,
                                writer_id: str, fence_token: int) -> None:
        with self._write_transaction() as conn:
            head = self._fetch_head_tx(conn, tenant_id, run_id)
            self._renew_worker_lease_tx(conn, tenant_id, head["session_id"], run_id, writer_id, fence_token)
            member = conn.execute(
                _WORK_ITEM_TASKS + " SELECT 1 FROM item_tasks WHERE task_id = :run_task_id",
                {"tenant_id": tenant_id, "task_id": task_id, "run_task_id": head["task_id"]},
            ).fetchone()
            if member is None:
                raise DurableStoreError(StoreErrorCode.IDENTITY_MISMATCH, "Run is outside the work item")
            conn.execute(
                """INSERT INTO work_item_progress VALUES (?, ?, ?, ?)
                   ON CONFLICT(tenant_id, task_id, run_id) DO UPDATE SET progress_json=excluded.progress_json""",
                (tenant_id, task_id, run_id, json.dumps(progress, ensure_ascii=False)),
            )
            if artifact:
                self._insert_artifact_facts_tx(
                    conn, tenant_id=tenant_id, session_id=head["session_id"], run_id=run_id,
                    revision=head["current_revision"], request_id=head["request_id"], artifacts=[artifact],
                )

    def verified_rework_sources(self, tenant_id: str, task_id: str) -> set[str]:
        with self._lock:
            rows = self._connection.execute("""
                SELECT json_extract(e.payload_json, '$.feedback_run_id') AS source
                FROM work_item_verifications v JOIN run_events e
                  ON e.tenant_id = v.tenant_id AND e.run_id = v.run_id
                WHERE v.tenant_id = ? AND v.task_id = ?
                  AND (e.event_type = 'run_completed' OR
                       (e.event_type = 'run_failed' AND json_extract(e.payload_json, '$.failure_class') = 'verification'))
            """, (tenant_id, task_id))
            return {row["source"] for row in rows if row["source"]}

    def count_active_coding_runs(self) -> int:
        # The Codex account is shared by all work items on this backend.
        with self._lock:
            return int(self._connection.execute("""
                SELECT count(*) FROM run_heads r
                JOIN task_heads t ON t.tenant_id=r.tenant_id AND t.task_id=r.task_id
                JOIN work_items w ON w.tenant_id=t.tenant_id AND w.task_id=t.parent_task_id
                WHERE r.store_generation=? AND r.run_status IN ('CREATED','RUNNING')
            """, (self.store_generation,)).fetchone()[0])

    def list_work_item_runs(self, tenant_id: str, task_id: str) -> list[RunHead]:
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                _WORK_ITEM_TASKS + """
                SELECT run.* FROM run_heads AS run
                JOIN item_tasks AS task ON run.task_id = task.task_id
                WHERE run.tenant_id = :tenant_id AND run.store_generation = :generation
                ORDER BY run.updated_at DESC, run.run_id
                """,
                {"tenant_id": tenant_id, "task_id": task_id, "generation": self.store_generation},
            ).fetchall()
            return [self._head_contract(row) for row in rows]

    def record_work_item_verification(
        self,
        tenant_id: str,
        task_id: str,
        run_id: str,
        *,
        base_commit: str,
        candidate_commit: str,
        command: str,
        exit_code: int,
    ) -> WorkItemVerificationRecord:
        """Persist the verifier's receipt. One Run checks one fixed candidate."""
        receipt = WorkItemVerificationRecord(
            run_id=run_id,
            base_commit=_require_text(base_commit, "base_commit"),
            candidate_commit=_require_text(candidate_commit, "candidate_commit"),
            command=command,
            exit_code=exit_code,
            checked_at=_now(),
        )
        with self._write_transaction() as connection:
            head = self._fetch_head_tx(connection, tenant_id, run_id)
            self._insert_work_item_verification_tx(connection, tenant_id, task_id, head, receipt)
        return receipt

    @staticmethod
    def _insert_work_item_verification_tx(
        connection: sqlite3.Connection,
        tenant_id: str,
        task_id: str,
        head: sqlite3.Row,
        receipt: WorkItemVerificationRecord,
    ) -> None:
        member = connection.execute(
            _WORK_ITEM_TASKS + " SELECT 1 FROM item_tasks WHERE task_id = :run_task_id",
            {"tenant_id": tenant_id, "task_id": task_id, "run_task_id": head["task_id"]},
        ).fetchone()
        if member is None or receipt.run_id != head["run_id"]:
            raise DurableStoreError(
                StoreErrorCode.IDENTITY_MISMATCH, "verification is for a different work item Run",
            )
        connection.execute(
            """
            INSERT INTO work_item_verifications
                (tenant_id, task_id, run_id, base_commit, candidate_commit,
                 command, exit_code, checked_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (tenant_id, task_id, receipt.run_id, receipt.base_commit, receipt.candidate_commit,
             receipt.command, receipt.exit_code, receipt.checked_at),
        )

    def work_item_base_commit(self, tenant_id: str, item: WorkItemRecord) -> str:
        if item.working_commit:
            return item.working_commit
        if item.adopted_verification_run_id is None:
            return item.baseline_commit
        return self.get_work_item_verification(
            tenant_id, item.task_id, item.adopted_verification_run_id,
        ).candidate_commit

    def get_work_item_verification(
        self, tenant_id: str, task_id: str, run_id: str
    ) -> WorkItemVerificationRecord:
        with self._lock:
            self._ensure_open()
            row = self._connection.execute(
                """
                SELECT run_id, base_commit, candidate_commit, command, exit_code, checked_at
                FROM work_item_verifications WHERE tenant_id = ? AND task_id = ? AND run_id = ?
                """,
                (tenant_id, task_id, run_id),
            ).fetchone()
            if row is None:
                raise DurableStoreError(StoreErrorCode.INVALID_ARGUMENT, "work item verification not found")
            return WorkItemVerificationRecord(**dict(row))

    def list_work_item_verifications(
        self, tenant_id: str, task_id: str
    ) -> list[WorkItemVerificationRecord]:
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                """
                SELECT run_id, base_commit, candidate_commit, command, exit_code, checked_at
                FROM work_item_verifications WHERE tenant_id = ? AND task_id = ?
                ORDER BY checked_at DESC, run_id
                """,
                (tenant_id, task_id),
            ).fetchall()
            return [WorkItemVerificationRecord(**dict(row)) for row in rows]

    def adopt_work_item_version(
        self, tenant_id: str, user_id: str, task_id: str, run_id: str
    ) -> WorkItemRecord:
        with self._write_transaction() as connection:
            current = self._read_work_item(connection, tenant_id, user_id, task_id)
            receipt = connection.execute(
                """
                SELECT exit_code FROM work_item_verifications
                WHERE tenant_id = ? AND task_id = ? AND run_id = ?
                """,
                (tenant_id, task_id, run_id),
            ).fetchone()
            if receipt is None or receipt["exit_code"] != 0:
                raise DurableStoreError(
                    StoreErrorCode.INVALID_ARGUMENT,
                    "choose a verification that passed for this work item",
                )
            if current.adopted_verification_run_id == run_id and not current.working_commit:
                return current
            connection.execute(
                """INSERT OR IGNORE INTO work_item_result_reviews (tenant_id, run_id)
                   SELECT tenant_id, run_id FROM work_item_verifications
                   WHERE tenant_id = ? AND task_id = ? AND run_id IN (?, ?)""",
                (tenant_id, task_id, run_id, current.adopted_verification_run_id),
            )
            connection.execute(
                """
                UPDATE work_items SET adopted_verification_run_id = ?, working_commit = '', updated_at = ?
                WHERE tenant_id = ? AND user_id = ? AND task_id = ?
                """,
                (run_id, _now(), tenant_id, user_id, task_id),
            )
            prog_row = connection.execute(
                "SELECT progress_json FROM work_item_progress WHERE tenant_id = ? AND task_id = ? AND run_id = ?",
                (tenant_id, task_id, run_id),
            ).fetchone()
            if prog_row is not None:
                prog = json.loads(prog_row["progress_json"])
                if prog.pop("reverted", None) is not None or prog.pop("apply_error", None) is not None:
                    connection.execute(
                        "UPDATE work_item_progress SET progress_json = ? WHERE tenant_id = ? AND task_id = ? AND run_id = ?",
                        (json.dumps(prog, ensure_ascii=False), tenant_id, task_id, run_id),
                    )
            return self._read_work_item(connection, tenant_id, user_id, task_id)

    def revert_work_item_version(
        self, tenant_id: str, user_id: str, task_id: str, run_id: str,
    ) -> WorkItemRecord:
        with self._write_transaction() as connection:
            current = self._read_work_item(connection, tenant_id, user_id, task_id)
            receipt = connection.execute(
                """
                SELECT base_commit, candidate_commit, exit_code FROM work_item_verifications
                WHERE tenant_id = ? AND task_id = ? AND run_id = ?
                """,
                (tenant_id, task_id, run_id),
            ).fetchone()
            if receipt is None:
                raise DurableStoreError(StoreErrorCode.NOT_FOUND, f"unknown work item verification: {run_id}")
            previous = connection.execute(
                """
                SELECT run_id FROM work_item_verifications
                WHERE tenant_id = ? AND task_id = ? AND run_id != ?
                  AND candidate_commit = ? AND exit_code = 0
                ORDER BY checked_at DESC, run_id
                LIMIT 1
                """,
                (tenant_id, task_id, run_id, receipt["base_commit"]),
            ).fetchone()
            restored_run_id = previous["run_id"] if previous is not None else None
            if current.adopted_verification_run_id == run_id or current.working_commit == receipt["candidate_commit"]:
                connection.execute(
                    """
                    UPDATE work_items SET adopted_verification_run_id = ?, working_commit = '', updated_at = ?
                    WHERE tenant_id = ? AND user_id = ? AND task_id = ?
                    """,
                    (restored_run_id, _now(), tenant_id, user_id, task_id),
                )
            prog_row = connection.execute(
                "SELECT progress_json FROM work_item_progress WHERE tenant_id = ? AND task_id = ? AND run_id = ?",
                (tenant_id, task_id, run_id),
            ).fetchone()
            if prog_row is not None:
                prog = json.loads(prog_row["progress_json"])
                prog["reverted"] = True
                connection.execute(
                    "UPDATE work_item_progress SET progress_json = ? WHERE tenant_id = ? AND task_id = ? AND run_id = ?",
                    (json.dumps(prog, ensure_ascii=False), tenant_id, task_id, run_id),
                )
            return self._read_work_item(connection, tenant_id, user_id, task_id)

    def review_work_item_result(self, tenant_id: str, user_id: str, task_id: str, run_id: str) -> WorkItemRecord:
        with self._write_transaction() as connection:
            item = self._read_work_item(connection, tenant_id, user_id, task_id)
            run = connection.execute(
                _WORK_ITEM_TASKS + f"""
                SELECT 1 FROM run_heads AS run JOIN item_tasks USING (task_id)
                WHERE run.tenant_id = :tenant_id AND run.run_id = :run_id AND {_FINISHED_ITEM_RUN}
                """, {"tenant_id": tenant_id, "task_id": task_id, "run_id": run_id},
            ).fetchone()
            if run is None:
                raise DurableStoreError(StoreErrorCode.INVALID_ARGUMENT, "choose a finished run of this work item")
            connection.execute(
                "INSERT OR IGNORE INTO work_item_result_reviews VALUES (?, ?)", (tenant_id, run_id),
            )
            return item

    def list_pending_work_item_actions(self, tenant_id: str, user_id: str, limit: int) -> list[dict[str, Any]]:
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(f"""
                WITH RECURSIVE owned AS (
                    SELECT * FROM work_items WHERE tenant_id = :tenant AND user_id = :user
                ), tree(root, task_id) AS (
                    SELECT task_id, task_id FROM owned
                    UNION ALL
                    SELECT tree.root, child.task_id FROM tree JOIN task_heads AS child
                      ON child.parent_task_id = tree.task_id AND child.tenant_id = :tenant
                )
                SELECT 'work_item_scope' AS kind, item.task_id AS task_id, task.session_id AS session_id, '' AS run_id,
                       item.original_text AS title, item.updated_at AS created_at
                FROM owned AS item JOIN task_heads AS task
                  ON task.tenant_id = :tenant AND task.task_id = item.task_id
                WHERE item.scope_requested = 1 AND item.allowed_paths_json = '[]'
                UNION ALL
                SELECT 'work_item_result', item.task_id, run.session_id, run.run_id,
                       item.original_text, run.updated_at
                FROM owned AS item JOIN tree ON tree.root = item.task_id
                JOIN run_heads AS run ON run.tenant_id = :tenant AND run.task_id = tree.task_id
                LEFT JOIN work_item_result_reviews AS seen
                  ON seen.tenant_id = :tenant AND seen.run_id = run.run_id
                WHERE {_FINISHED_ITEM_RUN} AND seen.run_id IS NULL
                  AND run.run_id IS NOT item.adopted_verification_run_id
                ORDER BY created_at DESC, task_id, run_id LIMIT :limit
                """, {"tenant": tenant_id, "user": user_id, "limit": limit})
            return [dict(row) for row in rows]

    def _read_work_item(
        self, connection: sqlite3.Connection, tenant_id: str, user_id: str, task_id: str
    ) -> WorkItemRecord:
        row = connection.execute(
            _WORK_ITEM_ROWS + " WHERE item.tenant_id = ? AND item.user_id = ? AND item.task_id = ?",
            (tenant_id, user_id, task_id),
        ).fetchone()
        if row is None:
            raise DurableStoreError(StoreErrorCode.WORK_ITEM_NOT_FOUND, "work item not found")
        return self._work_item_contract(row)

    @staticmethod
    def _work_item_contract(row: sqlite3.Row) -> WorkItemRecord:
        return WorkItemRecord(
            task_id=row["task_id"],
            session_id=row["session_id"],
            original_text=row["original_text"],
            goal=row["goal"],
            next_step=row["next_step"],
            adopted_verification_run_id=row["adopted_verification_run_id"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            baseline_commit=row["baseline_commit"],
            repository_root=row["repository_root"],
            workspace_id=row["workspace_id"],
            allowed_paths=tuple(json.loads(row["allowed_paths_json"])),
            scope_requested=bool(row["scope_requested"]),
            aelia_managed=bool(row["aelia_managed"]),
            working_commit=row["working_commit"],
            confirmed_plan_run_id=row["confirmed_plan_run_id"],
            verification_command=row["verification_command"],
        )

    def list_task_heads(
        self,
        tenant_id: str,
        session_id: str,
        *,
        limit: int = 500,
    ) -> "list[TaskHead]":
        tenant_id = _require_text(tenant_id, "tenant_id")
        session_id = _require_text(session_id, "session_id")
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                """
                SELECT tenant_id, session_id, task_id, parent_task_id,
                       origin_planet, owner_profile_id, store_generation, created_at
                FROM task_heads
                WHERE tenant_id = ? AND session_id = ?
                ORDER BY created_at ASC
                LIMIT ?
                """,
                (tenant_id, session_id, int(limit)),
            ).fetchall()
            return [
                self._task_contract(row)
                for row in rows
                if str(row["store_generation"]) == self.store_generation
            ]

    def child_ids_by_parent(
        self, tenant_id: str, session_id: str, parent_ids: list[str]
    ) -> dict[str, list[str]]:
        """Only parents are paginated. Include every direct child in this session."""
        children: dict[str, list[str]] = {task_id: [] for task_id in parent_ids}
        if not children:
            return children
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                """
                SELECT parent_task_id, task_id FROM task_heads
                WHERE tenant_id = ? AND session_id = ? AND store_generation = ?
                  AND parent_task_id IN (SELECT value FROM json_each(?))
                ORDER BY created_at ASC
                """,
                (tenant_id, session_id, self.store_generation, _canonical_json(parent_ids)),
            )
            for row in rows:
                children[row["parent_task_id"]].append(row["task_id"])
        return children

    def create_approval(
        self,
        tenant_id: str,
        session_id: str,
        run_id: str,
        approval_id: str,
        *,
        action: str,
        scope: str = "",
        params_json: str = "{}",
        risk_level: str = "R1",
    ) -> "ApprovalRecord":
        """Durable approval request; idempotent on (tenant, run, approval_id)."""
        tenant_id = _require_text(tenant_id, "tenant_id")
        session_id = _require_text(session_id, "session_id")
        run_id = _require_text(run_id, "run_id")
        approval_id = _require_text(approval_id, "approval_id")
        action = _require_text(action, "action")
        with self._write_transaction() as connection:
            existing = connection.execute(
                """
                SELECT tenant_id, session_id, run_id, approval_id, action, scope,
                       params_json, risk_level, status, decided_by, decided_at,
                       created_at, store_generation, response_json
                FROM run_approvals
                WHERE tenant_id = ? AND run_id = ? AND approval_id = ?
                """,
                (tenant_id, run_id, approval_id),
            ).fetchone()
            if existing is not None:
                record = self._approval_contract(existing)
                if record.action != action or not _json_text_equal(
                    record.params_json, str(params_json)
                ):
                    raise DurableStoreError(
                        StoreErrorCode.IDEMPOTENCY_CONFLICT,
                        "approval id is already bound to a different action",
                    )
                return record
            connection.execute(
                """
                INSERT INTO run_approvals
                    (tenant_id, session_id, run_id, approval_id, action, scope,
                     params_json, risk_level, status, decided_by, decided_at,
                     created_at, store_generation)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', '', '', ?, ?)
                """,
                (
                    tenant_id,
                    session_id,
                    run_id,
                    approval_id,
                    action,
                    str(scope),
                    str(params_json),
                    str(risk_level),
                    _now(),
                    self.store_generation,
                ),
            )
            return ApprovalRecord(
                tenant_id=tenant_id,
                session_id=session_id,
                run_id=run_id,
                approval_id=approval_id,
                action=action,
                scope=str(scope),
                params_json=str(params_json),
                risk_level=str(risk_level),
                status="PENDING",
                decided_by="",
                decided_at="",
                created_at=_now(),
                store_generation=self.store_generation,
            )

    def get_approval(
        self,
        tenant_id: str,
        run_id: str,
        approval_id: str,
    ) -> "ApprovalRecord | None":
        with self._lock:
            self._ensure_open()
            row = self._connection.execute(
                """
                SELECT tenant_id, session_id, run_id, approval_id, action, scope,
                       params_json, risk_level, status, decided_by, decided_at,
                       created_at, store_generation, response_json
                FROM run_approvals
                WHERE tenant_id = ? AND run_id = ? AND approval_id = ?
                """,
                (tenant_id, run_id, approval_id),
            ).fetchone()
            if row is None or str(row["store_generation"]) != self.store_generation:
                return None
            return self._approval_contract(row)

    def list_approvals(
        self,
        tenant_id: str,
        session_id: str,
        *,
        run_id: str | None = None,
        status: str | None = None,
        limit: int = 200,
    ) -> "list[ApprovalRecord]":
        tenant_id = _require_text(tenant_id, "tenant_id")
        session_id = _require_text(session_id, "session_id")
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                """
                SELECT tenant_id, session_id, run_id, approval_id, action, scope,
                       params_json, risk_level, status, decided_by, decided_at,
                       created_at, store_generation, response_json
                FROM run_approvals
                WHERE tenant_id = ? AND session_id = ?
                  AND (? = '' OR run_id = ?)
                  AND (? = '' OR status = ?)
                ORDER BY created_at ASC
                LIMIT ?
                """,
                (
                    tenant_id,
                    session_id,
                    str(run_id or ""),
                    str(run_id or ""),
                    str(status or ""),
                    str(status or ""),
                    int(limit),
                ),
            ).fetchall()
            return [
                self._approval_contract(row)
                for row in rows
                if str(row["store_generation"]) == self.store_generation
            ]

    def expire_approval(self, tenant_id: str, run_id: str, approval_id: str) -> None:
        with self._write_transaction() as connection:
            connection.execute(
                "UPDATE run_approvals SET status='EXPIRED', decided_at=? "
                "WHERE tenant_id=? AND run_id=? AND approval_id=? AND status='PENDING'",
                (_now(), tenant_id, run_id, approval_id),
            )

    def decide_approval(
        self,
        tenant_id: str,
        run_id: str,
        approval_id: str,
        *,
        decision: str,
        decided_by: str,
        response_json: str = "{}",
    ) -> "ApprovalRecord":
        """Atomically transition a PENDING approval to APPROVED/DENIED.

        Replaying the same decision returns the record unchanged; a
        conflicting second decision raises a store conflict.
        """
        tenant_id = _require_text(tenant_id, "tenant_id")
        run_id = _require_text(run_id, "run_id")
        approval_id = _require_text(approval_id, "approval_id")
        decision = _require_text(decision, "decision")
        decided_by = _require_text(decided_by, "decided_by")
        if decision not in ("APPROVED", "DENIED"):
            raise DurableStoreError(
                StoreErrorCode.SCHEMA_INCOMPATIBLE,
                "approval decision must be APPROVED or DENIED",
            )
        with self._write_transaction() as connection:
            row = connection.execute(
                """
                SELECT tenant_id, session_id, run_id, approval_id, action, scope,
                       params_json, risk_level, status, decided_by, decided_at,
                       created_at, store_generation, response_json
                FROM run_approvals
                WHERE tenant_id = ? AND run_id = ? AND approval_id = ?
                """,
                (tenant_id, run_id, approval_id),
            ).fetchone()
            if row is None or str(row["store_generation"]) != self.store_generation:
                raise DurableStoreError(
                    StoreErrorCode.IDENTITY_MISMATCH,
                    "approval not found in the requested scope",
                )
            current = str(row["status"])
            if current == "PENDING":
                decided_at = _now()
                connection.execute(
                    """
                    UPDATE run_approvals
                    SET status = ?, decided_by = ?, decided_at = ?, response_json = ?
                    WHERE tenant_id = ? AND run_id = ? AND approval_id = ?
                      AND status = 'PENDING'
                    """,
                    (decision, decided_by, decided_at, response_json, tenant_id, run_id, approval_id),
                )
                return ApprovalRecord(
                    **{**self._approval_contract(row).__dict__,
                       "status": decision, "decided_by": decided_by, "response_json": response_json,
                       "decided_at": decided_at}
                )
            if current != decision or not _json_text_equal(row["response_json"], response_json):
                raise DurableStoreError(
                    StoreErrorCode.IDEMPOTENCY_CONFLICT,
                    "approval already decided with a different outcome",
                )
            return self._approval_contract(row)

    def create_handoff(
        self,
        tenant_id: str,
        session_id: str,
        handoff_id: str,
        *,
        source_run_id: str,
        source_task_id: str = "",
        target_task_id: str = "",
        target_run_id: str = "",
        target_planet: str = "",
        context_refs_json: str = "[]",
        approval_state: str = "not_required",
    ) -> "HandoffRecord":
        """Durable delegation record; idempotent on handoff_id."""
        tenant_id = _require_text(tenant_id, "tenant_id")
        session_id = _require_text(session_id, "session_id")
        handoff_id = _require_text(handoff_id, "handoff_id")
        with self._write_transaction() as connection:
            row = connection.execute(
                """
                SELECT tenant_id, session_id, handoff_id, source_run_id,
                       source_task_id, target_task_id, target_run_id,
                       target_planet, context_refs_json, approval_state,
                       created_at, store_generation
                FROM run_handoffs
                WHERE tenant_id = ? AND handoff_id = ?
                """,
                (tenant_id, handoff_id),
            ).fetchone()
            if row is not None:
                return self._handoff_contract(row)
            connection.execute(
                """
                INSERT INTO run_handoffs
                    (tenant_id, session_id, handoff_id, source_run_id,
                     source_task_id, target_task_id, target_run_id,
                     target_planet, context_refs_json, approval_state,
                     created_at, store_generation)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tenant_id, session_id, handoff_id, source_run_id,
                    str(source_task_id), str(target_task_id), str(target_run_id),
                    str(target_planet), str(context_refs_json),
                    str(approval_state), _now(), self.store_generation,
                ),
            )
            return HandoffRecord(
                tenant_id=tenant_id, session_id=session_id,
                handoff_id=handoff_id, source_run_id=source_run_id,
                source_task_id=str(source_task_id),
                target_task_id=str(target_task_id),
                target_run_id=str(target_run_id),
                target_planet=str(target_planet),
                context_refs_json=str(context_refs_json),
                approval_state=str(approval_state),
                created_at=_now(), store_generation=self.store_generation,
            )

    def list_handoffs(
        self,
        tenant_id: str,
        session_id: str,
        *,
        limit: int = 500,
    ) -> "list[HandoffRecord]":
        tenant_id = _require_text(tenant_id, "tenant_id")
        session_id = _require_text(session_id, "session_id")
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                """
                SELECT tenant_id, session_id, handoff_id, source_run_id,
                       source_task_id, target_task_id, target_run_id,
                       target_planet, context_refs_json, approval_state,
                       created_at, store_generation
                FROM run_handoffs
                WHERE tenant_id = ? AND session_id = ?
                ORDER BY created_at ASC
                LIMIT ?
                """,
                (tenant_id, session_id, int(limit)),
            ).fetchall()
            return [
                self._handoff_contract(row)
                for row in rows
                if str(row["store_generation"]) == self.store_generation
            ]

    def update_handoff_target_run(
        self,
        tenant_id: str,
        handoff_id: str,
        target_run_id: str,
    ) -> None:
        with self._write_transaction() as connection:
            connection.execute(
                """
                UPDATE run_handoffs SET target_run_id = ?
                WHERE tenant_id = ? AND handoff_id = ?
                """,
                (str(target_run_id), tenant_id, handoff_id),
            )

    @staticmethod
    def _handoff_contract(row: sqlite3.Row) -> "HandoffRecord":
        return _row_to_record(HandoffRecord, row)

    def create_schedule(
        self,
        tenant_id: str,
        schedule_id: str,
        session_id: str,
        request_text: str,
        interval_seconds: int,
        *,
        user_id: str = "",
        auto_eval: bool = False,
        target_planet: str = "",
        next_fire_at: str = "",
        trigger_json: str = "",
        retry_max: int = 0,
        retry_interval_seconds: int = 60,
    ) -> "ScheduledTaskRecord":
        tenant_id = _require_text(tenant_id, "tenant_id")
        schedule_id = _require_text(schedule_id, "schedule_id")
        session_id = _require_text(session_id, "session_id")
        request_text = _require_text(request_text, "request_text")
        interval_seconds = int(interval_seconds)
        if interval_seconds < 1:
            raise DurableStoreError(
                StoreErrorCode.INVALID_ARGUMENT,
                "interval_seconds must be positive",
            )
        with self._write_transaction() as connection:
            row = connection.execute(
                """
                SELECT tenant_id, schedule_id, session_id, request_text,
                       user_id, auto_eval, target_planet, interval_seconds, status, next_fire_at,
                       last_fired_at, last_run_id, fire_count, created_at,
                       store_generation, trigger_json, retry_max,
                       retry_interval_seconds
                FROM scheduled_tasks
                WHERE tenant_id = ? AND schedule_id = ?
                """,
                (tenant_id, schedule_id),
            ).fetchone()
            if row is not None:
                return self._schedule_contract(row)
            connection.execute(
                """
                INSERT INTO scheduled_tasks
                    (tenant_id, schedule_id, session_id, request_text,
                     user_id, auto_eval, target_planet, interval_seconds, status, next_fire_at,
                     last_fired_at, last_run_id, fire_count, created_at,
                     store_generation, trigger_json, retry_max,
                     retry_interval_seconds)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?, '', '', 0, ?, ?, ?, ?, ?)
                """,
                (
                    tenant_id, schedule_id, session_id, request_text,
                    str(user_id), int(auto_eval), str(target_planet), interval_seconds,
                    str(next_fire_at or _now()), _now(), self.store_generation,
                    str(trigger_json), int(retry_max), int(retry_interval_seconds),
                ),
            )
            return ScheduledTaskRecord(
                tenant_id=tenant_id, schedule_id=schedule_id,
                session_id=session_id, request_text=request_text,
                user_id=str(user_id),
                auto_eval=bool(auto_eval),
                target_planet=str(target_planet),
                interval_seconds=interval_seconds, status="ACTIVE",
                next_fire_at=str(next_fire_at or _now()),
                last_fired_at="", last_run_id="", fire_count=0,
                created_at=_now(), store_generation=self.store_generation,
                trigger_json=str(trigger_json), retry_max=int(retry_max),
                retry_interval_seconds=int(retry_interval_seconds),
            )

    def list_schedules(
        self,
        tenant_id: str,
        *,
        session_id: str | None = None,
        status: str | None = None,
        limit: int = 200,
    ) -> "list[ScheduledTaskRecord]":
        tenant_id = _require_text(tenant_id, "tenant_id")
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                """
                SELECT tenant_id, schedule_id, session_id, request_text,
                       user_id, auto_eval, target_planet, interval_seconds, status, next_fire_at,
                       last_fired_at, last_run_id, fire_count, created_at,
                       store_generation, trigger_json, retry_max,
                       retry_interval_seconds
                FROM scheduled_tasks
                WHERE tenant_id = ?
                  AND (? = '' OR session_id = ?)
                  AND (? = '' OR status = ?)
                ORDER BY created_at ASC
                LIMIT ?
                """,
                (
                    tenant_id,
                    str(session_id or ""),
                    str(session_id or ""),
                    str(status or ""),
                    str(status or ""),
                    int(limit),
                ),
            ).fetchall()
            return [
                self._schedule_contract(row)
                for row in rows
                if str(row["store_generation"]) == self.store_generation
            ]

    def update_schedule_status(
        self,
        tenant_id: str,
        schedule_id: str,
        status: str,
    ) -> "ScheduledTaskRecord":
        """ACTIVE/PAUSED lifecycle for one schedule."""
        if status not in ("ACTIVE", "PAUSED", "DELETED"):
            raise DurableStoreError(
                StoreErrorCode.INVALID_ARGUMENT,
                "schedule status must be ACTIVE, PAUSED or DELETED",
            )
        with self._write_transaction() as connection:
            connection.execute(
                """
                UPDATE scheduled_tasks SET status = ?
                WHERE tenant_id = ? AND schedule_id = ?
                """,
                (status, tenant_id, schedule_id),
            )
            if status == "DELETED":
                connection.execute(
                    """
                    UPDATE scheduled_fires
                    SET status = 'CANCELLED', finished_at = ?, retry_due_at = ''
                    WHERE tenant_id = ? AND schedule_id = ?
                      AND (status = 'RETRYING' OR (status = 'RUNNING' AND run_id = ''))
                    """,
                    (_now(), tenant_id, schedule_id),
                )
            row = connection.execute(
                """
                SELECT tenant_id, schedule_id, session_id, request_text,
                       user_id, auto_eval, target_planet, interval_seconds, status, next_fire_at,
                       last_fired_at, last_run_id, fire_count, created_at,
                       store_generation, trigger_json, retry_max,
                       retry_interval_seconds
                FROM scheduled_tasks
                WHERE tenant_id = ? AND schedule_id = ?
                """,
                (tenant_id, schedule_id),
            ).fetchone()
            if row is None:
                raise DurableStoreError(
                    StoreErrorCode.IDENTITY_MISMATCH,
                    "schedule not found in the requested scope",
                )
            return self._schedule_contract(row)

    def claim_due_schedules(
        self,
        tenant_id: str,
        now_iso: str,
        *,
        limit: int = 10,
    ) -> "list[tuple[ScheduledTaskRecord, ScheduledFireRecord]]":
        """Atomically claim ACTIVE schedules whose fire time has passed —
        advances next_fire_at/fire_count AND records the fire row in the
        same transaction, so a crash can neither double-fire nor lose
        the history entry."""
        tenant_id = _require_text(tenant_id, "tenant_id")
        with self._write_transaction() as connection:
            rows = connection.execute(
                """
                SELECT tenant_id, schedule_id, session_id, request_text,
                       user_id, auto_eval, target_planet, interval_seconds, status, next_fire_at,
                       last_fired_at, last_run_id, fire_count, created_at,
                       store_generation, trigger_json, retry_max,
                       retry_interval_seconds
                FROM scheduled_tasks
                WHERE tenant_id = ? AND status = 'ACTIVE' AND next_fire_at <= ?
                ORDER BY next_fire_at ASC
                LIMIT ?
                """,
                (tenant_id, now_iso, int(limit)),
            ).fetchall()
            claimed = []
            for row in rows:
                if str(row["store_generation"]) != self.store_generation:
                    continue
                interval = int(row["interval_seconds"])
                next_fire = _next_fire_for_row(row, now_iso)
                connection.execute(
                    """
                    UPDATE scheduled_tasks
                    SET last_fired_at = ?, next_fire_at = ?,
                        fire_count = fire_count + 1
                    WHERE tenant_id = ? AND schedule_id = ?
                    """,
                    (now_iso, next_fire, tenant_id, row["schedule_id"]),
                )
                fire_id = f"fire-{uuid.uuid4().hex[:12]}"
                fire_session = f"{row['session_id']}:sched:{row['schedule_id']}"
                connection.execute(
                    """
                    INSERT INTO scheduled_fires
                        (tenant_id, fire_id, schedule_id, kind, run_id, session_id,
                         status, attempt, error, fired_at, finished_at,
                         retry_due_at, notified, acknowledged, runs_json,
                         store_generation)
                    VALUES (?, ?, ?, 'scheduled', '', ?, 'RUNNING', 1, '', ?, '', '',
                            0, 0, '[]', ?)
                    """,
                    (tenant_id, fire_id, row["schedule_id"], fire_session,
                     now_iso, self.store_generation),
                )
                claimed.append(
                    (
                    ScheduledTaskRecord(
                        tenant_id=str(row["tenant_id"]),
                        schedule_id=str(row["schedule_id"]),
                        session_id=str(row["session_id"]),
                        request_text=str(row["request_text"]),
                        user_id=str(row["user_id"]),
                        auto_eval=bool(row["auto_eval"]),
                        target_planet=str(row["target_planet"]),
                        interval_seconds=interval,
                        status=str(row["status"]),
                        next_fire_at=next_fire,
                        last_fired_at=now_iso,
                        last_run_id=str(row["last_run_id"]),
                        fire_count=int(row["fire_count"]) + 1,
                        created_at=str(row["created_at"]),
                        store_generation=str(row["store_generation"]),
                        trigger_json=str(row["trigger_json"]),
                        retry_max=int(row["retry_max"]),
                        retry_interval_seconds=int(row["retry_interval_seconds"]),
                    ),
                    ScheduledFireRecord(
                        tenant_id=tenant_id,
                        fire_id=fire_id,
                        schedule_id=str(row["schedule_id"]),
                        kind="scheduled",
                        run_id="",
                        session_id=fire_session,
                        status="RUNNING",
                        attempt=1,
                        error="",
                        fired_at=now_iso,
                        finished_at="",
                        retry_due_at="",
                        notified=False,
                        acknowledged=False,
                        runs_json="[]",
                        store_generation=self.store_generation,
                    ),
                    )
                )
            return claimed

    def claim_due_schedules_all(
        self,
        now_iso: str,
        *,
        limit: int = 10,
    ) -> "list[tuple[ScheduledTaskRecord, ScheduledFireRecord]]":
        """Service-level due-claim across tenants (scheduler loop)."""
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                """
                SELECT DISTINCT tenant_id FROM scheduled_tasks
                WHERE status = 'ACTIVE' AND next_fire_at <= ?
                LIMIT ?
                """,
                (now_iso, int(limit)),
            ).fetchall()
        claimed: list[tuple[ScheduledTaskRecord, ScheduledFireRecord]] = []
        for row in rows:
            claimed.extend(
                self.claim_due_schedules(str(row["tenant_id"]), now_iso, limit=limit)
            )
        return claimed

    @staticmethod
    def _link_schedule_fire_tx(
        connection: sqlite3.Connection,
        fire: ScheduledFireRecord,
        run_id: str,
        *,
        required: bool,
    ) -> None:
        linked = connection.execute(
            """
            UPDATE scheduled_fires
            SET run_id = ?, runs_json = json_insert(runs_json, '$[#]', ?)
            WHERE tenant_id = ? AND fire_id = ? AND attempt = ?
              AND status = 'RUNNING' AND run_id = ''
              AND EXISTS (
                  SELECT 1 FROM scheduled_tasks AS st
                  WHERE st.tenant_id = scheduled_fires.tenant_id
                    AND st.schedule_id = scheduled_fires.schedule_id AND st.status <> 'DELETED'
              )
            """,
            (run_id, run_id, fire.tenant_id, fire.fire_id, fire.attempt),
        )
        if linked.rowcount == 0:
            if required:
                raise DurableStoreError(
                    StoreErrorCode.INVALID_ARGUMENT, "schedule fire is no longer queued"
                )
            return
        connection.execute(
            """
            UPDATE scheduled_tasks SET last_run_id = ?
            WHERE tenant_id = ? AND schedule_id = ?
            """,
            (run_id, fire.tenant_id, fire.schedule_id),
        )

    def update_schedule_fields(
        self,
        tenant_id: str,
        schedule_id: str,
        *,
        request_text: str | None = None,
        target_planet: str | None = None,
        trigger_json: str | None = None,
        interval_seconds: int | None = None,
        retry_max: int | None = None,
        retry_interval_seconds: int | None = None,
        next_fire_at: str | None = None,
    ) -> "ScheduledTaskRecord":
        """Edit one schedule — only the passed fields change."""
        tenant_id = _require_text(tenant_id, "tenant_id")
        schedule_id = _require_text(schedule_id, "schedule_id")
        sets: list[str] = []
        args: list[object] = []
        for column, value in (
            ("request_text", request_text),
            ("target_planet", target_planet),
            ("trigger_json", trigger_json),
            ("interval_seconds", interval_seconds),
            ("retry_max", retry_max),
            ("retry_interval_seconds", retry_interval_seconds),
            ("next_fire_at", next_fire_at),
        ):
            if value is not None:
                sets.append(f"{column} = ?")
                args.append(value)
        if not sets:
            raise DurableStoreError(
                StoreErrorCode.INVALID_ARGUMENT,
                "update_schedule_fields requires at least one field",
            )
        with self._write_transaction() as connection:
            connection.execute(
                f"UPDATE scheduled_tasks SET {', '.join(sets)} "
                "WHERE tenant_id = ? AND schedule_id = ?",
                (*args, tenant_id, schedule_id),
            )
            return self._get_schedule(connection, tenant_id, schedule_id)

    def get_schedule(
        self, tenant_id: str, schedule_id: str
    ) -> "ScheduledTaskRecord":
        tenant_id = _require_text(tenant_id, "tenant_id")
        schedule_id = _require_text(schedule_id, "schedule_id")
        with self._lock:
            self._ensure_open()
            return self._get_schedule(self._connection, tenant_id, schedule_id)

    def _get_schedule(
        self, connection: sqlite3.Connection, tenant_id: str, schedule_id: str
    ) -> "ScheduledTaskRecord":
        row = connection.execute(
            """
            SELECT tenant_id, schedule_id, session_id, request_text,
                   user_id, auto_eval, target_planet, interval_seconds, status, next_fire_at,
                   last_fired_at, last_run_id, fire_count, created_at,
                   store_generation, trigger_json, retry_max,
                   retry_interval_seconds
            FROM scheduled_tasks
            WHERE tenant_id = ? AND schedule_id = ?
            """,
            (tenant_id, schedule_id),
        ).fetchone()
        if row is None:
            raise DurableStoreError(
                StoreErrorCode.IDENTITY_MISMATCH,
                "schedule not found in the requested scope",
            )
        return self._schedule_contract(row)

    def record_schedule_fire(
        self,
        tenant_id: str,
        fire_id: str,
        schedule_id: str,
        *,
        kind: str,
        session_id: str = "",
    ) -> "ScheduledFireRecord":
        tenant_id = _require_text(tenant_id, "tenant_id")
        fire_id = _require_text(fire_id, "fire_id")
        with self._write_transaction() as connection:
            connection.execute(
                """
                INSERT INTO scheduled_fires
                    (tenant_id, fire_id, schedule_id, kind, run_id, session_id,
                     status, attempt, error, fired_at, finished_at,
                     retry_due_at, notified, acknowledged, runs_json,
                     store_generation)
                VALUES (?, ?, ?, ?, '', ?, 'RUNNING', 1, '', ?, '', '', 0, 0, '[]', ?)
                """,
                (tenant_id, fire_id, schedule_id, kind, session_id,
                 _now(), self.store_generation),
            )
            return self.get_schedule_fire(tenant_id, fire_id)

    def get_schedule_fire(
        self, tenant_id: str, fire_id: str
    ) -> "ScheduledFireRecord":
        with self._lock:
            self._ensure_open()
            row = self._connection.execute(
                """
                SELECT tenant_id, fire_id, schedule_id, kind, run_id, session_id,
                       status, attempt, error, fired_at, finished_at,
                       retry_due_at, notified, acknowledged, runs_json,
                       store_generation
                FROM scheduled_fires
                WHERE tenant_id = ? AND fire_id = ?
                """,
                (tenant_id, fire_id),
            ).fetchone()
            if row is None or str(row["store_generation"]) != self.store_generation:
                raise DurableStoreError(
                    StoreErrorCode.IDENTITY_MISMATCH,
                    "schedule fire not found in the requested scope",
                )
            return self._fire_contract(row)

    def update_schedule_fire(
        self,
        tenant_id: str,
        fire_id: str,
        *,
        expected: ScheduledFireRecord | None = None,
        **fields: object,
    ) -> "ScheduledFireRecord":
        allowed = {
            "run_id", "status", "attempt", "error", "finished_at",
            "retry_due_at", "notified", "acknowledged", "session_id",
            "runs_json",
        }
        sets = []
        args: list[object] = []
        for column, value in fields.items():
            if column not in allowed:
                raise DurableStoreError(
                    StoreErrorCode.INVALID_ARGUMENT,
                    f"unknown fire field: {column}",
                )
            sets.append(f"{column} = ?")
            args.append(int(value) if isinstance(value, bool) else value)
        if not sets:
            return self.get_schedule_fire(tenant_id, fire_id)
        args.extend((tenant_id, fire_id))
        predicate = "tenant_id = ? AND fire_id = ?"
        if expected is not None:
            predicate += " AND status = ? AND attempt = ? AND run_id = ?"
            args.extend((expected.status, expected.attempt, expected.run_id))
        with self._write_transaction() as connection:
            connection.execute(
                f"UPDATE scheduled_fires SET {', '.join(sets)} WHERE {predicate}",
                args,
            )
            return self.get_schedule_fire(tenant_id, fire_id)

    def acknowledge_schedule_fire(
        self, tenant_id: str, user_id: str, fire_id: str
    ) -> ScheduledFireRecord:
        """Acknowledge the same final failures this user can see in Omni."""
        with self._write_transaction() as connection:
            result = connection.execute(
                """
                UPDATE scheduled_fires AS f SET acknowledged = 1
                WHERE f.tenant_id = ? AND f.fire_id = ?
                  AND f.status = 'FAILED' AND f.notified = 1
                  AND EXISTS (
                      SELECT 1 FROM scheduled_tasks AS st
                      WHERE st.tenant_id = f.tenant_id AND st.schedule_id = f.schedule_id
                        AND st.user_id IN (?, '')
                  )
                """,
                (tenant_id, fire_id, user_id),
            )
            if result.rowcount != 1:
                raise DurableStoreError(
                    StoreErrorCode.IDENTITY_MISMATCH,
                    "schedule failure not found in the requested scope",
                )
            return self.get_schedule_fire(tenant_id, fire_id)

    def list_schedule_fires(
        self,
        tenant_id: str,
        schedule_id: str | None = None,
        *,
        limit: int = 200,
    ) -> "list[ScheduledFireRecord]":
        tenant_id = _require_text(tenant_id, "tenant_id")
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                """
                SELECT tenant_id, fire_id, schedule_id, kind, run_id, session_id,
                       status, attempt, error, fired_at, finished_at,
                       retry_due_at, notified, acknowledged, runs_json,
                       store_generation
                FROM scheduled_fires
                WHERE tenant_id = ? AND (? = '' OR schedule_id = ?)
                ORDER BY fired_at DESC
                LIMIT ?
                """,
                (tenant_id, str(schedule_id or ""), str(schedule_id or ""), int(limit)),
            ).fetchall()
            return [
                self._fire_contract(row)
                for row in rows
                if str(row["store_generation"]) == self.store_generation
            ]

    def list_dispatchable_schedule_fires(
        self, now_iso: str, *, limit: int = 10
    ) -> "list[ScheduledFireRecord]":
        """Unadmitted triggers and retries whose delay has elapsed."""
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                """
                SELECT tenant_id, fire_id, schedule_id, kind, run_id, session_id,
                       status, attempt, error, fired_at, finished_at,
                       retry_due_at, notified, acknowledged, runs_json,
                       store_generation
                FROM scheduled_fires
                WHERE (status = 'RUNNING' AND run_id = '')
                   OR (status = 'RETRYING' AND retry_due_at <= ?)
                ORDER BY CASE WHEN status = 'RETRYING' THEN retry_due_at ELSE fired_at END
                LIMIT ?
                """,
                (now_iso, int(limit)),
            ).fetchall()
            return [
                self._fire_contract(row)
                for row in rows
                if str(row["store_generation"]) == self.store_generation
            ]

    def list_changed_schedule_runs(self) -> list[tuple[ScheduledFireRecord, str]]:
        """Match admitted attempts to statuses that change their execution record."""
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                """
                SELECT f.*, r.run_status
                FROM scheduled_fires AS f
                JOIN run_heads AS r
                  ON r.tenant_id = f.tenant_id AND r.run_id = f.run_id
                WHERE f.store_generation = ? AND f.status IN ('RUNNING', 'WAITING')
                  AND (
                      r.run_status IN ('COMPLETED', 'CANCELLED', 'FAILED_TERMINAL',
                                       'FAILED_RECOVERABLE', 'TIMED_OUT', 'BLOCKED')
                      OR (f.status = 'RUNNING' AND r.run_status = 'WAITING_USER')
                      OR (f.status = 'WAITING' AND r.run_status = 'RUNNING')
                  )
                """,
                (self.store_generation,),
            ).fetchall()
            return [(self._fire_contract(row), str(row["run_status"])) for row in rows]

    def list_unacked_fire_failures(
        self, tenant_id: str, user_id: str = "", *, limit: int = 100
    ) -> "list[ScheduledFireRecord]":
        """Final failures not yet acknowledged — Omni's pending list.
        Scoped to the schedule owner; ownerless legacy rows stay visible."""
        tenant_id = _require_text(tenant_id, "tenant_id")
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                """
                SELECT f.tenant_id, f.fire_id, f.schedule_id, f.kind, f.run_id,
                       f.session_id, f.status, f.attempt, f.error, f.fired_at,
                       f.finished_at, f.retry_due_at, f.notified, f.acknowledged,
                       f.runs_json, f.store_generation
                FROM scheduled_fires f
                JOIN scheduled_tasks st
                  ON st.tenant_id = f.tenant_id AND st.schedule_id = f.schedule_id
                WHERE f.tenant_id = ? AND f.status = 'FAILED' AND f.notified = 1
                  AND f.acknowledged = 0
                  AND (? = '' OR st.user_id = ? OR st.user_id = '')
                ORDER BY f.fired_at DESC
                LIMIT ?
                """,
                (tenant_id, str(user_id), str(user_id), int(limit)),
            ).fetchall()
            return [
                self._fire_contract(row)
                for row in rows
                if str(row["store_generation"]) == self.store_generation
            ]

    @staticmethod
    def _fire_contract(row: sqlite3.Row) -> "ScheduledFireRecord":
        return ScheduledFireRecord(
            tenant_id=str(row["tenant_id"]),
            fire_id=str(row["fire_id"]),
            schedule_id=str(row["schedule_id"]),
            kind=str(row["kind"]),
            run_id=str(row["run_id"]),
            session_id=str(row["session_id"]),
            status=str(row["status"]),
            attempt=int(row["attempt"]),
            error=str(row["error"]),
            fired_at=str(row["fired_at"]),
            finished_at=str(row["finished_at"]),
            retry_due_at=str(row["retry_due_at"]),
            notified=bool(row["notified"]),
            acknowledged=bool(row["acknowledged"]),
            runs_json=str(row["runs_json"]),
            store_generation=str(row["store_generation"]),
        )

    # ---------- persona (Earth workbench) ----------

    def get_current_persona(
        self, tenant_id: str, user_id: str
    ) -> tuple[dict, dict] | None:
        """(core, expression) of the latest published persona, else None."""
        with self._lock:
            self._ensure_open()
            row = self._connection.execute(
                """
                SELECT core_json, expression_json FROM persona_versions
                WHERE tenant_id = ? AND user_id = ?
                ORDER BY published_at DESC, created_at DESC LIMIT 1
                """,
                (_require_text(tenant_id, "tenant_id"), str(user_id or "")),
            ).fetchone()
            if row is None:
                return None
            return json.loads(row["core_json"]), json.loads(row["expression_json"])

    def get_persona_draft(
        self, tenant_id: str, user_id: str
    ) -> "PersonaDraftRecord | None":
        with self._lock:
            self._ensure_open()
            row = self._connection.execute(
                "SELECT * FROM persona_drafts WHERE tenant_id = ? AND user_id = ?",
                (_require_text(tenant_id, "tenant_id"), str(user_id or "")),
            ).fetchone()
            return self._persona_draft_contract(row) if row is not None else None

    def upsert_persona_draft(
        self,
        tenant_id: str,
        user_id: str,
        core_json: str,
        expression_json: str,
        base_version_id: str = "",
    ) -> "PersonaDraftRecord":
        with self._write_transaction() as connection:
            row = connection.execute(
                """
                INSERT INTO persona_drafts
                    (tenant_id, user_id, core_json, expression_json,
                     base_version_id, updated_at, store_generation)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (tenant_id, user_id) DO UPDATE SET
                    core_json = excluded.core_json,
                    expression_json = excluded.expression_json,
                    base_version_id = excluded.base_version_id,
                    updated_at = excluded.updated_at,
                    store_generation = excluded.store_generation
                RETURNING *
                """,
                (
                    _require_text(tenant_id, "tenant_id"),
                    str(user_id or ""),
                    core_json,
                    expression_json,
                    str(base_version_id or ""),
                    _now(),
                    self.store_generation,
                ),
            ).fetchone()
            return self._persona_draft_contract(row)

    def publish_persona_version(
        self,
        tenant_id: str,
        user_id: str,
        core_json: str,
        expression_json: str,
        *,
        source: str = "manual",
        suggestion_id: str = "",
        note: str = "",
    ) -> "PersonaVersionRecord":
        """Publish one immutable persona version; latest published wins."""
        version_id = f"persona-{uuid.uuid4().hex}"
        now = _now()
        # Version insert and draft sync are one transaction — a publish
        # must never take effect while the workbench draft stays stale.
        with self._write_transaction() as connection:
            connection.execute(
                """
                INSERT INTO persona_versions
                    (tenant_id, user_id, version_id, core_json, expression_json,
                     source, suggestion_id, note, published_at, created_at,
                     store_generation)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    _require_text(tenant_id, "tenant_id"),
                    str(user_id or ""),
                    version_id,
                    core_json,
                    expression_json,
                    source,
                    str(suggestion_id or ""),
                    str(note or "")[:400],
                    now,
                    now,
                    self.store_generation,
                ),
            )
            connection.execute(
                """
                INSERT INTO persona_drafts
                    (tenant_id, user_id, core_json, expression_json,
                     base_version_id, updated_at, store_generation)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (tenant_id, user_id) DO UPDATE SET
                    core_json = excluded.core_json,
                    expression_json = excluded.expression_json,
                    base_version_id = excluded.base_version_id,
                    updated_at = excluded.updated_at,
                    store_generation = excluded.store_generation
                """,
                (
                    _require_text(tenant_id, "tenant_id"),
                    str(user_id or ""),
                    core_json,
                    expression_json,
                    version_id,
                    now,
                    self.store_generation,
                ),
            )
        return self.get_persona_version(tenant_id, user_id, version_id)

    def get_persona_version(
        self, tenant_id: str, user_id: str, version_id: str
    ) -> "PersonaVersionRecord":
        """Scoped to the owning user — another user's version_id must
        not be usable to publish their persona into someone else's."""
        with self._lock:
            self._ensure_open()
            row = self._connection.execute(
                """
                SELECT * FROM persona_versions
                WHERE tenant_id = ? AND user_id = ? AND version_id = ?
                """,
                (
                    _require_text(tenant_id, "tenant_id"),
                    str(user_id or ""),
                    str(version_id or ""),
                ),
            ).fetchone()
            if row is None:
                raise DurableStoreError(
                    StoreErrorCode.IDENTITY_MISMATCH, "persona version not found"
                )
            return self._persona_version_contract(row)

    def list_persona_versions(
        self, tenant_id: str, user_id: str, *, limit: int = 50
    ) -> "list[PersonaVersionRecord]":
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                """
                SELECT * FROM persona_versions
                WHERE tenant_id = ? AND user_id = ?
                ORDER BY published_at DESC, created_at DESC LIMIT ?
                """,
                (_require_text(tenant_id, "tenant_id"), str(user_id or ""), int(limit)),
            ).fetchall()
            return [self._persona_version_contract(row) for row in rows]

    def create_persona_suggestion(
        self,
        tenant_id: str,
        user_id: str,
        expression_json: str,
        changed_fields_json: str,
        *,
        quote: str = "",
        session_id: str = "",
        run_id: str = "",
        fact_id: str = "",
    ) -> "PersonaSuggestionRecord":
        """Record a proposed expression change.

        The same expression field is never proposed twice while a
        suggestion covering it is still PENDING — the existing record is
        returned instead of piling up cards for one field.
        """
        tenant_id = _require_text(tenant_id, "tenant_id")
        fields = set(json.loads(changed_fields_json))
        with self._lock:
            self._ensure_open()
            for row in self._connection.execute(
                """
                SELECT changed_fields_json, suggestion_id FROM persona_suggestions
                WHERE tenant_id = ? AND user_id = ? AND status = 'PENDING'
                """,
                (tenant_id, str(user_id or "")),
            ).fetchall():
                if fields & set(json.loads(row["changed_fields_json"])):
                    return self.get_persona_suggestion(tenant_id, str(user_id or ""), row["suggestion_id"])
        suggestion_id = f"psg-{uuid.uuid4().hex}"
        with self._write_transaction() as connection:
            connection.execute(
                """
                INSERT INTO persona_suggestions
                    (tenant_id, user_id, suggestion_id, expression_json,
                     changed_fields_json, quote, session_id, run_id, fact_id,
                     status, created_at, resolved_at, store_generation)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?, '', ?)
                """,
                (
                    tenant_id,
                    str(user_id or ""),
                    suggestion_id,
                    expression_json,
                    changed_fields_json,
                    str(quote or "")[:400],
                    str(session_id or ""),
                    str(run_id or ""),
                    str(fact_id or ""),
                    _now(),
                    self.store_generation,
                ),
            )
        return self.get_persona_suggestion(tenant_id, str(user_id or ""), suggestion_id)

    def get_persona_suggestion(
        self, tenant_id: str, user_id: str, suggestion_id: str
    ) -> "PersonaSuggestionRecord":
        with self._lock:
            self._ensure_open()
            row = self._connection.execute(
                """
                SELECT * FROM persona_suggestions
                WHERE tenant_id = ? AND user_id = ? AND suggestion_id = ?
                """,
                (
                    _require_text(tenant_id, "tenant_id"),
                    str(user_id or ""),
                    str(suggestion_id or ""),
                ),
            ).fetchone()
            if row is None:
                raise DurableStoreError(
                    StoreErrorCode.IDENTITY_MISMATCH, "persona suggestion not found"
                )
            return self._persona_suggestion_contract(row)

    def list_persona_suggestions(
        self, tenant_id: str, user_id: str, *, status: str = ""
    ) -> "list[PersonaSuggestionRecord]":
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                """
                SELECT * FROM persona_suggestions
                WHERE tenant_id = ? AND user_id = ? AND (? = '' OR status = ?)
                ORDER BY created_at DESC
                """,
                (
                    _require_text(tenant_id, "tenant_id"),
                    str(user_id or ""),
                    str(status or ""),
                    str(status or ""),
                ),
            ).fetchall()
            return [self._persona_suggestion_contract(row) for row in rows]

    def accept_persona_suggestion(
        self,
        tenant_id: str,
        user_id: str,
        suggestion_id: str,
        *,
        fallback_core_json: str,
        fallback_expression_json: str,
        note: str = "",
    ) -> "PersonaVersionRecord":
        """Read the current published version, merge the suggestion's
        expression patch over it, mark ACCEPTED, publish the result and
        sync the draft — all inside one transaction.  A publish landing
        between read and write can no longer be silently overwritten."""
        tenant_id = _require_text(tenant_id, "tenant_id")
        version_id = f"persona-{uuid.uuid4().hex}"
        now = _now()
        with self._write_transaction() as connection:
            result = connection.execute(
                """
                UPDATE persona_suggestions SET status = 'ACCEPTED', resolved_at = ?
                WHERE tenant_id = ? AND user_id = ? AND suggestion_id = ?
                  AND status = 'PENDING'
                """,
                (now, tenant_id, str(user_id or ""), str(suggestion_id or "")),
            )
            if result.rowcount != 1:
                raise DurableStoreError(
                    StoreErrorCode.IDENTITY_MISMATCH,
                    "persona suggestion not pending in the requested scope",
                )
            suggestion = connection.execute(
                """
                SELECT expression_json FROM persona_suggestions
                WHERE tenant_id = ? AND suggestion_id = ?
                """,
                (tenant_id, str(suggestion_id or "")),
            ).fetchone()
            published = connection.execute(
                """
                SELECT core_json, expression_json FROM persona_versions
                WHERE tenant_id = ? AND user_id = ?
                ORDER BY published_at DESC, created_at DESC LIMIT 1
                """,
                (tenant_id, str(user_id or "")),
            ).fetchone()
            if published is not None:
                base_core = str(published["core_json"])
                base_expression = json.loads(published["expression_json"])
            else:
                base_core = fallback_core_json
                base_expression = json.loads(fallback_expression_json)
            base_expression.update(json.loads(suggestion["expression_json"]))
            merged_expression_json = json.dumps(
                base_expression, ensure_ascii=False
            )
            connection.execute(
                """
                INSERT INTO persona_versions
                    (tenant_id, user_id, version_id, core_json, expression_json,
                     source, suggestion_id, note, published_at, created_at,
                     store_generation)
                VALUES (?, ?, ?, ?, ?, 'suggestion', ?, ?, ?, ?, ?)
                """,
                (
                    tenant_id,
                    str(user_id or ""),
                    version_id,
                    base_core,
                    merged_expression_json,
                    str(suggestion_id or ""),
                    str(note or "")[:400],
                    now,
                    now,
                    self.store_generation,
                ),
            )
            connection.execute(
                """
                INSERT INTO persona_drafts
                    (tenant_id, user_id, core_json, expression_json,
                     base_version_id, updated_at, store_generation)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (tenant_id, user_id) DO UPDATE SET
                    core_json = excluded.core_json,
                    expression_json = excluded.expression_json,
                    base_version_id = excluded.base_version_id,
                    updated_at = excluded.updated_at,
                    store_generation = excluded.store_generation
                """,
                (
                    tenant_id,
                    str(user_id or ""),
                    base_core,
                    merged_expression_json,
                    version_id,
                    now,
                    self.store_generation,
                ),
            )
        return self.get_persona_version(tenant_id, user_id, version_id)

    def resolve_persona_suggestion(
        self,
        tenant_id: str,
        user_id: str,
        suggestion_id: str,
        status: str,
    ) -> "PersonaSuggestionRecord":
        if status not in ("ACCEPTED", "REJECTED"):
            raise ValueError("invalid suggestion resolution")
        with self._write_transaction() as connection:
            result = connection.execute(
                """
                UPDATE persona_suggestions SET status = ?, resolved_at = ?
                WHERE tenant_id = ? AND user_id = ? AND suggestion_id = ?
                  AND status = 'PENDING'
                """,
                (
                    status,
                    _now(),
                    _require_text(tenant_id, "tenant_id"),
                    str(user_id or ""),
                    str(suggestion_id or ""),
                ),
            )
            if result.rowcount != 1:
                raise DurableStoreError(
                    StoreErrorCode.IDENTITY_MISMATCH,
                    "persona suggestion not pending in the requested scope",
                )
        return self.get_persona_suggestion(tenant_id, str(user_id or ""), suggestion_id)

    @staticmethod
    def _persona_version_contract(row: sqlite3.Row) -> "PersonaVersionRecord":
        return _row_to_record(PersonaVersionRecord, row)

    @staticmethod
    def _persona_draft_contract(row: sqlite3.Row) -> "PersonaDraftRecord":
        return _row_to_record(PersonaDraftRecord, row)

    @staticmethod
    def _persona_suggestion_contract(row: sqlite3.Row) -> "PersonaSuggestionRecord":
        return _row_to_record(PersonaSuggestionRecord, row)

    # ---------- model registry (Settings → chat models) ----------

    def list_model_entries(
        self, tenant_id: str, user_id: str
    ) -> "list[ModelEntryRecord]":
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                """
                SELECT * FROM model_entries
                WHERE tenant_id = ? AND user_id = ? ORDER BY created_at, entry_id
                """,
                (_require_text(tenant_id, "tenant_id"), _require_text(user_id, "user_id")),
            ).fetchall()
            return [self._model_entry_contract(r) for r in rows]

    def upsert_model_entry(
        self,
        tenant_id: str,
        user_id: str,
        entry_id: str,
        display_name: str,
        provider: str,
        model_id: str,
    ) -> "ModelEntryRecord":
        """Register or rename a chat model.  The first entry becomes the
        default; later inserts never move an existing default."""
        if provider not in ("deepseek", "ollama"):
            raise ValueError(f"unknown provider: {provider}")
        tenant_id = _require_text(tenant_id, "tenant_id")
        user_id = _require_text(user_id, "user_id")
        entry_id = _require_text(entry_id, "entry_id")
        with self._write_transaction() as connection:
            existing = connection.execute(
                "SELECT user_id, is_default FROM model_entries WHERE tenant_id = ? AND entry_id = ?",
                (tenant_id, entry_id),
            ).fetchone()
            if existing is not None and existing["user_id"] != user_id:
                raise DurableStoreError(
                    StoreErrorCode.IDENTITY_MISMATCH, "model entry not found in the requested scope"
                )
            has_entries = connection.execute(
                "SELECT 1 FROM model_entries WHERE tenant_id = ? AND user_id = ? LIMIT 1",
                (tenant_id, user_id),
            ).fetchone()
            is_default = bool(existing["is_default"]) if existing is not None else has_entries is None
            connection.execute(
                """
                INSERT INTO model_entries
                    (tenant_id, user_id, entry_id, display_name, provider, model_id,
                     is_default, created_at, store_generation)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (tenant_id, entry_id) DO UPDATE SET
                    display_name = excluded.display_name,
                    provider = excluded.provider,
                    model_id = excluded.model_id,
                    store_generation = excluded.store_generation
                """,
                (
                    tenant_id,
                    user_id,
                    entry_id,
                    _require_text(display_name, "display_name")[:200],
                    provider,
                    _require_text(model_id, "model_id")[:200],
                    is_default,
                    _now(),
                    self.store_generation,
                ),
            )
            return self.get_model_entry(tenant_id, user_id, entry_id)

    def get_model_entry(
        self, tenant_id: str, user_id: str, entry_id: str
    ) -> "ModelEntryRecord":
        with self._lock:
            self._ensure_open()
            row = self._connection.execute(
                "SELECT * FROM model_entries WHERE tenant_id = ? AND user_id = ? AND entry_id = ?",
                (_require_text(tenant_id, "tenant_id"), _require_text(user_id, "user_id"), entry_id),
            ).fetchone()
            if row is None:
                raise DurableStoreError(
                    StoreErrorCode.IDENTITY_MISMATCH, "model entry not found"
                )
            return self._model_entry_contract(row)

    def set_default_model_entry(
        self, tenant_id: str, user_id: str, entry_id: str
    ) -> "ModelEntryRecord":
        """Atomic default swap — clears the old default in the same txn."""
        tenant_id = _require_text(tenant_id, "tenant_id")
        user_id = _require_text(user_id, "user_id")
        with self._write_transaction() as connection:
            from agent.model_policy import is_deepseek_pro

            entry = self.get_model_entry(tenant_id, user_id, entry_id)
            if entry.provider == "deepseek" and is_deepseek_pro(entry.model_id):
                raise DurableStoreError(StoreErrorCode.INVALID_ARGUMENT, "DeepSeek Pro is disabled. Select deepseek-flash.")
            connection.execute(
                "UPDATE model_entries SET is_default = (entry_id = ?) WHERE tenant_id = ? AND user_id = ?",
                (entry_id, tenant_id, user_id),
            )
            return self.get_model_entry(tenant_id, user_id, entry_id)

    def get_default_model_entry(
        self, tenant_id: str, user_id: str
    ) -> "ModelEntryRecord | None":
        with self._lock:
            self._ensure_open()
            row = self._connection.execute(
                """
                SELECT * FROM model_entries
                WHERE tenant_id = ? AND user_id = ? AND is_default = 1 LIMIT 1
                """,
                (_require_text(tenant_id, "tenant_id"), _require_text(user_id, "user_id")),
            ).fetchone()
            return self._model_entry_contract(row) if row is not None else None

    def delete_model_entry(self, tenant_id: str, user_id: str, entry_id: str) -> None:
        with self._write_transaction() as connection:
            result = connection.execute(
                "DELETE FROM model_entries WHERE tenant_id = ? AND user_id = ? AND entry_id = ?",
                (_require_text(tenant_id, "tenant_id"), _require_text(user_id, "user_id"), entry_id),
            )
            if result.rowcount != 1:
                raise DurableStoreError(
                    StoreErrorCode.IDENTITY_MISMATCH, "model entry not found in the requested scope"
                )

    def get_user_setting(self, tenant_id: str, user_id: str, key: str) -> str | None:
        with self._lock:
            self._ensure_open()
            row = self._connection.execute(
                "SELECT value FROM user_settings WHERE tenant_id = ? AND user_id = ? AND key = ?",
                (_require_text(tenant_id, "tenant_id"), _require_text(user_id, "user_id"), key),
            ).fetchone()
            return row["value"] if row is not None else None

    def set_user_setting(self, tenant_id: str, user_id: str, key: str, value: str) -> None:
        with self._write_transaction() as connection:
            connection.execute(
                """
                INSERT INTO user_settings (tenant_id, user_id, key, value, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (tenant_id, user_id, key) DO UPDATE SET
                    value = excluded.value, updated_at = excluded.updated_at
                """,
                (_require_text(tenant_id, "tenant_id"), _require_text(user_id, "user_id"), key, value, _now()),
            )

    def get_venus_style(self, tenant_id: str, user_id: str) -> "tuple[str, str]":
        """Personal default writing style → (text, updated_at); ("", "") when unset."""
        with self._lock:
            self._ensure_open()
            row = self._connection.execute(
                "SELECT style_text, updated_at FROM venus_styles WHERE tenant_id = ? AND user_id = ?",
                (_require_text(tenant_id, "tenant_id"), _require_text(user_id, "user_id")),
            ).fetchone()
            return ("", "") if row is None else (str(row["style_text"]), str(row["updated_at"]))

    def save_venus_style(self, tenant_id: str, user_id: str, style_text: str) -> str:
        """Upsert the personal default; returns updated_at."""
        import time

        updated_at = str(time.time_ns())
        with self._write_transaction() as connection:
            connection.execute(
                """
                INSERT INTO venus_styles (tenant_id, user_id, style_text, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (tenant_id, user_id) DO UPDATE SET
                    style_text = excluded.style_text,
                    updated_at = excluded.updated_at
                """,
                (
                    _require_text(tenant_id, "tenant_id"),
                    _require_text(user_id, "user_id"),
                    str(style_text or ""),
                    updated_at,
                ),
            )
        return updated_at

    @staticmethod
    def _model_entry_contract(row: sqlite3.Row) -> "ModelEntryRecord":
        return _row_to_record(ModelEntryRecord, row)

    def list_pending_approvals(
        self, tenant_id: str, user_id: str = "", *, limit: int = 200
    ) -> "list[ApprovalRecord]":
        """Pending approvals across the requesting user's sessions —
        Omni pending overview."""
        tenant_id = _require_text(tenant_id, "tenant_id")
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                """
                SELECT ra.tenant_id, ra.session_id, ra.run_id, ra.approval_id,
                       ra.action, ra.scope, ra.params_json, ra.risk_level,
                       ra.status, ra.decided_by, ra.decided_at,
                       ra.created_at, ra.store_generation, ra.response_json
                FROM run_approvals ra
                JOIN session_heads sh
                  ON sh.tenant_id = ra.tenant_id AND sh.session_id = ra.session_id
                WHERE ra.tenant_id = ? AND ra.status = 'PENDING'
                  AND (? = '' OR sh.user_id = ?)
                ORDER BY ra.created_at ASC
                LIMIT ?
                """,
                (tenant_id, str(user_id), str(user_id), int(limit)),
            ).fetchall()
            return [
                self._approval_contract(row)
                for row in rows
                if str(row["store_generation"]) == self.store_generation
            ]

    @staticmethod
    def _schedule_contract(row: sqlite3.Row) -> "ScheduledTaskRecord":
        return ScheduledTaskRecord(
            tenant_id=str(row["tenant_id"]),
            schedule_id=str(row["schedule_id"]),
            session_id=str(row["session_id"]),
            request_text=str(row["request_text"]),
            user_id=str(row["user_id"]),
            auto_eval=bool(row["auto_eval"]),
            target_planet=str(row["target_planet"]),
            interval_seconds=int(row["interval_seconds"]),
            status=str(row["status"]),
            next_fire_at=str(row["next_fire_at"]),
            last_fired_at=str(row["last_fired_at"]),
            last_run_id=str(row["last_run_id"]),
            fire_count=int(row["fire_count"]),
            created_at=str(row["created_at"]),
            store_generation=str(row["store_generation"]),
            trigger_json=str(row["trigger_json"]),
            retry_max=int(row["retry_max"]),
            retry_interval_seconds=int(row["retry_interval_seconds"]),
        )

    def upsert_profile(
        self,
        tenant_id: str,
        profile_id: str,
        *,
        display_name: str = "",
        planet_affinity: str = "",
        model_ref: str = "",
        skill_refs_json: str = "[]",
        permission_policy_json: str = "{}",
    ) -> "AgentProfileRecord":
        tenant_id = _require_text(tenant_id, "tenant_id")
        profile_id = _require_text(profile_id, "profile_id")
        with self._write_transaction() as connection:
            connection.execute(
                """
                INSERT INTO agent_profiles
                    (tenant_id, profile_id, display_name, planet_affinity,
                     model_ref, skill_refs_json, permission_policy_json,
                     created_at, updated_at, store_generation)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (tenant_id, profile_id) DO UPDATE SET
                    display_name = excluded.display_name,
                    planet_affinity = excluded.planet_affinity,
                    model_ref = excluded.model_ref,
                    skill_refs_json = excluded.skill_refs_json,
                    permission_policy_json = excluded.permission_policy_json,
                    updated_at = excluded.updated_at
                """,
                (
                    tenant_id, profile_id, str(display_name),
                    str(planet_affinity), str(model_ref),
                    str(skill_refs_json), str(permission_policy_json),
                    _now(), _now(), self.store_generation,
                ),
            )
            row = connection.execute(
                """
                SELECT tenant_id, profile_id, display_name, planet_affinity,
                       model_ref, skill_refs_json, permission_policy_json,
                       created_at, updated_at, store_generation
                FROM agent_profiles
                WHERE tenant_id = ? AND profile_id = ?
                """,
                (tenant_id, profile_id),
            ).fetchone()
            return self._profile_contract(row)

    def get_profile(
        self, tenant_id: str, profile_id: str
    ) -> "AgentProfileRecord | None":
        with self._lock:
            self._ensure_open()
            row = self._connection.execute(
                """
                SELECT tenant_id, profile_id, display_name, planet_affinity,
                       model_ref, skill_refs_json, permission_policy_json,
                       created_at, updated_at, store_generation
                FROM agent_profiles
                WHERE tenant_id = ? AND profile_id = ?
                """,
                (tenant_id, profile_id),
            ).fetchone()
            if row is None or str(row["store_generation"]) != self.store_generation:
                return None
            return self._profile_contract(row)

    def list_profiles(
        self, tenant_id: str, *, limit: int = 200
    ) -> "list[AgentProfileRecord]":
        tenant_id = _require_text(tenant_id, "tenant_id")
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                """
                SELECT tenant_id, profile_id, display_name, planet_affinity,
                       model_ref, skill_refs_json, permission_policy_json,
                       created_at, updated_at, store_generation
                FROM agent_profiles
                WHERE tenant_id = ?
                ORDER BY profile_id ASC
                LIMIT ?
                """,
                (tenant_id, int(limit)),
            ).fetchall()
            return [
                self._profile_contract(row)
                for row in rows
                if str(row["store_generation"]) == self.store_generation
            ]

    @staticmethod
    def _profile_contract(row: sqlite3.Row) -> "AgentProfileRecord":
        return _row_to_record(AgentProfileRecord, row)

    def upsert_workspace(
        self,
        tenant_id: str,
        workspace_id: str,
        *,
        display_name: str = "",
        path: str = "",
        paths_json: str = "[]",
        capabilities_json: str = "[]",
        default_profile_id: str = "",
        description: str = "",
    ) -> "WorkspaceRecord":
        tenant_id = _require_text(tenant_id, "tenant_id")
        workspace_id = _require_text(workspace_id, "workspace_id")
        with self._write_transaction() as connection:
            connection.execute(
                """
                INSERT INTO workspace_registry
                    (tenant_id, workspace_id, display_name, path, paths_json,
                     capabilities_json, default_profile_id, description,
                     created_at, updated_at, store_generation)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (tenant_id, workspace_id) DO UPDATE SET
                    display_name = excluded.display_name,
                    path = excluded.path,
                    paths_json = excluded.paths_json,
                    capabilities_json = excluded.capabilities_json,
                    default_profile_id = excluded.default_profile_id,
                    description = excluded.description,
                    updated_at = excluded.updated_at
                """,
                (
                    tenant_id, workspace_id, str(display_name), str(path),
                    str(paths_json), str(capabilities_json), str(default_profile_id),
                    str(description), _now(), _now(), self.store_generation,
                ),
            )
            row = connection.execute(
                """
                SELECT tenant_id, workspace_id, display_name, path, paths_json,
                       capabilities_json, default_profile_id, description,
                       created_at, updated_at, store_generation
                FROM workspace_registry
                WHERE tenant_id = ? AND workspace_id = ?
                """,
                (tenant_id, workspace_id),
            ).fetchone()
            return self._workspace_contract(row)

    def list_workspaces(
        self, tenant_id: str, *, limit: int = 50
    ) -> "list[WorkspaceRecord]":
        tenant_id = _require_text(tenant_id, "tenant_id")
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                """
                SELECT tenant_id, workspace_id, display_name, path, paths_json,
                       capabilities_json, default_profile_id, description,
                       created_at, updated_at, store_generation
                FROM workspace_registry
                WHERE tenant_id = ?
                ORDER BY workspace_id ASC
                LIMIT ?
                """,
                (tenant_id, int(limit)),
            ).fetchall()
            return [
                self._workspace_contract(row)
                for row in rows
                if str(row["store_generation"]) == self.store_generation
            ]

    @staticmethod
    def _workspace_contract(row: sqlite3.Row) -> "WorkspaceRecord":
        return _row_to_record(WorkspaceRecord, row)

    def assign_session_workspace(
        self, tenant_id: str, session_id: str, workspace_id: str
    ) -> None:
        tenant_id = _require_text(tenant_id, "tenant_id")
        session_id = _require_text(session_id, "session_id")
        with self._write_transaction() as connection:
            self._assign_session_workspace_tx(connection, tenant_id, session_id, str(workspace_id))

    @staticmethod
    def _assign_session_workspace_tx(
        connection: sqlite3.Connection, tenant_id: str, session_id: str, workspace_id: str,
    ) -> None:
        connection.execute(
            "UPDATE session_heads SET workspace_id = ? WHERE tenant_id = ? AND session_id = ?",
            (workspace_id, tenant_id, session_id),
        )

    def workspace_path(self, tenant_id: str, workspace_id: str) -> str:
        with self._lock:
            self._ensure_open()
            row = self._connection.execute(
                "SELECT path FROM workspace_registry WHERE tenant_id = ? AND workspace_id = ?",
                (tenant_id, workspace_id),
            ).fetchone()
            return str(row["path"]) if row is not None else ""

    def session_workspace_path(self, tenant_id: str, session_id: str) -> str:
        tenant_id = _require_text(tenant_id, "tenant_id")
        session_id = _require_text(session_id, "session_id")
        with self._lock:
            self._ensure_open()
            row = self._connection.execute(
                """
                SELECT wr.path
                FROM session_heads sh
                JOIN workspace_registry wr
                  ON wr.tenant_id = sh.tenant_id AND wr.workspace_id = sh.workspace_id
                WHERE sh.tenant_id = ? AND sh.session_id = ?
                """,
                (tenant_id, session_id),
            ).fetchone()
            return str(row["path"]) if row else ""

    def delete_workspace(self, tenant_id: str, workspace_id: str) -> bool:
        tenant_id = _require_text(tenant_id, "tenant_id")
        workspace_id = _require_text(workspace_id, "workspace_id")
        with self._write_transaction() as connection:
            connection.execute(
                "UPDATE session_heads SET workspace_id = '' WHERE tenant_id = ? AND workspace_id = ?",
                (tenant_id, workspace_id),
            )
            cur = connection.execute(
                "DELETE FROM workspace_registry WHERE tenant_id = ? AND workspace_id = ?",
                (tenant_id, workspace_id),
            )
            return cur.rowcount > 0

    def workspace_member_ids(self, tenant_id: str, workspace_id: str) -> list[str]:
        tenant_id = _require_text(tenant_id, "tenant_id")
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                "SELECT session_id FROM session_heads WHERE tenant_id = ? AND workspace_id = ?",
                (tenant_id, workspace_id),
            ).fetchall()
            return [str(r["session_id"]) for r in rows]

    def session_workspace_id(self, tenant_id: str, session_id: str) -> str:
        tenant_id = _require_text(tenant_id, "tenant_id")
        session_id = _require_text(session_id, "session_id")
        with self._lock:
            self._ensure_open()
            row = self._connection.execute(
                "SELECT workspace_id FROM session_heads WHERE tenant_id = ? AND session_id = ?",
                (tenant_id, session_id),
            ).fetchone()
            return str(row["workspace_id"]) if row else ""

    def add_participant(
        self,
        tenant_id: str,
        session_id: str,
        participant_id: str,
        *,
        role: str = "member",
    ) -> None:
        """Idempotent session roster append (INSERT OR IGNORE)."""
        tenant_id = _require_text(tenant_id, "tenant_id")
        session_id = _require_text(session_id, "session_id")
        participant_id = _require_text(participant_id, "participant_id")
        with self._write_transaction() as connection:
            connection.execute(
                """
                INSERT OR IGNORE INTO session_participants
                    (tenant_id, session_id, participant_id, role,
                     joined_at, store_generation)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    tenant_id, session_id, participant_id,
                    str(role), _now(), self.store_generation,
                ),
            )

    def list_participants(
        self, tenant_id: str, session_id: str
    ) -> "list[SessionParticipantRecord]":
        tenant_id = _require_text(tenant_id, "tenant_id")
        session_id = _require_text(session_id, "session_id")
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                """
                SELECT tenant_id, session_id, participant_id, role,
                       joined_at, store_generation
                FROM session_participants
                WHERE tenant_id = ? AND session_id = ?
                ORDER BY joined_at ASC
                """,
                (tenant_id, session_id),
            ).fetchall()
            return [
                SessionParticipantRecord(
                    tenant_id=str(r["tenant_id"]),
                    session_id=str(r["session_id"]),
                    participant_id=str(r["participant_id"]),
                    role=str(r["role"]),
                    joined_at=str(r["joined_at"]),
                    store_generation=str(r["store_generation"]),
                )
                for r in rows
                if str(r["store_generation"]) == self.store_generation
            ]

    def search_artifacts(
        self,
        tenant_id: str,
        query: str = "",
        *,
        session_id: str | None = None,
        limit: int = 200,
    ) -> "list[dict[str, Any]]":
        """Jupiter deep index: artifacts across all sessions of a tenant —
        the durable index, not a re-scan."""
        tenant_id = _require_text(tenant_id, "tenant_id")
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                """
                SELECT tenant_id, session_id, run_id, artifact_id,
                       artifact_type, digest, reference, exists_flag,
                       verified, producer_workflow_id, producer_stage_id,
                       producer_task_id, updated_at
                FROM artifact_metadata
                WHERE tenant_id = ?
                  AND (? = '' OR session_id = ?)
                  AND (
                        ? = ''
                     OR artifact_id LIKE ?
                     OR reference LIKE ?
                     OR artifact_type LIKE ?
                  )
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (
                    tenant_id,
                    str(session_id or ""),
                    str(session_id or ""),
                    str(query or ""),
                    f"%{query or ''}%",
                    f"%{query or ''}%",
                    f"%{query or ''}%",
                    int(limit),
                ),
            ).fetchall()
            return [
                {
                    "tenant_id": str(r["tenant_id"]),
                    "session_id": str(r["session_id"]),
                    "run_id": str(r["run_id"]),
                    "artifact_id": str(r["artifact_id"]),
                    "artifact_type": str(r["artifact_type"]),
                    "digest": str(r["digest"]),
                    "reference": str(r["reference"]),
                    "exists": bool(r["exists_flag"]),
                    "verified": bool(r["verified"]),
                    "producer_workflow_id": str(r["producer_workflow_id"]),
                    "producer_stage_id": str(r["producer_stage_id"]),
                    "producer_task_id": str(r["producer_task_id"]),
                    "updated_at": str(r["updated_at"]),
                }
                for r in rows
            ]

    def record_evaluation(
        self,
        tenant_id: str,
        session_id: str,
        eval_id: str,
        *,
        name: str = "",
        run_id: str = "",
        baseline_ref: str = "",
        candidate_ref: str = "",
        score: float = 0.0,
        verdict: str = "neutral",
        notes: str = "",
    ) -> "EvaluationRecord":
        tenant_id = _require_text(tenant_id, "tenant_id")
        session_id = _require_text(session_id, "session_id")
        eval_id = _require_text(eval_id, "eval_id")
        if verdict not in EVALUATION_VERDICTS:
            raise DurableStoreError(
                StoreErrorCode.INVALID_ARGUMENT,
                f"verdict must be one of {', '.join(EVALUATION_VERDICTS)}",
            )
        with self._write_transaction() as connection:
            connection.execute(
                """
                INSERT INTO evaluations
                    (tenant_id, session_id, eval_id, name, run_id,
                     baseline_ref, candidate_ref, score, verdict, notes,
                     created_at, store_generation)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (tenant_id, eval_id) DO UPDATE SET
                    name = excluded.name,
                    run_id = excluded.run_id,
                    baseline_ref = excluded.baseline_ref,
                    candidate_ref = excluded.candidate_ref,
                    score = excluded.score,
                    verdict = excluded.verdict,
                    notes = excluded.notes
                """,
                (
                    tenant_id, session_id, eval_id, str(name), str(run_id),
                    str(baseline_ref), str(candidate_ref), float(score),
                    str(verdict), str(notes), _now(), self.store_generation,
                ),
            )
            return EvaluationRecord(
                tenant_id=tenant_id, session_id=session_id, eval_id=eval_id,
                name=str(name), run_id=str(run_id),
                baseline_ref=str(baseline_ref),
                candidate_ref=str(candidate_ref), score=float(score),
                verdict=str(verdict), notes=str(notes),
                created_at=_now(), store_generation=self.store_generation,
            )

    def list_evaluations(
        self,
        tenant_id: str,
        *,
        session_id: str | None = None,
        limit: int = 200,
    ) -> "list[EvaluationRecord]":
        tenant_id = _require_text(tenant_id, "tenant_id")
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                """
                SELECT tenant_id, session_id, eval_id, name, run_id,
                       baseline_ref, candidate_ref, score, verdict, notes,
                       created_at, store_generation
                FROM evaluations
                WHERE tenant_id = ? AND (? = '' OR session_id = ?)
                ORDER BY created_at DESC LIMIT ?
                """,
                (tenant_id, str(session_id or ""), str(session_id or ""),
                 int(limit)),
            ).fetchall()
            return [
                EvaluationRecord(
                    tenant_id=str(r["tenant_id"]),
                    session_id=str(r["session_id"]),
                    eval_id=str(r["eval_id"]),
                    name=str(r["name"]),
                    run_id=str(r["run_id"]),
                    baseline_ref=str(r["baseline_ref"]),
                    candidate_ref=str(r["candidate_ref"]),
                    score=float(r["score"]),
                    verdict=str(r["verdict"]),
                    notes=str(r["notes"]),
                    created_at=str(r["created_at"]),
                    store_generation=str(r["store_generation"]),
                )
                for r in rows
                if str(r["store_generation"]) == self.store_generation
            ]

    def upsert_motif(
        self,
        tenant_id: str,
        motif_id: str,
        *,
        text: str,
        source: str = "user",
    ) -> "MotifRecord":
        tenant_id = _require_text(tenant_id, "tenant_id")
        motif_id = _require_text(motif_id, "motif_id")
        text = _require_text(text, "motif text")
        now = _now()
        with self._write_transaction() as connection:
            connection.execute(
                """
                INSERT INTO motifs
                    (tenant_id, motif_id, text, source, status,
                     created_at, updated_at, store_generation)
                VALUES (?, ?, ?, ?, 'open', ?, ?, ?)
                ON CONFLICT (tenant_id, motif_id) DO UPDATE SET
                    text = excluded.text, updated_at = excluded.updated_at
                """,
                (tenant_id, motif_id, text, str(source), now, now,
                 self.store_generation),
            )
            return MotifRecord(
                tenant_id=tenant_id, motif_id=motif_id, text=text,
                source=str(source), status="open", assigned_task_id="",
                resolution_run_id="", resolution="",
                created_at=now, updated_at=now,
                store_generation=self.store_generation,
            )

    def update_motif(
        self,
        tenant_id: str,
        motif_id: str,
        *,
        status: str | None = None,
        assigned_task_id: str | None = None,
        resolution_run_id: str | None = None,
        resolution: str | None = None,
    ) -> None:
        tenant_id = _require_text(tenant_id, "tenant_id")
        motif_id = _require_text(motif_id, "motif_id")
        sets = ["updated_at = ?"]
        params: list[Any] = [_now()]
        if status is not None:
            sets.append("status = ?"); params.append(status)
        if assigned_task_id is not None:
            sets.append("assigned_task_id = ?"); params.append(assigned_task_id)
        if resolution_run_id is not None:
            sets.append("resolution_run_id = ?"); params.append(resolution_run_id)
        if resolution is not None:
            sets.append("resolution = ?"); params.append(resolution)
        params.extend([tenant_id, motif_id])
        with self._write_transaction() as connection:
            connection.execute(
                f"UPDATE motifs SET {', '.join(sets)} WHERE tenant_id = ? AND motif_id = ?",
                params,
            )

    def get_motif(self, tenant_id: str, motif_id: str) -> "MotifRecord | None":
        """Identity lookup — validation must not depend on a paged list."""
        tenant_id = _require_text(tenant_id, "tenant_id")
        motif_id = _require_text(motif_id, "motif_id")
        with self._lock:
            self._ensure_open()
            row = self._connection.execute(
                """
                SELECT tenant_id, motif_id, text, source, status, assigned_task_id,
                       resolution_run_id, resolution, created_at, updated_at,
                       store_generation
                FROM motifs WHERE tenant_id = ? AND motif_id = ?
                """,
                (tenant_id, motif_id),
            ).fetchone()
            if row is None or str(row["store_generation"]) != self.store_generation:
                return None
            return MotifRecord(
                tenant_id=str(row["tenant_id"]),
                motif_id=str(row["motif_id"]),
                text=str(row["text"]),
                source=str(row["source"]),
                status=str(row["status"]),
                assigned_task_id=str(row["assigned_task_id"]),
                resolution_run_id=str(row["resolution_run_id"]),
                resolution=str(row["resolution"]),
                created_at=str(row["created_at"]),
                updated_at=str(row["updated_at"]),
                store_generation=str(row["store_generation"]),
            )

    def list_motifs(
        self, tenant_id: str, *, status: str | None = None, limit: int = 100
    ) -> "list[MotifRecord]":
        tenant_id = _require_text(tenant_id, "tenant_id")
        sql = """
            SELECT tenant_id, motif_id, text, source, status, assigned_task_id,
                   resolution_run_id, resolution, created_at, updated_at,
                   store_generation
            FROM motifs WHERE tenant_id = ?
        """
        params: list[Any] = [tenant_id]
        if status:
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY updated_at DESC LIMIT ?"
        params.append(int(limit))
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(sql, params).fetchall()
            return [
                MotifRecord(
                    tenant_id=str(r["tenant_id"]),
                    motif_id=str(r["motif_id"]),
                    text=str(r["text"]),
                    source=str(r["source"]),
                    status=str(r["status"]),
                    assigned_task_id=str(r["assigned_task_id"]),
                    resolution_run_id=str(r["resolution_run_id"]),
                    resolution=str(r["resolution"]),
                    created_at=str(r["created_at"]),
                    updated_at=str(r["updated_at"]),
                    store_generation=str(r["store_generation"]),
                )
                for r in rows
                if str(r["store_generation"]) == self.store_generation
            ]

    def get_workflow_graph(
        self, tenant_id: str, graph_id: str
    ) -> "WorkflowGraphRecord | None":
        tenant_id = _require_text(tenant_id, "tenant_id")
        graph_id = _require_text(graph_id, "graph_id")
        with self._lock:
            self._ensure_open()
            row = self._connection.execute(
                """
                SELECT tenant_id, graph_id, name, definition_json, owner,
                       created_at, updated_at, store_generation
                FROM workflow_graphs
                WHERE tenant_id = ? AND graph_id = ?
                """,
                (tenant_id, graph_id),
            ).fetchone()
            if row is None:
                return None
            if str(row["store_generation"]) != self.store_generation:
                return None
            return WorkflowGraphRecord(
                tenant_id=str(row["tenant_id"]),
                graph_id=str(row["graph_id"]),
                name=str(row["name"]),
                definition_json=str(row["definition_json"]),
                owner=str(row["owner"]),
                created_at=str(row["created_at"]),
                updated_at=str(row["updated_at"]),
                store_generation=str(row["store_generation"]),
            )

    def upsert_workflow_graph(
        self,
        tenant_id: str,
        graph_id: str,
        *,
        name: str = "",
        definition_json: str = "{}",
        owner: str = "",
    ) -> "WorkflowGraphRecord":
        tenant_id = _require_text(tenant_id, "tenant_id")
        graph_id = _require_text(graph_id, "graph_id")
        now = _now()
        with self._write_transaction() as connection:
            connection.execute(
                """
                INSERT INTO workflow_graphs
                    (tenant_id, graph_id, name, definition_json, owner,
                     created_at, updated_at, store_generation)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (tenant_id, graph_id) DO UPDATE SET
                    name = excluded.name,
                    definition_json = excluded.definition_json,
                    owner = excluded.owner,
                    updated_at = excluded.updated_at
                """,
                (
                    tenant_id, graph_id, str(name), str(definition_json),
                    str(owner), now, now, self.store_generation,
                ),
            )
            return WorkflowGraphRecord(
                tenant_id=tenant_id, graph_id=graph_id, name=str(name),
                definition_json=str(definition_json), owner=str(owner),
                created_at=now, updated_at=now,
                store_generation=self.store_generation,
            )

    def upsert_graph_execution_node(
        self,
        tenant_id: str,
        execution_id: str,
        node_id: str,
        *,
        graph_id: str,
        session_id: str,
        position: int = 0,
        task_id: str = "",
        run_id: str = "",
        child_session_id: str = "",
        status: str = "PENDING",
        detail: str = "",
        driver_writer_id: str = "",
    ) -> "GraphExecutionNodeRecord":
        tenant_id = _require_text(tenant_id, "tenant_id")
        execution_id = _require_text(execution_id, "execution_id")
        node_id = _require_text(node_id, "node_id")
        now = _now()
        with self._write_transaction() as connection:
            connection.execute(
                """
                INSERT INTO graph_execution_nodes
                    (tenant_id, execution_id, node_id, graph_id, session_id,
                     position, task_id, run_id, child_session_id, status,
                     detail, driver_writer_id, updated_at, store_generation)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (tenant_id, execution_id, node_id) DO UPDATE SET
                    task_id = excluded.task_id,
                    run_id = excluded.run_id,
                    child_session_id = excluded.child_session_id,
                    status = excluded.status,
                    detail = excluded.detail,
                    driver_writer_id = excluded.driver_writer_id,
                    updated_at = excluded.updated_at
                """,
                (
                    tenant_id, execution_id, node_id, str(graph_id),
                    str(session_id), int(position), str(task_id), str(run_id),
                    str(child_session_id), str(status), str(detail),
                    str(driver_writer_id), now, self.store_generation,
                ),
            )
            return GraphExecutionNodeRecord(
                tenant_id=tenant_id, execution_id=execution_id,
                node_id=node_id, graph_id=str(graph_id),
                session_id=str(session_id), position=int(position),
                task_id=str(task_id), run_id=str(run_id),
                child_session_id=str(child_session_id), status=str(status),
                detail=str(detail), driver_writer_id=str(driver_writer_id),
                updated_at=now,
                store_generation=self.store_generation,
            )

    def list_graph_execution_nodes(
        self, tenant_id: str, execution_id: str
    ) -> "list[GraphExecutionNodeRecord]":
        tenant_id = _require_text(tenant_id, "tenant_id")
        execution_id = _require_text(execution_id, "execution_id")
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                """
                SELECT tenant_id, execution_id, node_id, graph_id, session_id,
                       position, task_id, run_id, child_session_id, status,
                       detail, driver_writer_id, updated_at, store_generation
                FROM graph_execution_nodes
                WHERE tenant_id = ? AND execution_id = ?
                ORDER BY position ASC
                """,
                (tenant_id, execution_id),
            ).fetchall()
            return [
                GraphExecutionNodeRecord(
                    tenant_id=str(r["tenant_id"]),
                    execution_id=str(r["execution_id"]),
                    node_id=str(r["node_id"]),
                    graph_id=str(r["graph_id"]),
                    session_id=str(r["session_id"]),
                    position=int(r["position"]),
                    task_id=str(r["task_id"]),
                    run_id=str(r["run_id"]),
                    child_session_id=str(r["child_session_id"]),
                    status=str(r["status"]),
                    detail=str(r["detail"]),
                    driver_writer_id=str(r["driver_writer_id"]),
                    updated_at=str(r["updated_at"]),
                    store_generation=str(r["store_generation"]),
                )
                for r in rows
                if str(r["store_generation"]) == self.store_generation
            ]

    def list_graph_executions(
        self, tenant_id: str, session_id: str, *, limit: int = 50
    ) -> "list[tuple[str, str, str]]":
        """Distinct executions in a session → (execution_id, graph_id,
        last updated_at), newest first."""
        tenant_id = _require_text(tenant_id, "tenant_id")
        session_id = _require_text(session_id, "session_id")
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                """
                SELECT execution_id, graph_id, MAX(updated_at) AS last_at
                FROM graph_execution_nodes
                WHERE tenant_id = ? AND session_id = ?
                GROUP BY execution_id, graph_id
                ORDER BY last_at DESC LIMIT ?
                """,
                (tenant_id, session_id, int(limit)),
            ).fetchall()
            return [
                (str(r["execution_id"]), str(r["graph_id"]), str(r["last_at"]))
                for r in rows
            ]

    def list_workflow_graphs(
        self, tenant_id: str, *, limit: int = 200
    ) -> "list[WorkflowGraphRecord]":
        tenant_id = _require_text(tenant_id, "tenant_id")
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                """
                SELECT tenant_id, graph_id, name, definition_json, owner,
                       created_at, updated_at, store_generation
                FROM workflow_graphs
                WHERE tenant_id = ?
                ORDER BY updated_at DESC LIMIT ?
                """,
                (tenant_id, int(limit)),
            ).fetchall()
            return [
                WorkflowGraphRecord(
                    tenant_id=str(r["tenant_id"]),
                    graph_id=str(r["graph_id"]),
                    name=str(r["name"]),
                    definition_json=str(r["definition_json"]),
                    owner=str(r["owner"]),
                    created_at=str(r["created_at"]),
                    updated_at=str(r["updated_at"]),
                    store_generation=str(r["store_generation"]),
                )
                for r in rows
                if str(r["store_generation"]) == self.store_generation
            ]

    def ensure_session(
        self,
        tenant_id: str,
        session_id: str,
        user_id: str = "",
        *,
        role: str = "member",
        planet: str = "",
        initial_summary: str = "",
    ) -> "SessionHead":
        """Idempotent session registration; every scope-ful write path
        calls this so sessions exist as first-class entities. A non-empty
        ``planet`` claims workstation ownership of an unclaimed session;
        the first claim wins and the returned head carries the owner."""
        tenant_id = _require_text(tenant_id, "tenant_id")
        session_id = _require_text(session_id, "session_id")
        planet = str(planet)
        with self._write_transaction() as connection:
            row = connection.execute(
                """
                SELECT tenant_id, session_id, user_id, store_generation, created_at, workspace_id, planet
                FROM session_heads
                WHERE tenant_id = ? AND session_id = ?
                """,
                (tenant_id, session_id),
            ).fetchone()
            if row is not None:
                if planet and not str(row["planet"]):
                    connection.execute(
                        "UPDATE session_heads SET planet = ? WHERE tenant_id = ? AND session_id = ?",
                        (planet, tenant_id, session_id),
                    )
                    return self._session_contract(
                        connection.execute(
                            """
                            SELECT tenant_id, session_id, user_id, store_generation, created_at, workspace_id, planet
                            FROM session_heads
                            WHERE tenant_id = ? AND session_id = ?
                            """,
                            (tenant_id, session_id),
                        ).fetchone()
                    )
                return self._session_contract(row)
            head = self._insert_session_tx(
                connection, tenant_id, session_id, str(user_id), role=str(role), planet=planet,
            )
            if initial_summary:
                # The fork inherits context only. It has no local Runs to skip.
                connection.execute(
                    """INSERT INTO session_summaries
                       (tenant_id, session_id, through_updated_at, through_run_id, summary, created_at)
                       VALUES (?, ?, '', '', ?, ?)""",
                    (tenant_id, session_id, initial_summary, _now()),
                )
            return head

    def _insert_session_tx(
        self,
        connection: sqlite3.Connection,
        tenant_id: str,
        session_id: str,
        user_id: str,
        *,
        role: str,
        planet: str,
    ) -> SessionHead:
        created_at = _now()
        connection.execute(
            """
            INSERT INTO session_heads
                (tenant_id, session_id, user_id, store_generation, created_at, planet)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (tenant_id, session_id, user_id, self.store_generation, created_at, planet),
        )
        if user_id:
            connection.execute(
                """
                INSERT OR IGNORE INTO session_participants
                    (tenant_id, session_id, participant_id, role, joined_at, store_generation)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (tenant_id, session_id, user_id, role, created_at, self.store_generation),
            )
        return SessionHead(
            tenant_id=tenant_id,
            session_id=session_id,
            user_id=user_id,
            store_generation=self.store_generation,
            created_at=created_at,
            planet=planet,
        )

    def delete_session(self, tenant_id: str, session_id: str) -> bool:
        """Remove a session from the registry. Runs/tasks keep their session
        locator but the session head no longer exists."""
        with self._write_transaction() as connection:
            linked = connection.execute(
                _WORK_ITEM_ROWS + " WHERE item.tenant_id = ? AND task.session_id = ? LIMIT 1",
                (tenant_id, session_id),
            ).fetchone()
            if linked is not None:
                raise DurableStoreError(
                    StoreErrorCode.INVALID_ARGUMENT, "session belongs to a work item",
                )
            cursor = connection.execute(
                "DELETE FROM session_heads WHERE tenant_id = ? AND session_id = ?",
                (tenant_id, session_id),
            )
            return cursor.rowcount > 0

    def list_sessions(
        self,
        tenant_id: str,
        *,
        limit: int = 500,
    ) -> "list[SessionHead]":
        """User-facing sessions. Delegated child sessions and work item
        sessions are internals reached through their Task or item."""
        tenant_id = _require_text(tenant_id, "tenant_id")
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                """
                SELECT tenant_id, session_id, user_id, store_generation, created_at, workspace_id, planet
                FROM session_heads AS session
                WHERE tenant_id = ?
                  AND instr(session_id, ?) = 0
                  AND NOT EXISTS (
                      SELECT 1 FROM work_items AS item
                      JOIN task_heads AS task
                        ON task.tenant_id = item.tenant_id AND task.task_id = item.task_id
                      WHERE item.tenant_id = session.tenant_id
                        AND task.session_id = session.session_id
                  )
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (tenant_id, SUBTASK_SESSION_MARKER, int(limit)),
            ).fetchall()
            return [
                self._session_contract(row)
                for row in rows
                if str(row["store_generation"]) == self.store_generation
            ]

    @staticmethod
    def _session_contract(row: sqlite3.Row) -> "SessionHead":
        return SessionHead(
            tenant_id=str(row["tenant_id"]),
            session_id=str(row["session_id"]),
            user_id=str(row["user_id"]),
            store_generation=str(row["store_generation"]),
            created_at=str(row["created_at"]),
            workspace_id=str(row["workspace_id"]) if "workspace_id" in row.keys() else "",
            planet=str(row["planet"]) if "planet" in row.keys() else "",
        )

    @staticmethod
    def _approval_contract(row: sqlite3.Row) -> "ApprovalRecord":
        return _row_to_record(ApprovalRecord, row)

    @staticmethod
    def _task_contract(row: sqlite3.Row) -> "TaskHead":
        return _row_to_record(TaskHead, row)

    @staticmethod
    def _interruption_contract(
        row: sqlite3.Row,
        *,
        idempotent: bool = False,
    ) -> DurableInterruptionRecord:
        from agent.interruption.contracts import (
            CancellationIntent,
            InterruptionPhase,
            InterruptionReason,
        )
        from agent.interruption.store import DurableInterruptionRecord

        try:
            details = json.loads(str(row["details_json"]))
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise DurableStoreError(
                StoreErrorCode.SCHEMA_INCOMPATIBLE,
                "durable interruption details are invalid",
            ) from exc
        if not isinstance(details, dict):
            raise DurableStoreError(
                StoreErrorCode.SCHEMA_INCOMPATIBLE,
                "durable interruption details must be a JSON object",
            )
        intent = CancellationIntent(
            tenant_id=str(row["tenant_id"]),
            user_id=str(row["user_id"]),
            session_id=str(row["session_id"]),
            run_id=str(row["run_id"]),
            request_id=str(row["cancel_request_id"]),
            requested_at=str(row["requested_at"]),
            requested_by=str(row["requested_by"]),
            reason=InterruptionReason(str(row["reason"])),
            revision=int(row["updated_revision"]),
            phase=InterruptionPhase(str(row["intent_phase"])),
            details=details,
        )
        return DurableInterruptionRecord(
            intent=intent,
            request_digest=str(row["request_digest"]),
            created_revision=int(row["created_revision"]),
            updated_revision=int(row["updated_revision"]),
            idempotent=idempotent,
        )

    @staticmethod
    def _interruption_columns() -> str:
        return """
            tenant_id, session_id, run_id, cancel_request_id, user_id,
            reason, requested_by, requested_at, intent_phase,
            request_digest, details_json, details_digest,
            created_revision, updated_revision, created_at, updated_at
        """

    @staticmethod
    def _raise_interruption_fault(
        actual: InterruptionFailurePoint | None,
        expected: InterruptionFailurePoint,
    ) -> None:
        if actual is expected:
            raise DurableStoreError(
                StoreErrorCode.INTERRUPTION_INJECTED_FAILURE,
                f"injected interruption transaction failure: {expected.value}",
            )

    def get_interruption(
        self,
        tenant_id: str,
        run_id: str,
        *,
        session_id: str | None = None,
    ) -> DurableInterruptionRecord | None:
        tenant_id = _require_text(tenant_id, "tenant_id")
        run_id = _require_text(run_id, "run_id")
        if session_id is not None:
            session_id = _require_text(session_id, "session_id")
        with self._lock:
            self._ensure_open()
            # Resolve ownership first so another tenant cannot use this API as
            # an interruption-intent existence oracle.
            self._fetch_head_tx(
                self._connection,
                tenant_id,
                run_id,
                session_id=session_id,
            )
            row = self._connection.execute(
                f"""
                SELECT {self._interruption_columns()}
                FROM run_interruption_intents
                WHERE tenant_id = ? AND run_id = ?
                """,
                (tenant_id, run_id),
            ).fetchone()
            return None if row is None else self._interruption_contract(row)

    def request_interruption(
        self,
        intent: CancellationIntent,
        *,
        request_digest: str,
        failure_point: InterruptionFailurePoint | None = None,
    ) -> DurableInterruptionRecord:
        """Atomically persist an intent, CANCELLING head and state event.

        This is a control-plane CAS: it does not steal the execution writer's
        fence.  Advancing or terminalizing the intent remains fence-owned by
        the worker that observes a safe boundary.
        """

        from agent.interruption.contracts import InterruptionPhase, InterruptionReason
        from agent.interruption.store import (
            DurableInterruptionRecord,
            InterruptionFailurePoint,
        )

        request_digest = _require_text(request_digest, "request_digest")
        if intent.reason not in {
            InterruptionReason.USER_CANCEL,
            InterruptionReason.RUN_TIMEOUT,
        }:
            raise DurableStoreError(
                StoreErrorCode.INVALID_ARGUMENT,
                "D2 durable interruption only accepts USER_CANCEL or RUN_TIMEOUT",
            )
        if intent.phase is not InterruptionPhase.REQUESTED:
            raise DurableStoreError(
                StoreErrorCode.INVALID_ARGUMENT,
                "new interruption intent must start in REQUESTED",
            )

        with self._write_transaction() as connection:
            request_row = connection.execute(
                f"""
                SELECT {self._interruption_columns()}
                FROM run_interruption_intents
                WHERE tenant_id = ? AND cancel_request_id = ?
                """,
                (intent.tenant_id, intent.request_id),
            ).fetchone()
            if request_row is not None:
                if (
                    str(request_row["run_id"]) != intent.run_id
                    or str(request_row["request_digest"]) != request_digest
                ):
                    raise DurableStoreError(
                        StoreErrorCode.INTERRUPTION_REQUEST_CONFLICT,
                        "cancel request_id is bound to different input",
                    )
                return self._interruption_contract(request_row, idempotent=True)

            head = self._fetch_head_tx(
                connection,
                intent.tenant_id,
                intent.run_id,
                session_id=intent.session_id,
            )
            existing = connection.execute(
                f"""
                SELECT {self._interruption_columns()}
                FROM run_interruption_intents
                WHERE tenant_id = ? AND run_id = ?
                """,
                (intent.tenant_id, intent.run_id),
            ).fetchone()
            if existing is not None:
                status = str(head["run_status"])
                code = {
                    "CANCELLING": StoreErrorCode.RUN_ALREADY_CANCELLING,
                    "CANCELLED": StoreErrorCode.RUN_ALREADY_CANCELLED,
                    "TIMED_OUT": StoreErrorCode.RUN_ALREADY_TIMED_OUT,
                }.get(status, StoreErrorCode.INTERRUPTION_REQUEST_CONFLICT)
                raise DurableStoreError(code, "Run already has an interruption intent")

            current_status = str(head["run_status"])
            if current_status == "CANCELLING":
                raise DurableStoreError(
                    StoreErrorCode.RUN_ALREADY_CANCELLING,
                    "Run is already cancelling",
                )
            if current_status == "CANCELLED":
                raise DurableStoreError(
                    StoreErrorCode.RUN_ALREADY_CANCELLED,
                    "Run is already cancelled",
                )
            if current_status == "TIMED_OUT":
                raise DurableStoreError(
                    StoreErrorCode.RUN_ALREADY_TIMED_OUT,
                    "Run has already timed out",
                )
            if current_status in {"COMPLETED", "FAILED_TERMINAL", "BLOCKED"}:
                raise DurableStoreError(
                    StoreErrorCode.RUN_NOT_CANCELLABLE,
                    "terminal Run does not accept cancellation",
                )

            revision = int(head["current_revision"]) + 1
            details = intent.to_dict()["details"]
            details_json = _canonical_json(details)
            details_digest = _digest_text(details_json)
            now = _now()
            connection.execute(
                """
                INSERT INTO run_interruption_intents
                    (tenant_id, session_id, run_id, cancel_request_id, user_id,
                     reason, requested_by, requested_at, intent_phase,
                     request_digest, details_json, details_digest,
                     created_revision, updated_revision, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'REQUESTED', ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    intent.tenant_id,
                    intent.session_id,
                    intent.run_id,
                    intent.request_id,
                    intent.user_id,
                    intent.reason.value,
                    intent.requested_by,
                    intent.requested_at,
                    request_digest,
                    details_json,
                    details_digest,
                    revision,
                    revision,
                    now,
                    now,
                ),
            )
            self._raise_interruption_fault(
                failure_point,
                InterruptionFailurePoint.AFTER_INTENT_INSERT,
            )

            revision_payload = {
                "interruption": {
                    **intent.to_dict(),
                    "revision": revision,
                },
                "run_status": "CANCELLING",
            }
            payload_json = _canonical_json(revision_payload)
            payload_digest = _digest_text(payload_json)
            connection.execute(
                """
                INSERT INTO run_resume_revisions
                    (tenant_id, session_id, run_id, revision, parent_digest,
                     payload_json, payload_digest, request_id, writer_id,
                     fence_token, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    intent.tenant_id,
                    intent.session_id,
                    intent.run_id,
                    revision,
                    str(head["current_digest"]),
                    payload_json,
                    payload_digest,
                    intent.request_id,
                    f"control:{intent.requested_by}",
                    now,
                ),
            )
            self._raise_interruption_fault(
                failure_point,
                InterruptionFailurePoint.AFTER_REVISION_INSERT,
            )

            event_payload = {
                "request_id": intent.request_id,
                "reason": intent.reason.value,
                "requested_by": intent.requested_by,
            }
            event_payload_json = _canonical_json(event_payload)
            self._append_event_tx(
                connection,
                tenant_id=intent.tenant_id,
                session_id=intent.session_id,
                run_id=intent.run_id,
                event_id=f"run-cancelling:{intent.run_id}:{intent.request_id}",
                event_type_value="run_cancelling",
                timestamp=intent.requested_at,
                optional_ids={
                    "workflow_id": None,
                    "stage_id": None,
                    "task_id": None,
                },
                payload_json=event_payload_json,
                payload_digest=_digest_text(event_payload_json),
                run_revision=revision,
            )
            self._raise_interruption_fault(
                failure_point,
                InterruptionFailurePoint.AFTER_EVENT_APPEND,
            )

            cursor = connection.execute(
                """
                UPDATE run_heads
                SET current_revision = ?, current_digest = ?, run_status = 'CANCELLING',
                    request_id = ?, updated_at = ?
                WHERE tenant_id = ? AND run_id = ?
                  AND current_revision = ? AND current_digest = ?
                """,
                (
                    revision,
                    payload_digest,
                    intent.request_id,
                    now,
                    intent.tenant_id,
                    intent.run_id,
                    int(head["current_revision"]),
                    str(head["current_digest"]),
                ),
            )
            if cursor.rowcount != 1:
                raise DurableStoreError(
                    StoreErrorCode.REVISION_CONFLICT,
                    "cancellation control revision CAS failed",
                )
            connection.execute(
                """UPDATE run_approvals SET status = 'EXPIRED', decided_at = ?
                   WHERE tenant_id = ? AND run_id = ? AND status = 'PENDING'""",
                (now, intent.tenant_id, intent.run_id),
            )
            self._raise_interruption_fault(
                failure_point,
                InterruptionFailurePoint.AFTER_HEAD_UPDATE,
            )
            self._raise_interruption_fault(
                failure_point,
                InterruptionFailurePoint.BEFORE_COMMIT,
            )
            saved = connection.execute(
                f"""
                SELECT {self._interruption_columns()}
                FROM run_interruption_intents
                WHERE tenant_id = ? AND run_id = ?
                """,
                (intent.tenant_id, intent.run_id),
            ).fetchone()
            assert saved is not None
            return self._interruption_contract(saved)

    def advance_interruption_phase(
        self,
        tenant_id: str,
        session_id: str,
        run_id: str,
        *,
        request_id: str,
        target_phase: InterruptionPhase,
        writer_id: str,
        fence_token: int,
        failure_point: InterruptionFailurePoint | None = None,
    ) -> DurableInterruptionRecord:
        """Advance an intent lifecycle under the current execution fence."""

        from agent.interruption.contracts import InterruptionPhase
        from agent.interruption.lifecycle import validate_phase_transition
        from agent.interruption.store import (
            DurableInterruptionRecord,
            InterruptionFailurePoint,
        )

        target_phase = InterruptionPhase(target_phase)
        with self._write_transaction() as connection:
            head = self._fetch_head_tx(
                connection,
                tenant_id,
                run_id,
                session_id=session_id,
            )
            if (
                str(head["current_writer_id"]) != writer_id
                or int(head["current_fence_token"]) != fence_token
            ):
                raise DurableStoreError(
                    StoreErrorCode.STALE_WRITER,
                    "only the current fence owner may observe interruption",
                )
            row = connection.execute(
                f"""
                SELECT {self._interruption_columns()}
                FROM run_interruption_intents
                WHERE tenant_id = ? AND run_id = ?
                """,
                (tenant_id, run_id),
            ).fetchone()
            if row is None:
                raise DurableStoreError(
                    StoreErrorCode.INTERRUPTION_INTENT_NOT_FOUND,
                    "Run has no durable interruption intent",
                )
            if str(row["cancel_request_id"]) != request_id:
                raise DurableStoreError(
                    StoreErrorCode.INTERRUPTION_REQUEST_CONFLICT,
                    "request_id does not identify the current interruption",
                )
            current_phase = InterruptionPhase(str(row["intent_phase"]))
            if current_phase is target_phase:
                return self._interruption_contract(row, idempotent=True)
            try:
                validate_phase_transition(current_phase, target_phase)
            except ValueError as exc:
                raise DurableStoreError(
                    StoreErrorCode.INTERRUPTION_PHASE_CONFLICT,
                    "interruption phase transition is not allowed",
                ) from exc
            if str(head["run_status"]) != "CANCELLING":
                raise DurableStoreError(
                    StoreErrorCode.INTERRUPTION_PHASE_CONFLICT,
                    "only a CANCELLING Run may advance interruption phase",
                )

            revision = int(head["current_revision"]) + 1
            updated_at = _now()
            cursor = connection.execute(
                """
                UPDATE run_interruption_intents
                SET intent_phase = ?, updated_revision = ?, updated_at = ?
                WHERE tenant_id = ? AND run_id = ? AND intent_phase = ?
                """,
                (
                    target_phase.value,
                    revision,
                    updated_at,
                    tenant_id,
                    run_id,
                    current_phase.value,
                ),
            )
            if cursor.rowcount != 1:
                raise DurableStoreError(
                    StoreErrorCode.REVISION_CONFLICT,
                    "interruption phase CAS failed",
                )
            self._raise_interruption_fault(
                failure_point,
                InterruptionFailurePoint.AFTER_PHASE_UPDATE,
            )
            payload = {
                "interruption_phase": target_phase.value,
                "request_id": request_id,
                "run_status": "CANCELLING",
            }
            payload_json = _canonical_json(payload)
            payload_digest = _digest_text(payload_json)
            connection.execute(
                """
                INSERT INTO run_resume_revisions
                    (tenant_id, session_id, run_id, revision, parent_digest,
                     payload_json, payload_digest, request_id, writer_id,
                     fence_token, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tenant_id,
                    session_id,
                    run_id,
                    revision,
                    str(head["current_digest"]),
                    payload_json,
                    payload_digest,
                    request_id,
                    writer_id,
                    fence_token,
                    updated_at,
                ),
            )
            cursor = connection.execute(
                """
                UPDATE run_heads
                SET current_revision = ?, current_digest = ?, updated_at = ?
                WHERE tenant_id = ? AND run_id = ?
                  AND current_revision = ? AND current_digest = ?
                  AND current_writer_id = ? AND current_fence_token = ?
                """,
                (
                    revision,
                    payload_digest,
                    updated_at,
                    tenant_id,
                    run_id,
                    int(head["current_revision"]),
                    str(head["current_digest"]),
                    writer_id,
                    fence_token,
                ),
            )
            if cursor.rowcount != 1:
                raise DurableStoreError(
                    StoreErrorCode.REVISION_CONFLICT,
                    "interruption phase head CAS failed",
                )
            self._raise_interruption_fault(
                failure_point,
                InterruptionFailurePoint.AFTER_HEAD_UPDATE,
            )
            self._raise_interruption_fault(
                failure_point,
                InterruptionFailurePoint.BEFORE_COMMIT,
            )
            saved = connection.execute(
                f"""
                SELECT {self._interruption_columns()}
                FROM run_interruption_intents
                WHERE tenant_id = ? AND run_id = ?
                """,
                (tenant_id, run_id),
            ).fetchone()
            assert saved is not None
            return self._interruption_contract(saved)

    def finalize_interruption(
        self,
        tenant_id: str,
        session_id: str,
        run_id: str,
        *,
        request_id: str,
        writer_id: str,
        fence_token: int,
        terminal_payload: Mapping[str, Any] | None = None,
        run_output: Mapping[str, Any] | None = None,
        artifacts: Sequence[ArtifactCommitFact] = (),
        failure_point: InterruptionFailurePoint | None = None,
    ) -> DurableInterruptionRecord:
        """Atomically finalize an observed cancellation or Run timeout."""

        from agent.interruption.contracts import InterruptionPhase, InterruptionReason
        from agent.interruption.store import (
            DurableInterruptionRecord,
            InterruptionFailurePoint,
        )

        with self._write_transaction() as connection:
            head = self._fetch_head_tx(
                connection,
                tenant_id,
                run_id,
                session_id=session_id,
            )
            if (
                str(head["current_writer_id"]) != writer_id
                or int(head["current_fence_token"]) != fence_token
            ):
                raise DurableStoreError(
                    StoreErrorCode.STALE_WRITER,
                    "only the current fence owner may finalize interruption",
                )
            row = connection.execute(
                f"""
                SELECT {self._interruption_columns()}
                FROM run_interruption_intents
                WHERE tenant_id = ? AND run_id = ?
                """,
                (tenant_id, run_id),
            ).fetchone()
            if row is None:
                raise DurableStoreError(
                    StoreErrorCode.INTERRUPTION_INTENT_NOT_FOUND,
                    "Run has no durable interruption intent",
                )
            if str(row["cancel_request_id"]) != request_id:
                raise DurableStoreError(
                    StoreErrorCode.INTERRUPTION_REQUEST_CONFLICT,
                    "request_id does not identify the current interruption",
                )

            reason = InterruptionReason(str(row["reason"]))
            target_status, event_type_value = {
                InterruptionReason.USER_CANCEL: ("CANCELLED", "run_cancelled"),
                InterruptionReason.RUN_TIMEOUT: ("TIMED_OUT", "run_timed_out"),
            }[reason]
            current_phase = InterruptionPhase(str(row["intent_phase"]))
            if current_phase is InterruptionPhase.FINALIZED:
                if str(head["run_status"]) != target_status:
                    raise DurableStoreError(
                        StoreErrorCode.INTERRUPTION_PHASE_CONFLICT,
                        "finalized intent disagrees with Run terminal status",
                    )
                return self._interruption_contract(row, idempotent=True)
            if current_phase not in {
                InterruptionPhase.OBSERVED,
                InterruptionPhase.CANCELLING,
            }:
                raise DurableStoreError(
                    StoreErrorCode.INTERRUPTION_PHASE_CONFLICT,
                    "interruption must be observed before terminalization",
                )
            if str(head["run_status"]) != "CANCELLING":
                raise DurableStoreError(
                    StoreErrorCode.INTERRUPTION_PHASE_CONFLICT,
                    "only a CANCELLING Run may finalize interruption",
                )

            revision = int(head["current_revision"]) + 1
            now = _now()
            cursor = connection.execute(
                """
                UPDATE run_interruption_intents
                SET intent_phase = 'FINALIZED', updated_revision = ?, updated_at = ?
                WHERE tenant_id = ? AND run_id = ? AND intent_phase = ?
                """,
                (
                    revision,
                    now,
                    tenant_id,
                    run_id,
                    current_phase.value,
                ),
            )
            if cursor.rowcount != 1:
                raise DurableStoreError(
                    StoreErrorCode.REVISION_CONFLICT,
                    "interruption finalization phase CAS failed",
                )
            self._raise_interruption_fault(
                failure_point,
                InterruptionFailurePoint.AFTER_PHASE_UPDATE,
            )

            if run_output is not None:
                self._insert_run_output_tx(
                    connection,
                    tenant_id=tenant_id,
                    session_id=session_id,
                    run_id=run_id,
                    revision=revision,
                    output=run_output,
                )
            self._insert_artifact_facts_tx(
                connection,
                tenant_id=tenant_id,
                session_id=session_id,
                run_id=run_id,
                revision=revision,
                request_id=request_id,
                artifacts=artifacts,
            )

            revision_payload = {
                "interruption_phase": "FINALIZED",
                "reason": reason.value,
                "request_id": request_id,
                "run_status": target_status,
            }
            payload_json = _canonical_json(revision_payload)
            payload_digest = _digest_text(payload_json)
            connection.execute(
                """
                INSERT INTO run_resume_revisions
                    (tenant_id, session_id, run_id, revision, parent_digest,
                     payload_json, payload_digest, request_id, writer_id,
                     fence_token, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tenant_id,
                    session_id,
                    run_id,
                    revision,
                    str(head["current_digest"]),
                    payload_json,
                    payload_digest,
                    request_id,
                    writer_id,
                    fence_token,
                    now,
                ),
            )
            self._raise_interruption_fault(
                failure_point,
                InterruptionFailurePoint.AFTER_REVISION_INSERT,
            )

            event_payload = {
                **dict(terminal_payload or {}),
                "request_id": request_id,
                "reason": reason.value,
            }
            event_payload_json = _canonical_json(event_payload)
            self._append_event_tx(
                connection,
                tenant_id=tenant_id,
                session_id=session_id,
                run_id=run_id,
                event_id=f"{event_type_value.replace('_', '-')}:{run_id}:{request_id}",
                event_type_value=event_type_value,
                timestamp=now,
                optional_ids={
                    "workflow_id": None,
                    "stage_id": None,
                    "task_id": None,
                },
                payload_json=event_payload_json,
                payload_digest=_digest_text(event_payload_json),
                run_revision=revision,
            )
            self._raise_interruption_fault(
                failure_point,
                InterruptionFailurePoint.AFTER_EVENT_APPEND,
            )
            cursor = connection.execute(
                """
                UPDATE run_heads
                SET current_revision = ?, current_digest = ?, run_status = ?,
                    request_id = ?, updated_at = ?
                WHERE tenant_id = ? AND run_id = ?
                  AND current_revision = ? AND current_digest = ?
                  AND current_writer_id = ? AND current_fence_token = ?
                """,
                (
                    revision,
                    payload_digest,
                    target_status,
                    request_id,
                    now,
                    tenant_id,
                    run_id,
                    int(head["current_revision"]),
                    str(head["current_digest"]),
                    writer_id,
                    fence_token,
                ),
            )
            if cursor.rowcount != 1:
                raise DurableStoreError(
                    StoreErrorCode.REVISION_CONFLICT,
                    "interruption finalization head CAS failed",
                )
            self._raise_interruption_fault(
                failure_point,
                InterruptionFailurePoint.AFTER_HEAD_UPDATE,
            )
            self._raise_interruption_fault(
                failure_point,
                InterruptionFailurePoint.BEFORE_COMMIT,
            )
            saved = connection.execute(
                f"""
                SELECT {self._interruption_columns()}
                FROM run_interruption_intents
                WHERE tenant_id = ? AND run_id = ?
                """,
                (tenant_id, run_id),
            ).fetchone()
            assert saved is not None
            return self._interruption_contract(saved)

    def _validate_write_head_tx(
        self,
        connection: sqlite3.Connection,
        tenant_id: str,
        session_id: str,
        run_id: str,
        *,
        writer_id: str,
        fence_token: int,
        expected_revision: int,
        expected_parent_digest: str,
        expected_store_generation: str | None = None,
    ) -> sqlite3.Row:
        self._check_generation(expected_store_generation)
        row = self._fetch_head_tx(
            connection,
            tenant_id,
            run_id,
            session_id=session_id,
        )
        if int(row["current_fence_token"]) != fence_token or str(row["current_writer_id"]) != writer_id:
            raise DurableStoreError(
                StoreErrorCode.STALE_WRITER,
                "writer fence token is no longer current",
            )
        if int(row["current_revision"]) != expected_revision:
            raise DurableStoreError(
                StoreErrorCode.REVISION_CONFLICT,
                f"expected revision {expected_revision}, actual {row['current_revision']}",
            )
        if str(row["current_digest"]) != expected_parent_digest:
            raise DurableStoreError(
                StoreErrorCode.PARENT_DIGEST_MISMATCH,
                "parent digest does not match the current Run head",
            )
        return row

    def get_current_fence(
        self,
        tenant_id: str,
        run_id: str,
        *,
        session_id: str | None = None,
    ) -> FenceGrant | None:
        head = self.get_run_head(tenant_id, run_id, session_id=session_id)
        if head is None:
            raise DurableStoreError(StoreErrorCode.RUN_NOT_FOUND, f"run not found: {run_id}")
        if not head.current_writer_id or head.current_fence_token == 0:
            return None
        return FenceGrant(
            tenant_id=head.tenant_id,
            session_id=head.session_id,
            run_id=head.run_id,
            writer_id=head.current_writer_id,
            fence_token=head.current_fence_token,
            fence_epoch=head.current_fence_token,
            run_revision=head.current_revision,
            store_generation=head.store_generation,
        )

    def acquire_fence(
        self,
        tenant_id: str,
        session_id: str,
        run_id: str,
        writer_id: str,
        *,
        expected_fence_token: int | None = None,
        request_id: str = "",
        expected_store_generation: str | None = None,
        worker_lease: bool = False,
    ) -> FenceGrant:
        tenant_id = _require_text(tenant_id, "tenant_id")
        session_id = _require_text(session_id, "session_id")
        run_id = _require_text(run_id, "run_id")
        writer_id = _require_text(writer_id, "writer_id")
        self._check_generation(expected_store_generation)
        with self._write_transaction() as connection:
            row = self._fetch_head_tx(connection, tenant_id, run_id, session_id=session_id)
            if worker_lease:
                self._converge_orphans_tx(
                    connection,
                    tenant_id,
                    session_id,
                    current_run_id=run_id,
                )
            current_token = int(row["current_fence_token"])
            current_writer = str(row["current_writer_id"])
            if current_writer == writer_id and current_token > 0:
                if expected_fence_token not in (None, 0, current_token):
                    raise DurableStoreError(
                        StoreErrorCode.STALE_WRITER,
                        "idempotent acquire used a different fence token",
                    )
                if worker_lease:
                    self._renew_worker_lease_tx(
                        connection,
                        tenant_id,
                        session_id,
                        run_id,
                        writer_id,
                        current_token,
                    )
                return FenceGrant(
                    tenant_id=tenant_id,
                    session_id=session_id,
                    run_id=run_id,
                    writer_id=writer_id,
                    fence_token=current_token,
                    fence_epoch=current_token,
                    run_revision=int(row["current_revision"]),
                    store_generation=self.store_generation,
                    idempotent=True,
                )
            if current_writer:
                raise DurableStoreError(
                    StoreErrorCode.FENCE_CONFLICT,
                    f"Run is already owned by writer {current_writer}",
                )
            now = _now()
            if worker_lease:
                lease = connection.execute(
                    """
                    SELECT writer_id, expires_at FROM run_worker_leases
                    WHERE tenant_id = ? AND run_id = ?
                    """,
                    (tenant_id, run_id),
                ).fetchone()
                if lease is not None and str(lease["expires_at"]) > now:
                    raise DurableStoreError(
                        StoreErrorCode.FENCE_CONFLICT,
                        f"Run worker lease is held by writer {lease['writer_id']}",
                    )
            if expected_fence_token is not None and expected_fence_token != current_token:
                raise DurableStoreError(
                    StoreErrorCode.STALE_WRITER,
                    "expected fence token does not match the released Run head",
                )
            token = current_token + 1
            self._insert_fence_tx(
                connection,
                tenant_id,
                session_id,
                run_id,
                writer_id,
                token,
                request_id,
            )
            connection.execute(
                """
                UPDATE run_heads
                SET current_writer_id = ?, current_fence_token = ?,
                    request_id = ?, updated_at = ?
                WHERE tenant_id = ? AND run_id = ?
                  AND current_fence_token = ? AND current_writer_id = ''
                """,
                (
                    writer_id,
                    token,
                    str(request_id),
                    now,
                    tenant_id,
                    run_id,
                    current_token,
                ),
            )
            if worker_lease:
                self._put_worker_lease_tx(
                    connection,
                    tenant_id,
                    session_id,
                    run_id,
                    writer_id,
                    token,
                )
            return FenceGrant(
                tenant_id=tenant_id,
                session_id=session_id,
                run_id=run_id,
                writer_id=writer_id,
                fence_token=token,
                fence_epoch=token,
                run_revision=int(row["current_revision"]),
                store_generation=self.store_generation,
            )

    def takeover_fence(
        self,
        tenant_id: str,
        session_id: str,
        run_id: str,
        writer_id: str,
        *,
        expected_fence_token: int,
        request_id: str = "",
        expected_store_generation: str | None = None,
        worker_lease: bool = False,
    ) -> FenceGrant:
        tenant_id = _require_text(tenant_id, "tenant_id")
        session_id = _require_text(session_id, "session_id")
        run_id = _require_text(run_id, "run_id")
        writer_id = _require_text(writer_id, "writer_id")
        self._check_generation(expected_store_generation)
        with self._write_transaction() as connection:
            row = self._fetch_head_tx(connection, tenant_id, run_id, session_id=session_id)
            if worker_lease:
                self._converge_orphans_tx(
                    connection,
                    tenant_id,
                    session_id,
                    current_run_id=run_id,
                )
            current_token = int(row["current_fence_token"])
            current_writer = str(row["current_writer_id"])
            if current_token != expected_fence_token:
                raise DurableStoreError(
                    StoreErrorCode.STALE_WRITER,
                    "takeover expected token is not current",
                )
            now = _now()
            if worker_lease:
                lease = connection.execute(
                    """
                    SELECT writer_id, fence_token, expires_at
                    FROM run_worker_leases
                    WHERE tenant_id = ? AND run_id = ?
                    """,
                    (tenant_id, run_id),
                ).fetchone()
                if lease is not None and str(lease["expires_at"]) > now:
                    if (
                        str(lease["writer_id"]) == writer_id
                        and int(lease["fence_token"]) == current_token
                        and current_writer == writer_id
                    ):
                        self._renew_worker_lease_tx(
                            connection,
                            tenant_id,
                            session_id,
                            run_id,
                            writer_id,
                            current_token,
                        )
                        return FenceGrant(
                            tenant_id=tenant_id,
                            session_id=session_id,
                            run_id=run_id,
                            writer_id=writer_id,
                            fence_token=current_token,
                            fence_epoch=current_token,
                            run_revision=int(row["current_revision"]),
                            store_generation=self.store_generation,
                            idempotent=True,
                        )
                    raise DurableStoreError(
                        StoreErrorCode.FENCE_CONFLICT,
                        f"Run worker lease is held by writer {lease['writer_id']}",
                    )
                if (
                    lease is None
                    and current_writer
                    and str(row["run_status"]).upper() == "RUNNING"
                ):
                    raise DurableStoreError(
                        StoreErrorCode.FENCE_CONFLICT,
                        "a running Run has no worker lease evidence",
                    )
            elif current_writer == writer_id and current_token > 0:
                return FenceGrant(
                    tenant_id=tenant_id,
                    session_id=session_id,
                    run_id=run_id,
                    writer_id=writer_id,
                    fence_token=current_token,
                    fence_epoch=current_token,
                    run_revision=int(row["current_revision"]),
                    store_generation=self.store_generation,
                    idempotent=True,
                )
            token = current_token + 1
            if current_token > 0:
                connection.execute(
                    """
                    UPDATE run_fences
                    SET released_at = COALESCE(released_at, ?)
                    WHERE tenant_id = ? AND run_id = ? AND fence_token = ?
                    """,
                    (now, tenant_id, run_id, current_token),
                )
            self._insert_fence_tx(
                connection,
                tenant_id,
                session_id,
                run_id,
                writer_id,
                token,
                request_id,
            )
            connection.execute(
                """
                UPDATE run_heads
                SET current_writer_id = ?, current_fence_token = ?,
                    request_id = ?, updated_at = ?
                WHERE tenant_id = ? AND run_id = ?
                  AND current_fence_token = ?
                """,
                (
                    writer_id,
                    token,
                    str(request_id),
                    now,
                    tenant_id,
                    run_id,
                    current_token,
                ),
            )
            if worker_lease:
                self._put_worker_lease_tx(
                    connection,
                    tenant_id,
                    session_id,
                    run_id,
                    writer_id,
                    token,
                )
            return FenceGrant(
                tenant_id=tenant_id,
                session_id=session_id,
                run_id=run_id,
                writer_id=writer_id,
                fence_token=token,
                fence_epoch=token,
                run_revision=int(row["current_revision"]),
                store_generation=self.store_generation,
            )

    def _insert_fence_tx(
        self,
        connection: sqlite3.Connection,
        tenant_id: str,
        session_id: str,
        run_id: str,
        writer_id: str,
        token: int,
        request_id: str,
    ) -> None:
        connection.execute(
            """
            INSERT INTO run_fences
                (tenant_id, session_id, run_id, writer_id, fence_token,
                 fence_epoch, acquired_at, released_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, NULL)
            """,
            (
                tenant_id,
                session_id,
                run_id,
                writer_id,
                token,
                token,
                _now(),
            ),
        )

    @staticmethod
    def _put_worker_lease_tx(
        connection: sqlite3.Connection,
        tenant_id: str,
        session_id: str,
        run_id: str,
        writer_id: str,
        fence_token: int,
    ) -> None:
        now = _now()
        connection.execute(
            """
            INSERT INTO run_worker_leases
                (tenant_id, session_id, run_id, writer_id, fence_token,
                 heartbeat_at, expires_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(tenant_id, run_id) DO UPDATE SET
                session_id = excluded.session_id,
                writer_id = excluded.writer_id,
                fence_token = excluded.fence_token,
                heartbeat_at = excluded.heartbeat_at,
                expires_at = excluded.expires_at
            """,
            (
                tenant_id,
                session_id,
                run_id,
                writer_id,
                fence_token,
                now,
                _worker_lease_expiry(),
            ),
        )

    def _converge_orphaned_run_tx(
        self,
        connection: sqlite3.Connection,
        tenant_id: str,
        session_id: str,
        row: Mapping[str, Any],
        now: str,
    ) -> None:
        """Fail an active head whose worker is provably gone.

        The worker lease is the liveness proof: an expired (or absent and
        stale) lease on an active head means the process died mid-run and
        the coroutine-level failure paths never ran.  Converging here —
        inside the same writer transaction that guards session admission —
        keeps a dead run from blocking the session forever.
        """
        run_id = str(row["run_id"])
        revision = int(row["current_revision"])
        connection.execute(
            "UPDATE run_approvals SET status='EXPIRED', decided_at=? WHERE tenant_id=? AND run_id=? AND status='PENDING'",
            (now, tenant_id, run_id),
        )
        detail = "工作进程已中断，可查看现场或继续处理。"
        work_detail = "工作进程已中断，隔离工作树已保留，可查看现场或继续处理。"
        updated = connection.execute(
            """UPDATE work_item_progress
               SET progress_json=json_set(progress_json,'$.stage','orphan','$.error','RUN_WORKER_LOST',
                  '$.detail',?)
               WHERE tenant_id=? AND run_id=? AND json_extract(progress_json,'$.stage') IN ('prepared','coding')""",
            (work_detail, tenant_id, run_id))
        if updated.rowcount:
            detail = work_detail
        self._insert_run_output_tx(
            connection, tenant_id=tenant_id, session_id=session_id, run_id=run_id,
            revision=revision, output={"text": detail, "created_at": now},
        )
        payload = {
            "request_id": "",
            "failure_code": "RUN_WORKER_LOST",
            "failure_detail": detail,
            "failure_class": "execution",
            "failed_component": "runtime",
            "retryable": False,
            "continuation": {
                "request": "",
                "goal": "",
                "missing": ["RUN_WORKER_LOST"],
                "observations": [],
            },
        }
        payload_json = _canonical_json(payload)
        self._append_event_tx(
            connection,
            tenant_id=tenant_id,
            session_id=session_id,
            run_id=run_id,
            event_id=f"run-failed:{run_id}:worker-lost:{revision}",
            event_type_value="run_failed",
            timestamp=now,
            optional_ids={
                "workflow_id": None,
                "stage_id": None,
                "task_id": None,
            },
            payload_json=payload_json,
            payload_digest=_digest_text(payload_json),
            run_revision=revision,
        )
        connection.execute(
            """
            UPDATE run_heads
            SET run_status = 'FAILED_TERMINAL', updated_at = ?
            WHERE tenant_id = ? AND run_id = ?
            """,
            (now, tenant_id, run_id),
        )
        connection.execute(
            """
            DELETE FROM run_worker_leases
            WHERE tenant_id = ? AND run_id = ?
            """,
            (tenant_id, run_id),
        )

    def converge_orphaned_graph_execution_nodes(
        self, execution_id: str | None = None
    ) -> int:
        """An open graph node row (PENDING/ADMITTED/RUNNING) only advances
        while its in-process driver lives — but several service instances
        may share one database, so 'this instance just started' is not
        proof that every driver is dead. A node converges only when ALL
        of the following hold:

        - it has no bound Run (run-bound rows project the authoritative
          head at read time and never need this sweep);
        - its driver writer holds no unexpired run worker lease anywhere —
          a live lease is positive proof the owning instance still runs;
        - no row in the same execution was updated inside the lease grace
          window — a just-seeded or mid-flight execution looks exactly
          like this row, and the driver's own next upsert is the freshest
          evidence it is alive.

        Called once at service start for every execution, and lazily from
        read paths with ``execution_id`` — a driver that died moments
        before a restart is skipped by the grace check at startup and
        would otherwise stay PENDING forever; the lazy call re-evaluates
        the same predicate once the row has aged past the window.
        """
        now = _now()
        lease_grace = (
            datetime.now(timezone.utc) - timedelta(seconds=WORKER_LEASE_SECONDS)
        ).isoformat().replace("+00:00", "Z")
        scope = "AND target.execution_id = ?" if execution_id else ""
        params = (
            (now, now, lease_grace, execution_id)
            if execution_id
            else (now, now, lease_grace)
        )
        with self._write_transaction() as connection:
            cursor = connection.execute(
                f"""
                UPDATE graph_execution_nodes AS target
                SET status = 'INTERRUPTED',
                    detail = 'graph driver lost: no live writer lease',
                    updated_at = ?
                WHERE target.status IN ('PENDING', 'ADMITTED', 'RUNNING')
                  AND target.run_id = ''
                  AND target.driver_writer_id NOT IN (
                      SELECT writer_id FROM run_worker_leases
                      WHERE expires_at > ?
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM graph_execution_nodes sibling
                      WHERE sibling.tenant_id = target.tenant_id
                        AND sibling.execution_id = target.execution_id
                        AND sibling.updated_at > ?
                  )
                  {scope}
                """,
                params,
            )
            return cursor.rowcount

    @staticmethod
    def _orphaned_runs(
        connection: sqlite3.Connection, tenant_id: str, session_id: str, current_run_id: str = "",
    ) -> sqlite3.Cursor:
        # A missing lease is normal briefly during worker acquisition.
        now = datetime.now(timezone.utc)
        grace = now - timedelta(seconds=WORKER_LEASE_SECONDS)
        scope = "AND h.tenant_id = ? AND h.session_id = ?" if session_id else ""
        return connection.execute(
            f"""
            SELECT h.tenant_id, h.session_id, h.run_id, h.current_revision
            FROM run_heads h LEFT JOIN run_worker_leases l
              ON l.tenant_id = h.tenant_id AND l.run_id = h.run_id
            WHERE (h.run_status IN ('CREATED', 'RUNNING', 'CANCELLING')
                   OR (h.run_status = 'WAITING_USER' AND EXISTS (
                       SELECT 1 FROM run_approvals a WHERE a.tenant_id=h.tenant_id
                       AND a.run_id=h.run_id AND a.action LIKE 'codex.%')))
              AND h.run_id <> ? {scope}
              AND (l.expires_at <= ? OR (l.run_id IS NULL AND h.updated_at <= ?))
            ORDER BY h.updated_at, h.run_id
            """,
            (current_run_id, *((tenant_id, session_id) if session_id else ()),
             now.isoformat().replace("+00:00", "Z"), grace.isoformat().replace("+00:00", "Z")),
        )

    def converge_orphaned_runs(self, tenant_id: str = "", session_id: str = "") -> int:
        """Sweep at startup or on demand. Only acquire a writer if recovery is needed."""
        with self._lock:
            self._ensure_open()
            if self._orphaned_runs(self._connection, tenant_id, session_id).fetchone() is None:
                return 0
        # A heartbeat or terminal transition may have won the race for the writer.
        with self._write_transaction() as connection:
            return self._converge_orphans_tx(connection, tenant_id, session_id)

    def _converge_orphans_tx(
        self,
        connection: sqlite3.Connection,
        tenant_id: str,
        session_id: str,
        *,
        current_run_id: str = "",
    ) -> int:
        rows = self._orphaned_runs(connection, tenant_id, session_id, current_run_id).fetchall()
        now = _now()
        for row in rows:
            self._converge_orphaned_run_tx(
                connection, row["tenant_id"], row["session_id"], row, now
            )
        return len(rows)

    @staticmethod
    def _renew_worker_lease_tx(
        connection: sqlite3.Connection,
        tenant_id: str,
        session_id: str,
        run_id: str,
        writer_id: str,
        fence_token: int,
    ) -> None:
        lease = connection.execute(
            """
            SELECT writer_id, fence_token, expires_at FROM run_worker_leases
            WHERE tenant_id = ? AND run_id = ? AND session_id = ?
            """,
            (tenant_id, run_id, session_id),
        ).fetchone()
        now = _now()
        if (
            lease is None
            or str(lease["writer_id"]) != writer_id
            or int(lease["fence_token"]) != fence_token
            or str(lease["expires_at"]) <= now
        ):
            raise DurableStoreError(
                StoreErrorCode.STALE_WRITER,
                "worker lease is absent, expired, or owned by another fence",
            )
        connection.execute(
            """
            UPDATE run_worker_leases
            SET heartbeat_at = ?, expires_at = ?
            WHERE tenant_id = ? AND run_id = ? AND session_id = ?
              AND writer_id = ? AND fence_token = ? AND expires_at > ?
            """,
            (
                now,
                _worker_lease_expiry(),
                tenant_id,
                run_id,
                session_id,
                writer_id,
                fence_token,
                now,
            ),
        )

    def renew_worker_lease(
        self,
        tenant_id: str,
        session_id: str,
        run_id: str,
        writer_id: str,
        fence_token: int,
        *,
        expected_store_generation: str | None = None,
    ) -> None:
        tenant_id = _require_text(tenant_id, "tenant_id")
        session_id = _require_text(session_id, "session_id")
        run_id = _require_text(run_id, "run_id")
        writer_id = _require_text(writer_id, "writer_id")
        if fence_token <= 0:
            raise DurableStoreError(
                StoreErrorCode.INVALID_ARGUMENT,
                "fence_token must be positive",
            )
        self._check_generation(expected_store_generation)
        with self._write_transaction() as connection:
            head = self._fetch_head_tx(
                connection,
                tenant_id,
                run_id,
                session_id=session_id,
            )
            if (
                str(head["current_writer_id"]) != writer_id
                or int(head["current_fence_token"]) != fence_token
            ):
                raise DurableStoreError(
                    StoreErrorCode.STALE_WRITER,
                    "worker no longer owns the current Run fence",
                )
            self._renew_worker_lease_tx(
                connection,
                tenant_id,
                session_id,
                run_id,
                writer_id,
                fence_token,
            )

    def release_fence(
        self,
        tenant_id: str,
        session_id: str,
        run_id: str,
        writer_id: str,
        fence_token: int,
        *,
        request_id: str = "",
        expected_store_generation: str | None = None,
    ) -> None:
        tenant_id = _require_text(tenant_id, "tenant_id")
        session_id = _require_text(session_id, "session_id")
        run_id = _require_text(run_id, "run_id")
        writer_id = _require_text(writer_id, "writer_id")
        self._check_generation(expected_store_generation)
        with self._write_transaction() as connection:
            row = self._fetch_head_tx(connection, tenant_id, run_id, session_id=session_id)
            current_token = int(row["current_fence_token"])
            current_writer = str(row["current_writer_id"])
            if current_writer == "" and current_token == fence_token:
                history = connection.execute(
                    """
                    SELECT writer_id, released_at FROM run_fences
                    WHERE tenant_id = ? AND run_id = ? AND fence_token = ?
                    """,
                    (tenant_id, run_id, fence_token),
                ).fetchone()
                if history is not None and str(history["writer_id"]) == writer_id and history["released_at"] is not None:
                    connection.execute(
                        """
                        DELETE FROM run_worker_leases
                        WHERE tenant_id = ? AND run_id = ? AND session_id = ?
                          AND writer_id = ? AND fence_token = ?
                        """,
                        (tenant_id, run_id, session_id, writer_id, fence_token),
                    )
                    return
            if current_writer != writer_id or current_token != fence_token:
                raise DurableStoreError(
                    StoreErrorCode.STALE_WRITER,
                    "only the current fence owner may release the Run",
                )
            connection.execute(
                """
                UPDATE run_heads
                SET current_writer_id = '', request_id = ?, updated_at = ?
                WHERE tenant_id = ? AND run_id = ?
                  AND current_writer_id = ? AND current_fence_token = ?
                """,
                (
                    str(request_id),
                    _now(),
                    tenant_id,
                    run_id,
                    writer_id,
                    fence_token,
                ),
            )
            connection.execute(
                """
                UPDATE run_fences
                SET released_at = COALESCE(released_at, ?)
                WHERE tenant_id = ? AND run_id = ? AND fence_token = ?
                """,
                (_now(), tenant_id, run_id, fence_token),
            )
            connection.execute(
                """
                DELETE FROM run_worker_leases
                WHERE tenant_id = ? AND run_id = ? AND session_id = ?
                  AND writer_id = ? AND fence_token = ?
                """,
                (tenant_id, run_id, session_id, writer_id, fence_token),
            )

    def append_revision(
        self,
        tenant_id: str,
        session_id: str,
        run_id: str,
        *,
        request_id: str,
        payload: Mapping[str, Any] | Sequence[Any],
        writer_id: str,
        fence_token: int,
        expected_revision: int,
        expected_parent_digest: str,
        run_status: str | None = None,
        expected_store_generation: str | None = None,
    ) -> RevisionRecord:
        tenant_id = _require_text(tenant_id, "tenant_id")
        session_id = _require_text(session_id, "session_id")
        run_id = _require_text(run_id, "run_id")
        writer_id = _require_text(writer_id, "writer_id")
        request_id = _require_text(request_id, "request_id")
        if expected_revision < 0 or fence_token <= 0:
            raise DurableStoreError(
                StoreErrorCode.INVALID_ARGUMENT,
                "expected_revision must be >= 0 and fence_token must be > 0",
            )
        if run_status is not None:
            run_status = _require_text(run_status, "run_status")
        payload_json = _canonical_json(payload)
        payload_digest = _digest_text(payload_json)
        self._check_generation(expected_store_generation)
        with self._write_transaction() as connection:
            row = self._validate_write_head_tx(
                connection,
                tenant_id,
                session_id,
                run_id,
                writer_id=writer_id,
                fence_token=fence_token,
                expected_revision=expected_revision,
                expected_parent_digest=expected_parent_digest,
                expected_store_generation=expected_store_generation,
            )
            revision = int(row["current_revision"]) + 1
            parent_digest = str(row["current_digest"])
            created_at = _now()
            connection.execute(
                """
                INSERT INTO run_resume_revisions
                    (tenant_id, session_id, run_id, revision, parent_digest,
                     payload_json, payload_digest, request_id, writer_id,
                     fence_token, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tenant_id,
                    session_id,
                    run_id,
                    revision,
                    parent_digest,
                    payload_json,
                    payload_digest,
                    request_id,
                    writer_id,
                    fence_token,
                    created_at,
                ),
            )
            new_status = run_status if run_status is not None else str(row["run_status"])
            cursor = connection.execute(
                """
                UPDATE run_heads
                SET current_revision = ?, current_digest = ?,
                    current_writer_id = ?, request_id = ?, run_status = ?,
                    updated_at = ?
                WHERE tenant_id = ? AND run_id = ?
                  AND current_revision = ? AND current_fence_token = ?
                  AND current_writer_id = ?
                """,
                (
                    revision,
                    payload_digest,
                    writer_id,
                    request_id,
                    new_status,
                    created_at,
                    tenant_id,
                    run_id,
                    expected_revision,
                    fence_token,
                    writer_id,
                ),
            )
            if cursor.rowcount != 1:
                raise DurableStoreError(
                    StoreErrorCode.REVISION_CONFLICT,
                    "Run head CAS did not update exactly one row",
                )
            return RevisionRecord(
                tenant_id=tenant_id,
                session_id=session_id,
                run_id=run_id,
                revision=revision,
                parent_digest=parent_digest,
                payload_json=payload_json,
                payload_digest=payload_digest,
                request_id=request_id,
                writer_id=writer_id,
                fence_token=fence_token,
                created_at=created_at,
            )

    def activate_workflow_with_checkpoint(
        self,
        tenant_id: str,
        session_id: str,
        run_id: str,
        workflow_id: str,
        *,
        request_id: str,
        writer_id: str,
        fence_token: int,
        expected_revision: int,
        expected_parent_digest: str,
        initial_checkpoint: Any,
        next_run_index: Any,
        expected_store_generation: str | None = None,
    ) -> Any:
        """Atomically publish pending -> active and its initial Checkpoint."""

        from agent.checkpoint.codec import checkpoint_digest, serialize_checkpoint
        from agent.run_resume.codec import run_index_digest, serialize_run_index

        tenant_id = _require_text(tenant_id, "tenant_id")
        session_id = _require_text(session_id, "session_id")
        run_id = _require_text(run_id, "run_id")
        workflow_id = _require_text(workflow_id, "workflow_id")
        request_id = _require_text(request_id, "request_id")
        writer_id = _require_text(writer_id, "writer_id")
        self._check_generation(expected_store_generation)
        with self._write_transaction() as connection:
            head = self._validate_write_head_tx(
                connection,
                tenant_id,
                session_id,
                run_id,
                writer_id=writer_id,
                fence_token=fence_token,
                expected_revision=expected_revision,
                expected_parent_digest=expected_parent_digest,
                expected_store_generation=expected_store_generation,
            )
            if (
                initial_checkpoint.run_id != run_id
                or initial_checkpoint.session_id != session_id
                or initial_checkpoint.workflow_id != workflow_id
                or initial_checkpoint.sequence_number != 0
                or initial_checkpoint.parent_checkpoint_id is not None
                or not initial_checkpoint.activation_attempt_id.strip()
            ):
                raise DurableStoreError(
                    StoreErrorCode.CHECKPOINT_LINEAGE_CONFLICT,
                    "activation checkpoint identity or initial lineage is invalid",
                )
            if initial_checkpoint.status.value != "RUNNING":
                raise DurableStoreError(
                    StoreErrorCode.RUN_INDEX_CONFLICT,
                    "activation checkpoint must start in RUNNING status",
                )
            summary = next_run_index.workflow(workflow_id)
            if summary is None or summary.status.value != "RUNNING":
                raise DurableStoreError(
                    StoreErrorCode.RUN_INDEX_CONFLICT,
                    "activation index must mark the Workflow RUNNING",
                )
            if (
                next_run_index.run_id != run_id
                or next_run_index.session_id != session_id
                or next_run_index.active_workflow_id != workflow_id
                or next_run_index.active_checkpoint_id != initial_checkpoint.checkpoint_id
                or summary.checkpoint_id != initial_checkpoint.checkpoint_id
                or summary.activation_attempt_id != initial_checkpoint.activation_attempt_id
                or next_run_index.revision != expected_revision + 1
                or next_run_index.parent_digest != expected_parent_digest
                or next_run_index.store_generation != self.store_generation
            ):
                raise DurableStoreError(
                    StoreErrorCode.RUN_INDEX_CONFLICT,
                    "activation index does not match the initial Checkpoint",
                )
            checkpoint_json = serialize_checkpoint(initial_checkpoint)
            checkpoint_hash = checkpoint_digest(initial_checkpoint)
            index_json = serialize_run_index(next_run_index)
            index_hash = run_index_digest(next_run_index)
            revision = expected_revision + 1
            now = _now()
            connection.execute(
                """
                INSERT INTO checkpoints
                    (tenant_id, session_id, run_id, workflow_id, checkpoint_id,
                     sequence_number, parent_checkpoint_id, activation_attempt_id,
                     payload_json, payload_digest, request_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?)
                """,
                (
                    tenant_id,
                    session_id,
                    run_id,
                    workflow_id,
                    initial_checkpoint.checkpoint_id,
                    initial_checkpoint.sequence_number,
                    initial_checkpoint.activation_attempt_id,
                    checkpoint_json,
                    checkpoint_hash,
                    request_id,
                    now,
                ),
            )
            connection.execute(
                """
                INSERT INTO run_resume_revisions
                    (tenant_id, session_id, run_id, revision, parent_digest,
                     payload_json, payload_digest, request_id, writer_id,
                     fence_token, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tenant_id,
                    session_id,
                    run_id,
                    revision,
                    expected_parent_digest,
                    index_json,
                    index_hash,
                    request_id,
                    writer_id,
                    fence_token,
                    now,
                ),
            )
            cursor = connection.execute(
                """
                UPDATE run_heads
                SET current_revision = ?, current_digest = ?,
                    current_writer_id = ?, request_id = ?, run_status = 'RUNNING',
                    updated_at = ?
                WHERE tenant_id = ? AND run_id = ?
                  AND current_revision = ? AND current_digest = ?
                  AND current_fence_token = ? AND current_writer_id = ?
                """,
                (
                    revision,
                    index_hash,
                    writer_id,
                    request_id,
                    now,
                    tenant_id,
                    run_id,
                    expected_revision,
                    expected_parent_digest,
                    fence_token,
                    writer_id,
                ),
            )
            if cursor.rowcount != 1:
                raise DurableStoreError(
                    StoreErrorCode.REVISION_CONFLICT,
                    "activation Run Head CAS did not update exactly one row",
                )
            activated_payload = {
                "workflow_id": workflow_id,
                "activation_attempt_id": initial_checkpoint.activation_attempt_id,
                "checkpoint_id": initial_checkpoint.checkpoint_id,
            }
            activated_payload_json = _canonical_json(activated_payload)
            self._append_event_tx(
                connection,
                tenant_id=tenant_id,
                session_id=session_id,
                run_id=run_id,
                event_id=(
                    f"workflow-activated:{run_id}:{workflow_id}:"
                    f"{initial_checkpoint.activation_attempt_id}"
                ),
                event_type_value="workflow_activated",
                timestamp=now,
                optional_ids={
                    "workflow_id": workflow_id,
                    "stage_id": initial_checkpoint.active_stage_id or None,
                    "task_id": initial_checkpoint.active_task_id or None,
                },
                payload_json=activated_payload_json,
                payload_digest=_digest_text(activated_payload_json),
                run_revision=revision,
            )
            return next_run_index

    def get_latest_revision(
        self,
        tenant_id: str,
        run_id: str,
        *,
        session_id: str | None = None,
    ) -> RevisionRecord | None:
        tenant_id = _require_text(tenant_id, "tenant_id")
        run_id = _require_text(run_id, "run_id")
        with self._lock:
            self._ensure_open()
            if session_id is not None:
                session_id = _require_text(session_id, "session_id")
            row = self._connection.execute(
                """
                SELECT tenant_id, session_id, run_id, revision, parent_digest,
                       payload_json, payload_digest, request_id, writer_id,
                       fence_token, created_at
                FROM run_resume_revisions
                WHERE tenant_id = ? AND run_id = ?
                ORDER BY revision DESC LIMIT 1
                """,
                (tenant_id, run_id),
            ).fetchone()
            if row is None:
                if self.get_run_head(tenant_id, run_id, session_id=session_id) is None:
                    return None
                return None
            if session_id is not None and str(row["session_id"]) != session_id:
                raise DurableStoreError(
                    StoreErrorCode.IDENTITY_MISMATCH,
                    "session does not match the revision identity",
                )
            return self._revision_contract(row)

    def get_checkpoint(
        self,
        tenant_id: str,
        run_id: str,
        checkpoint_id: str,
        *,
        session_id: str | None = None,
    ) -> Any | None:
        """Load one durable Checkpoint without exposing SQLite rows."""

        from agent.checkpoint.codec import (
            CheckpointCodecError,
            checkpoint_digest,
            deserialize_checkpoint,
        )

        tenant_id = _require_text(tenant_id, "tenant_id")
        run_id = _require_text(run_id, "run_id")
        checkpoint_id = _require_text(checkpoint_id, "checkpoint_id")
        with self._lock:
            self._ensure_open()
            row = self._connection.execute(
                """
                SELECT tenant_id, session_id, run_id, checkpoint_id,
                       payload_json, payload_digest
                FROM checkpoints
                WHERE tenant_id = ? AND run_id = ? AND checkpoint_id = ?
                """,
                (tenant_id, run_id, checkpoint_id),
            ).fetchone()
            if row is None:
                return None
            if session_id is not None and str(row["session_id"]) != session_id:
                raise DurableStoreError(
                    StoreErrorCode.IDENTITY_MISMATCH,
                    "session does not match the checkpoint identity",
                )
            try:
                checkpoint = deserialize_checkpoint(str(row["payload_json"]))
            except CheckpointCodecError as exc:
                raise DurableStoreError(
                    StoreErrorCode.CHECKPOINT_LINEAGE_CONFLICT,
                    "durable checkpoint payload is not recoverable",
                ) from exc
            if checkpoint_digest(checkpoint) != str(row["payload_digest"]):
                raise DurableStoreError(
                    StoreErrorCode.CHECKPOINT_LINEAGE_CONFLICT,
                    "durable checkpoint digest is inconsistent",
                )
            return checkpoint

    def checkpoint_history(
        self,
        tenant_id: str,
        run_id: str,
        *,
        session_id: str | None = None,
        workflow_id: str | None = None,
        activation_attempt_id: str | None = None,
    ) -> tuple[Any, ...]:
        """Return a decoded immutable Checkpoint lineage for a Run."""

        from agent.checkpoint.codec import (
            CheckpointCodecError,
            checkpoint_digest,
            deserialize_checkpoint,
        )

        tenant_id = _require_text(tenant_id, "tenant_id")
        run_id = _require_text(run_id, "run_id")
        clauses = ["tenant_id = ?", "run_id = ?"]
        parameters: list[Any] = [tenant_id, run_id]
        if session_id is not None:
            clauses.append("session_id = ?")
            parameters.append(_require_text(session_id, "session_id"))
        if workflow_id is not None:
            clauses.append("workflow_id = ?")
            parameters.append(_require_text(workflow_id, "workflow_id"))
        if activation_attempt_id is not None:
            clauses.append("activation_attempt_id = ?")
            parameters.append(str(activation_attempt_id))
        query = (
            "SELECT payload_json, payload_digest FROM checkpoints WHERE "
            + " AND ".join(clauses)
            + " ORDER BY created_at ASC, sequence_number ASC, checkpoint_id ASC"
        )
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(query, tuple(parameters)).fetchall()
            decoded: list[Any] = []
            for row in rows:
                try:
                    checkpoint = deserialize_checkpoint(str(row["payload_json"]))
                except CheckpointCodecError as exc:
                    raise DurableStoreError(
                        StoreErrorCode.CHECKPOINT_LINEAGE_CONFLICT,
                        "durable checkpoint payload is not recoverable",
                    ) from exc
                if checkpoint_digest(checkpoint) != str(row["payload_digest"]):
                    raise DurableStoreError(
                        StoreErrorCode.CHECKPOINT_LINEAGE_CONFLICT,
                        "durable checkpoint digest is inconsistent",
                    )
                decoded.append(checkpoint)
            return tuple(decoded)

    def latest_checkpoint(
        self,
        tenant_id: str,
        run_id: str,
        *,
        session_id: str | None = None,
        workflow_id: str | None = None,
        activation_attempt_id: str | None = None,
    ) -> Any | None:
        history = self.checkpoint_history(
            tenant_id,
            run_id,
            session_id=session_id,
            workflow_id=workflow_id,
            activation_attempt_id=activation_attempt_id,
        )
        return history[-1] if history else None

    def get_run_index(
        self,
        tenant_id: str,
        run_id: str,
        *,
        session_id: str | None = None,
    ) -> Any | None:
        """Decode the latest RunResumeIndex revision.

        Preparation rows share the revision ledger with index rows.  They are
        intentionally skipped here; the index remains the latest valid
        coordination projection until a Finalization Bundle publishes its
        successor.
        """

        from agent.run_resume.codec import (
            RunResumeCodecError,
            deserialize_run_index,
            run_index_digest,
        )

        tenant_id = _require_text(tenant_id, "tenant_id")
        run_id = _require_text(run_id, "run_id")
        with self._lock:
            self._ensure_open()
            if session_id is not None:
                session_id = _require_text(session_id, "session_id")
            rows = self._connection.execute(
                """
                SELECT session_id, revision, payload_json, payload_digest
                FROM run_resume_revisions
                WHERE tenant_id = ? AND run_id = ?
                ORDER BY revision DESC
                """,
                (tenant_id, run_id),
            ).fetchall()
            for row in rows:
                if session_id is not None and str(row["session_id"]) != session_id:
                    raise DurableStoreError(
                        StoreErrorCode.IDENTITY_MISMATCH,
                        "session does not match the Run index identity",
                    )
                try:
                    index = deserialize_run_index(str(row["payload_json"]))
                except RunResumeCodecError:
                    continue
                if index.run_id != run_id or index.session_id != str(row["session_id"]):
                    raise DurableStoreError(
                        StoreErrorCode.RUN_INDEX_CONFLICT,
                        "durable RunResumeIndex identity is inconsistent",
                    )
                if index.revision != int(row["revision"]):
                    raise DurableStoreError(
                        StoreErrorCode.RUN_INDEX_CONFLICT,
                        "durable RunResumeIndex revision is inconsistent",
                    )
                if run_index_digest(index) != str(row["payload_digest"]):
                    raise DurableStoreError(
                        StoreErrorCode.RUN_INDEX_CONFLICT,
                        "durable RunResumeIndex digest is inconsistent",
                    )
                return index
            return None

    @staticmethod
    def _revision_contract(row: sqlite3.Row) -> RevisionRecord:
        return _row_to_record(RevisionRecord, row)

    def prepare_operation(
        self,
        tenant_id: str,
        session_id: str,
        run_id: str,
        *,
        request_id: str,
        writer_id: str,
        fence_token: int,
        expected_revision: int,
        idempotency_key: str,
        operation_type: str,
        request_digest: str,
        expected_parent_digest: str,
        expected_effect_digest: str = "",
        external_reference: str = "",
        expected_store_generation: str | None = None,
    ) -> PreparedOperation:
        tenant_id = _require_text(tenant_id, "tenant_id")
        session_id = _require_text(session_id, "session_id")
        run_id = _require_text(run_id, "run_id")
        request_id = _require_text(request_id, "request_id")
        writer_id = _require_text(writer_id, "writer_id")
        idempotency_key = _require_text(idempotency_key, "idempotency_key")
        operation_type = _require_text(operation_type, "operation_type")
        request_digest = _require_text(request_digest, "request_digest")
        if fence_token <= 0 or expected_revision < 0:
            raise DurableStoreError(
                StoreErrorCode.INVALID_ARGUMENT,
                "expected_revision must be >= 0 and fence_token must be > 0",
            )
        self._check_generation(expected_store_generation)
        with self._write_transaction() as connection:
            row = self._fetch_head_tx(connection, tenant_id, run_id, session_id=session_id)
            existing = connection.execute(
                """
                SELECT tenant_id, session_id, run_id, operation_id,
                       idempotency_key, operation_type, request_digest,
                       expected_effect_digest, effect_state, fence_token,
                       external_reference,
                       result_json, result_digest, prepared_revision,
                       committed_revision, request_id, created_at, updated_at
                FROM idempotency_ledger
                WHERE tenant_id = ? AND run_id = ? AND idempotency_key = ?
                """,
                (tenant_id, run_id, idempotency_key),
            ).fetchone()
            if existing is not None:
                if (
                    str(existing["operation_type"]) != operation_type
                    or str(existing["request_digest"]) != request_digest
                    or str(existing["expected_effect_digest"]) != expected_effect_digest
                ):
                    raise DurableStoreError(
                        StoreErrorCode.IDEMPOTENCY_CONFLICT,
                        "idempotency key is bound to a different operation digest",
                    )
                return self._prepared_contract(
                    existing,
                    store_generation=self.store_generation,
                )

            validated = self._validate_write_head_tx(
                connection,
                tenant_id,
                session_id,
                run_id,
                writer_id=writer_id,
                fence_token=fence_token,
                expected_revision=expected_revision,
                expected_parent_digest=expected_parent_digest,
                expected_store_generation=expected_store_generation,
            )
            revision = int(validated["current_revision"]) + 1
            parent_digest = str(validated["current_digest"])
            operation_id = uuid.uuid4().hex
            now = _now()
            intent_payload = {
                "effect_state": "PREPARED",
                "expected_effect_digest": expected_effect_digest,
                "external_reference": external_reference,
                "idempotency_key": idempotency_key,
                "operation_id": operation_id,
                "operation_type": operation_type,
                "request_digest": request_digest,
            }
            payload_json = _canonical_json(intent_payload)
            payload_digest = _digest_text(payload_json)
            connection.execute(
                """
                INSERT INTO idempotency_ledger
                    (tenant_id, session_id, run_id, operation_id,
                     idempotency_key, operation_type, request_digest,
                     expected_effect_digest, effect_state, fence_token,
                     external_reference,
                    result_json, result_digest, prepared_revision,
                     committed_revision, request_id, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'PREPARED', ?, ?, 'null', ?, ?, NULL, ?, ?, ?)
                """,
                (
                    tenant_id,
                    session_id,
                    run_id,
                    operation_id,
                    idempotency_key,
                    operation_type,
                    request_digest,
                    expected_effect_digest,
                    fence_token,
                    external_reference,
                    _digest_text("null"),
                    revision,
                    request_id,
                    now,
                    now,
                ),
            )
            connection.execute(
                """
                INSERT INTO run_resume_revisions
                    (tenant_id, session_id, run_id, revision, parent_digest,
                     payload_json, payload_digest, request_id, writer_id,
                     fence_token, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tenant_id,
                    session_id,
                    run_id,
                    revision,
                    parent_digest,
                    payload_json,
                    payload_digest,
                    request_id,
                    writer_id,
                    fence_token,
                    now,
                ),
            )
            cursor = connection.execute(
                """
                UPDATE run_heads
                SET current_revision = ?, current_digest = ?,
                    current_writer_id = ?, request_id = ?, updated_at = ?
                WHERE tenant_id = ? AND run_id = ?
                  AND current_revision = ? AND current_fence_token = ?
                  AND current_writer_id = ?
                """,
                (
                    revision,
                    payload_digest,
                    writer_id,
                    request_id,
                    now,
                    tenant_id,
                    run_id,
                    expected_revision,
                    fence_token,
                    writer_id,
                ),
            )
            if cursor.rowcount != 1:
                raise DurableStoreError(
                    StoreErrorCode.REVISION_CONFLICT,
                    "Run head CAS did not update exactly one row",
                )
            return PreparedOperation(
                tenant_id=tenant_id,
                session_id=session_id,
                run_id=run_id,
                operation_id=operation_id,
                idempotency_key=idempotency_key,
                operation_type=operation_type,
                request_digest=request_digest,
                expected_effect_digest=expected_effect_digest,
                effect_state="PREPARED",
                external_reference=external_reference,
                result_json="null",
                result_digest=_digest_text("null"),
                prepared_revision=revision,
                committed_revision=None,
                request_id=request_id,
                fence_epoch=fence_token,
                run_revision=revision,
                store_generation=self.store_generation,
                created_at=now,
                updated_at=now,
            )

    def finalize_bundle(
        self,
        bundle: FinalizationBundle,
        *,
        failure_point: FinalizationFailurePoint | str | None = None,
    ) -> FinalizationResult:
        """Atomically commit one verified external result and its projections.

        Verification and all external I/O must happen before this method is
        called.  The method only performs synchronous SQLite work.  A
        committed idempotency record is returned without consulting the stale
        caller revision, which is what makes an after-commit response retry
        safe.
        """

        from agent.checkpoint.codec import checkpoint_digest, serialize_checkpoint
        from agent.run_resume.codec import run_index_digest, serialize_run_index

        point: FinalizationFailurePoint | None
        if failure_point is None or failure_point == "":
            point = None
        else:
            try:
                point = FinalizationFailurePoint(failure_point)
            except ValueError as exc:
                raise DurableStoreError(
                    StoreErrorCode.INVALID_ARGUMENT,
                    f"unknown finalization failure point: {failure_point}",
                ) from exc

        tenant_id = _require_text(bundle.tenant_id, "tenant_id")
        session_id = _require_text(bundle.session_id, "session_id")
        run_id = _require_text(bundle.run_id, "run_id")
        workflow_id = _require_text(bundle.workflow_id, "workflow_id")
        request_id = _require_text(bundle.request_id, "request_id")
        writer_id = _require_text(bundle.writer_id, "writer_id")
        idempotency_key = _require_text(bundle.idempotency_key, "idempotency_key")
        operation_type = _require_text(bundle.operation_type, "operation_type")
        request_digest = _require_text(bundle.request_digest, "request_digest")
        external_result_digest = _require_text(
            bundle.external_result_digest,
            "external_result_digest",
        )
        if bundle.fence_epoch <= 0 or bundle.expected_revision < 0:
            raise DurableStoreError(
                StoreErrorCode.INVALID_ARGUMENT,
                "fence_epoch must be > 0 and expected_revision must be >= 0",
            )

        with self._write_transaction() as connection:
            head = self._fetch_head_tx(
                connection,
                tenant_id,
                run_id,
                session_id=session_id,
            )
            intent = connection.execute(
                """
                SELECT tenant_id, session_id, run_id, operation_id,
                       idempotency_key, operation_type, request_digest,
                       expected_effect_digest, effect_state, fence_token,
                       external_reference, result_json, result_digest,
                       prepared_revision, committed_revision, request_id,
                       created_at, updated_at
                FROM idempotency_ledger
                WHERE tenant_id = ? AND run_id = ? AND idempotency_key = ?
                """,
                (tenant_id, run_id, idempotency_key),
            ).fetchone()
            if intent is None:
                raise DurableStoreError(
                    StoreErrorCode.PREPARED_INTENT_NOT_FOUND,
                    "finalization requires a durable Preparation intent",
                )
            if (
                str(intent["operation_type"]) != operation_type
                or str(intent["request_digest"]) != request_digest
            ):
                raise DurableStoreError(
                    StoreErrorCode.IDEMPOTENCY_CONFLICT,
                    "finalization request does not match the Preparation intent",
                )
            effect_state = str(intent["effect_state"])
            if effect_state == "COMMITTED":
                if str(intent["result_digest"]) != external_result_digest:
                    raise DurableStoreError(
                        StoreErrorCode.FINALIZATION_CONFLICT,
                        "same idempotency key has a different final result digest",
                    )
                return self._committed_result_from_intent(
                    intent,
                    store_generation=self.store_generation,
                )
            if effect_state not in {"PREPARED", "STARTED"}:
                raise DurableStoreError(
                    StoreErrorCode.EFFECT_STATE_CONFLICT,
                    f"intent effect state cannot be finalized: {effect_state}",
                )
            expected_effect_digest = str(intent["expected_effect_digest"])
            if expected_effect_digest and expected_effect_digest != external_result_digest:
                raise DurableStoreError(
                    StoreErrorCode.FINALIZATION_CONFLICT,
                    "external result digest differs from the prepared expectation",
                )

            self._validate_finalization_bundle(
                bundle,
                tenant_id=tenant_id,
                session_id=session_id,
                run_id=run_id,
                workflow_id=workflow_id,
                head=head,
            )
            validated = self._validate_write_head_tx(
                connection,
                tenant_id,
                session_id,
                run_id,
                writer_id=writer_id,
                fence_token=bundle.fence_epoch,
                expected_revision=bundle.expected_revision,
                expected_parent_digest=bundle.expected_parent_digest,
            )

            checkpoint = bundle.checkpoint
            index = bundle.next_run_index
            index_json = serialize_run_index(index)
            index_hash = run_index_digest(index)
            revision = int(validated["current_revision"]) + 1
            now = _now()
            for chain_checkpoint in bundle.checkpoint_chain:
                parent_checkpoint_id = self._validate_checkpoint_lineage_tx(
                    connection,
                    tenant_id,
                    run_id,
                    workflow_id,
                    chain_checkpoint,
                )
                connection.execute(
                    """
                    INSERT INTO checkpoints
                        (tenant_id, session_id, run_id, workflow_id, checkpoint_id,
                         sequence_number, parent_checkpoint_id, activation_attempt_id,
                         payload_json, payload_digest, request_id, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        tenant_id,
                        session_id,
                        run_id,
                        workflow_id,
                        chain_checkpoint.checkpoint_id,
                        chain_checkpoint.sequence_number,
                        parent_checkpoint_id,
                        chain_checkpoint.activation_attempt_id,
                        serialize_checkpoint(chain_checkpoint),
                        checkpoint_digest(chain_checkpoint),
                        request_id,
                        now,
                    ),
                )
            self._maybe_inject_finalization_failure(point, FinalizationFailurePoint.AFTER_CHECKPOINT_INSERT)

            checkpoint_hash = checkpoint_digest(checkpoint)

            for artifact in bundle.artifacts:
                existing_artifact = connection.execute(
                    """
                    SELECT digest, reference, artifact_type, producer_workflow_id,
                           producer_stage_id, producer_task_id, exists_flag, verified
                    FROM artifact_metadata
                    WHERE tenant_id = ? AND run_id = ? AND artifact_id = ?
                    """,
                    (tenant_id, run_id, artifact.artifact_id),
                ).fetchone()
                if existing_artifact is not None and (
                    str(existing_artifact["digest"]) != artifact.digest
                    or str(existing_artifact["reference"]) != artifact.reference
                ):
                    raise DurableStoreError(
                        StoreErrorCode.ARTIFACT_DIGEST_MISMATCH,
                        f"artifact already has a different digest/reference: {artifact.artifact_id}",
                    )
                if existing_artifact is None:
                    connection.execute(
                        """
                        INSERT INTO artifact_metadata
                            (tenant_id, session_id, run_id, artifact_id,
                             artifact_type, digest, reference, exists_flag, verified,
                             verification_evidence_digest, producer_workflow_id,
                             producer_stage_id, producer_task_id, created_revision,
                             last_updated_revision, request_id, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            tenant_id,
                            session_id,
                            run_id,
                            artifact.artifact_id,
                            artifact.artifact_type,
                            artifact.digest,
                            artifact.reference,
                            int(artifact.exists),
                            int(artifact.verified),
                            artifact.verification_evidence_digest,
                            artifact.producer_workflow_id,
                            artifact.producer_stage_id,
                            artifact.producer_task_id,
                            revision,
                            revision,
                            request_id,
                            now,
                        ),
                    )
                else:
                    connection.execute(
                        """
                        UPDATE artifact_metadata
                        SET artifact_type = ?, exists_flag = ?, verified = ?,
                            verification_evidence_digest = ?,
                            producer_workflow_id = ?, producer_stage_id = ?,
                            producer_task_id = ?, last_updated_revision = ?,
                            request_id = ?, updated_at = ?
                        WHERE tenant_id = ? AND run_id = ? AND artifact_id = ?
                        """,
                        (
                            artifact.artifact_type,
                            int(artifact.exists),
                            int(artifact.verified),
                            artifact.verification_evidence_digest,
                            artifact.producer_workflow_id,
                            artifact.producer_stage_id,
                            artifact.producer_task_id,
                            revision,
                            request_id,
                            now,
                            tenant_id,
                            run_id,
                            artifact.artifact_id,
                        ),
                    )
            self._maybe_inject_finalization_failure(point, FinalizationFailurePoint.AFTER_ARTIFACT_METADATA)

            result = FinalizationResult(
                tenant_id=tenant_id,
                session_id=session_id,
                run_id=run_id,
                workflow_id=workflow_id,
                idempotency_key=idempotency_key,
                operation_id=str(intent["operation_id"]),
                effect_state="COMMITTED",
                result_digest=external_result_digest,
                checkpoint_id=checkpoint.checkpoint_id,
                checkpoint_digest=checkpoint_hash,
                run_revision=revision,
                run_index_digest=index_hash,
                artifact_ids=tuple(artifact.artifact_id for artifact in bundle.artifacts),
                committed_at=now,
                store_generation=self.store_generation,
            )
            result_json = _canonical_json(result.to_dict())
            cursor = connection.execute(
                """
                UPDATE idempotency_ledger
                SET effect_state = 'COMMITTED', result_json = ?,
                    result_digest = ?, committed_revision = ?,
                    request_id = ?, updated_at = ?
                WHERE tenant_id = ? AND run_id = ? AND idempotency_key = ?
                  AND effect_state IN ('PREPARED', 'STARTED')
                """,
                (
                    result_json,
                    external_result_digest,
                    revision,
                    request_id,
                    now,
                    tenant_id,
                    run_id,
                    idempotency_key,
                ),
            )
            if cursor.rowcount != 1:
                raise DurableStoreError(
                    StoreErrorCode.EFFECT_STATE_CONFLICT,
                    "Preparation intent changed before finalization update",
                )
            self._maybe_inject_finalization_failure(point, FinalizationFailurePoint.AFTER_LEDGER_UPDATE)

            connection.execute(
                """
                INSERT INTO run_resume_revisions
                    (tenant_id, session_id, run_id, revision, parent_digest,
                     payload_json, payload_digest, request_id, writer_id,
                     fence_token, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tenant_id,
                    session_id,
                    run_id,
                    revision,
                    bundle.expected_parent_digest,
                    index_json,
                    index_hash,
                    request_id,
                    writer_id,
                    bundle.fence_epoch,
                    now,
                ),
            )
            self._maybe_inject_finalization_failure(point, FinalizationFailurePoint.AFTER_INDEX_INSERT)

            # Workflow finalization is not Run finalization.  Runtime still
            # owns the goal/effect gate and the user-visible RunOutput; the
            # Service writes the single terminal event after those checks.
            run_status = "RUNNING"
            cursor = connection.execute(
                """
                UPDATE run_heads
                SET current_revision = ?, current_digest = ?,
                    current_writer_id = ?, request_id = ?, run_status = ?,
                    updated_at = ?
                WHERE tenant_id = ? AND run_id = ?
                  AND current_revision = ? AND current_digest = ?
                  AND current_fence_token = ? AND current_writer_id = ?
                """,
                (
                    revision,
                    index_hash,
                    writer_id,
                    request_id,
                    run_status,
                    now,
                    tenant_id,
                    run_id,
                    bundle.expected_revision,
                    bundle.expected_parent_digest,
                    bundle.fence_epoch,
                    writer_id,
                ),
            )
            if cursor.rowcount != 1:
                raise DurableStoreError(
                    StoreErrorCode.REVISION_CONFLICT,
                    "finalization Run Head CAS did not update exactly one row",
                )
            checkpoint_payload = {
                "workflow_id": workflow_id,
                "checkpoint_id": checkpoint.checkpoint_id,
                "checkpoint_digest": checkpoint_hash,
                "artifact_ids": [artifact.artifact_id for artifact in bundle.artifacts],
                "verifier_status": bundle.verifier_status,
            }
            checkpoint_payload_json = _canonical_json(checkpoint_payload)
            self._append_event_tx(
                connection,
                tenant_id=tenant_id,
                session_id=session_id,
                run_id=run_id,
                event_id=(
                    f"checkpoint-committed:{run_id}:{workflow_id}:"
                    f"{checkpoint.checkpoint_id}"
                ),
                event_type_value="checkpoint_committed",
                timestamp=now,
                optional_ids={
                    "workflow_id": workflow_id,
                    "stage_id": checkpoint.active_stage_id or None,
                    "task_id": checkpoint.active_task_id or None,
                },
                payload_json=checkpoint_payload_json,
                payload_digest=_digest_text(checkpoint_payload_json),
                run_revision=revision,
            )
            workflow_summary = index.workflow(workflow_id)
            if workflow_summary is not None and workflow_summary.status.value == "COMPLETED":
                workflow_payload = {
                    "workflow_id": workflow_id,
                    "checkpoint_id": checkpoint.checkpoint_id,
                    "verifier_status": workflow_summary.verifier_status,
                }
                workflow_payload_json = _canonical_json(workflow_payload)
                self._append_event_tx(
                    connection,
                    tenant_id=tenant_id,
                    session_id=session_id,
                    run_id=run_id,
                    event_id=f"workflow-completed:{run_id}:{workflow_id}:{checkpoint.checkpoint_id}",
                    event_type_value="workflow_completed",
                    timestamp=now,
                    optional_ids={
                        "workflow_id": workflow_id,
                        "stage_id": checkpoint.active_stage_id or None,
                        "task_id": checkpoint.active_task_id or None,
                    },
                    payload_json=workflow_payload_json,
                    payload_digest=_digest_text(workflow_payload_json),
                    run_revision=revision,
                )
            self._maybe_inject_finalization_failure(point, FinalizationFailurePoint.BEFORE_COMMIT)
            return result

    def _validate_finalization_bundle(
        self,
        bundle: FinalizationBundle,
        *,
        tenant_id: str,
        session_id: str,
        run_id: str,
        workflow_id: str,
        head: sqlite3.Row,
    ) -> None:
        if str(head["run_status"]) in {"CANCELLING", "CANCELLED", "TIMED_OUT"}:
            raise DurableStoreError(
                StoreErrorCode.INTERRUPTION_PHASE_CONFLICT,
                "interrupted Run cannot accept a Workflow Finalization Bundle",
            )
        checkpoint = bundle.checkpoint
        index = bundle.next_run_index
        chain = bundle.checkpoint_chain
        if not chain or chain[-1] != checkpoint:
            raise DurableStoreError(
                StoreErrorCode.CHECKPOINT_LINEAGE_CONFLICT,
                "checkpoint_chain 必须以 final checkpoint 结束",
            )
        for chain_checkpoint in chain:
            if (
                chain_checkpoint.run_id != run_id
                or chain_checkpoint.workflow_id != workflow_id
            ):
                raise DurableStoreError(
                    StoreErrorCode.CHECKPOINT_LINEAGE_CONFLICT,
                    "checkpoint chain Run/Workflow identity does not match the Bundle",
                )
            if chain_checkpoint.session_id != session_id:
                raise DurableStoreError(
                    StoreErrorCode.IDENTITY_MISMATCH,
                    "checkpoint chain session identity does not match the Bundle",
                )
            if not chain_checkpoint.activation_attempt_id.strip():
                raise DurableStoreError(
                    StoreErrorCode.CHECKPOINT_LINEAGE_CONFLICT,
                    "checkpoint chain must identify an activation attempt",
                )
        if any(
            current.activation_attempt_id != chain[0].activation_attempt_id
            for current in chain
        ):
            raise DurableStoreError(
                StoreErrorCode.CHECKPOINT_LINEAGE_CONFLICT,
                "checkpoint chain cannot change activation attempt",
            )
        if checkpoint.run_id != run_id or checkpoint.workflow_id != workflow_id:
            raise DurableStoreError(
                StoreErrorCode.CHECKPOINT_LINEAGE_CONFLICT,
                "checkpoint Run/Workflow identity does not match the Bundle",
            )
        if checkpoint.session_id != session_id:
            raise DurableStoreError(
                StoreErrorCode.IDENTITY_MISMATCH,
                "checkpoint session identity does not match the Bundle",
            )
        if not checkpoint.activation_attempt_id.strip():
            raise DurableStoreError(
                StoreErrorCode.CHECKPOINT_LINEAGE_CONFLICT,
                "finalization checkpoint must identify an activation attempt",
            )
        if bundle.verifier_status.strip().upper() != "VERIFIED" or checkpoint.verifier_status.strip().upper() != "VERIFIED":
            raise DurableStoreError(
                StoreErrorCode.ARTIFACT_VERIFICATION_FAILED,
                "only VERIFIED external evidence can be finalized",
            )
        if len({artifact.artifact_id for artifact in bundle.artifacts}) != len(bundle.artifacts):
            raise DurableStoreError(
                StoreErrorCode.ARTIFACT_VERIFICATION_FAILED,
                "finalization artifact ids must be unique",
            )
        for artifact in bundle.artifacts:
            if artifact.producer_workflow_id != workflow_id:
                raise DurableStoreError(
                    StoreErrorCode.ARTIFACT_VERIFICATION_FAILED,
                    "artifact producer must be the finalized Workflow",
                )
            if not artifact.exists or not artifact.verified or not artifact.digest.strip():
                raise DurableStoreError(
                    StoreErrorCode.ARTIFACT_VERIFICATION_FAILED,
                    f"artifact is not verified: {artifact.artifact_id}",
                )
            if not artifact.verification_evidence_digest.strip():
                raise DurableStoreError(
                    StoreErrorCode.ARTIFACT_VERIFICATION_FAILED,
                    f"artifact evidence digest is missing: {artifact.artifact_id}",
                )
        checkpoint_artifacts = {item.artifact_id: item for item in checkpoint.artifacts}
        for artifact in bundle.artifacts:
            checkpoint_artifact = checkpoint_artifacts.get(artifact.artifact_id)
            if (
                checkpoint_artifact is None
                or checkpoint_artifact.digest != artifact.digest
                or checkpoint_artifact.reference != artifact.reference
                or not checkpoint_artifact.exists
            ):
                raise DurableStoreError(
                    StoreErrorCode.ARTIFACT_DIGEST_MISMATCH,
                    f"Checkpoint artifact differs from commit fact: {artifact.artifact_id}",
                )
        if index.run_id != run_id or index.session_id != session_id:
            raise DurableStoreError(
                StoreErrorCode.RUN_INDEX_CONFLICT,
                "RunResumeIndex identity does not match the Bundle",
            )
        if index.store_generation != self.store_generation:
            raise DurableStoreError(
                StoreErrorCode.STORE_GENERATION_MISMATCH,
                "RunResumeIndex belongs to another store generation",
            )
        if index.revision != bundle.expected_revision + 1:
            raise DurableStoreError(
                StoreErrorCode.RUN_INDEX_CONFLICT,
                "RunResumeIndex revision must be the next Run revision",
            )
        if index.parent_digest != bundle.expected_parent_digest:
            raise DurableStoreError(
                StoreErrorCode.RUN_INDEX_CONFLICT,
                "RunResumeIndex parent digest does not match the Run Head",
            )
        summary = index.workflow(workflow_id)
        if summary is None:
            raise DurableStoreError(
                StoreErrorCode.RUN_INDEX_CONFLICT,
                "finalized Workflow is absent from RunResumeIndex",
            )
        if checkpoint.workflow_version != summary.workflow_version:
            raise DurableStoreError(
                StoreErrorCode.CHECKPOINT_LINEAGE_CONFLICT,
                "checkpoint workflow version differs from RunResumeIndex",
            )
        if summary.activation_attempt_id != checkpoint.activation_attempt_id:
            raise DurableStoreError(
                StoreErrorCode.CHECKPOINT_LINEAGE_CONFLICT,
                "Checkpoint activation attempt differs from RunResumeIndex",
            )
        index_artifacts = {item.artifact_id: item for item in index.artifacts}
        for artifact in bundle.artifacts:
            projected = index_artifacts.get(artifact.artifact_id)
            if (
                projected is None
                or projected.digest != artifact.digest
                or projected.reference != artifact.reference
                or not projected.exists
                or not projected.verified
            ):
                raise DurableStoreError(
                    StoreErrorCode.RUN_INDEX_CONFLICT,
                    f"RunResumeIndex artifact projection differs: {artifact.artifact_id}",
                )
        terminal = summary.status.value == "COMPLETED" or workflow_id in index.completed_workflow_ids
        if terminal:
            if checkpoint.status.value != "COMPLETED":
                raise DurableStoreError(
                    StoreErrorCode.RUN_INDEX_CONFLICT,
                    "completed Workflow requires a COMPLETED checkpoint",
                )
            if index.active_workflow_id or index.active_checkpoint_id:
                raise DurableStoreError(
                    StoreErrorCode.RUN_INDEX_CONFLICT,
                    "completed Workflow cannot remain active in the next Run index",
                )
            if summary.checkpoint_id != checkpoint.checkpoint_id:
                raise DurableStoreError(
                    StoreErrorCode.RUN_INDEX_CONFLICT,
                    "completed Workflow must point at the finalized checkpoint",
                )
            if not bundle.artifacts:
                raise DurableStoreError(
                    StoreErrorCode.TERMINAL_OUTPUT_MISSING,
                    "completed Workflow requires at least one verified terminal artifact",
                )
        else:
            if index.active_workflow_id != workflow_id or index.active_checkpoint_id != checkpoint.checkpoint_id:
                raise DurableStoreError(
                    StoreErrorCode.RUN_INDEX_CONFLICT,
                    "active Run index must point to the finalized checkpoint",
                )
            if summary.checkpoint_id != checkpoint.checkpoint_id:
                raise DurableStoreError(
                    StoreErrorCode.RUN_INDEX_CONFLICT,
                    "active Workflow must point at the finalized checkpoint",
                )
            if checkpoint.status.value == "COMPLETED":
                raise DurableStoreError(
                    StoreErrorCode.RUN_INDEX_CONFLICT,
                    "a COMPLETED checkpoint must complete its Workflow projection",
                )
        if int(head["current_revision"]) != bundle.expected_revision or str(head["current_digest"]) != bundle.expected_parent_digest:
            raise DurableStoreError(
                StoreErrorCode.REVISION_CONFLICT,
                "finalization Bundle parent does not match the current Run Head",
            )

    @staticmethod
    def _validate_checkpoint_lineage_tx(
        connection: sqlite3.Connection,
        tenant_id: str,
        run_id: str,
        workflow_id: str,
        checkpoint: Any,
    ) -> str | None:
        latest = connection.execute(
            """
            SELECT checkpoint_id, sequence_number, activation_attempt_id
            FROM checkpoints
            WHERE tenant_id = ? AND run_id = ? AND workflow_id = ?
            ORDER BY sequence_number DESC
            LIMIT 1
            """,
            (tenant_id, run_id, workflow_id),
        ).fetchone()
        if latest is None:
            if checkpoint.sequence_number != 0 or checkpoint.parent_checkpoint_id is not None:
                raise DurableStoreError(
                    StoreErrorCode.CHECKPOINT_LINEAGE_CONFLICT,
                    "first checkpoint must have sequence=0 and no parent",
                )
            return None
        if str(latest["activation_attempt_id"]) != checkpoint.activation_attempt_id:
            raise DurableStoreError(
                StoreErrorCode.CHECKPOINT_LINEAGE_CONFLICT,
                "checkpoint activation attempt changed within one Workflow chain",
            )
        expected_sequence = int(latest["sequence_number"]) + 1
        if checkpoint.sequence_number != expected_sequence or checkpoint.parent_checkpoint_id != str(latest["checkpoint_id"]):
            raise DurableStoreError(
                StoreErrorCode.CHECKPOINT_LINEAGE_CONFLICT,
                "checkpoint sequence/parent does not extend the latest chain",
            )
        return str(latest["checkpoint_id"])

    @staticmethod
    def _maybe_inject_finalization_failure(
        requested: FinalizationFailurePoint | None,
        point: FinalizationFailurePoint,
    ) -> None:
        if requested is point:
            raise DurableStoreError(
                StoreErrorCode.FINALIZATION_INJECTED_FAILURE,
                f"deterministic failure injected at {point.value}",
            )

    @staticmethod
    def _committed_result_from_intent(
        row: sqlite3.Row,
        *,
        store_generation: str,
    ) -> FinalizationResult:
        try:
            payload = json.loads(str(row["result_json"]))
            if not isinstance(payload, dict):
                raise ValueError("finalization result must be an object")
            result = FinalizationResult.from_dict(payload, idempotent=True)
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise DurableStoreError(
                StoreErrorCode.FINALIZATION_CONFLICT,
                "committed finalization result is not recoverable JSON",
            ) from exc
        if result.result_digest != str(row["result_digest"]):
            raise DurableStoreError(
                StoreErrorCode.FINALIZATION_CONFLICT,
                "committed finalization result digest is inconsistent",
            )
        if result.store_generation != store_generation:
            raise DurableStoreError(
                StoreErrorCode.STORE_GENERATION_MISMATCH,
                "committed finalization belongs to another store generation",
            )
        return result

    def find_idempotency(
        self, tenant_id: str, idempotency_key: str
    ) -> PreparedOperation | None:
        """Request-scoped lookup — resolves a reserved operation by its
        idempotency key without knowing the run_id.  Admission uses this to
        reuse an already-admitted request's Run identity before any
        allocation or filesystem side effect."""
        tenant_id = _require_text(tenant_id, "tenant_id")
        idempotency_key = _require_text(idempotency_key, "idempotency_key")
        with self._lock:
            self._ensure_open()
            row = self._connection.execute(
                """
                SELECT tenant_id, session_id, run_id, operation_id,
                       idempotency_key, operation_type, request_digest,
                       expected_effect_digest, effect_state, fence_token,
                       external_reference,
                       result_json, result_digest, prepared_revision,
                       committed_revision, request_id, created_at, updated_at
                FROM idempotency_ledger
                WHERE tenant_id = ? AND idempotency_key = ?
                ORDER BY prepared_revision ASC
                LIMIT 1
                """,
                (tenant_id, idempotency_key),
            ).fetchone()
            if row is None:
                return None
            return self._prepared_contract(
                row, store_generation=self.store_generation
            )

    def get_idempotency(
        self,
        tenant_id: str,
        run_id: str,
        idempotency_key: str,
        *,
        session_id: str | None = None,
    ) -> PreparedOperation | None:
        tenant_id = _require_text(tenant_id, "tenant_id")
        run_id = _require_text(run_id, "run_id")
        idempotency_key = _require_text(idempotency_key, "idempotency_key")
        with self._lock:
            self._ensure_open()
            if session_id is not None:
                session_id = _require_text(session_id, "session_id")
            row = self._connection.execute(
                """
                SELECT tenant_id, session_id, run_id, operation_id,
                       idempotency_key, operation_type, request_digest,
                       expected_effect_digest, effect_state, fence_token,
                       external_reference,
                       result_json, result_digest, prepared_revision,
                       committed_revision, request_id, created_at, updated_at
                FROM idempotency_ledger
                WHERE tenant_id = ? AND run_id = ? AND idempotency_key = ?
                """,
                (tenant_id, run_id, idempotency_key),
            ).fetchone()
            if row is None:
                return None
            if session_id is not None and str(row["session_id"]) != session_id:
                raise DurableStoreError(
                    StoreErrorCode.IDENTITY_MISMATCH,
                    "session does not match the idempotency identity",
                )
            self._fetch_head_tx(
                self._connection,
                tenant_id,
                run_id,
                session_id=str(row["session_id"]),
            )
            return self._prepared_contract(
                row,
                store_generation=self.store_generation,
            )

    def read_run_snapshot(
        self,
        tenant_id: str,
        run_id: str,
        *,
        session_id: str | None = None,
    ) -> RunReadSnapshot:
        """Read Service projection inputs from one SQLite read transaction."""

        tenant_id = _require_text(tenant_id, "tenant_id")
        run_id = _require_text(run_id, "run_id")
        if session_id is not None:
            session_id = _require_text(session_id, "session_id")
        with self._lock:
            self._ensure_open()
            with self._connection:
                self._connection.execute("BEGIN")
                head = self._head_contract(
                    self._fetch_head_tx(
                        self._connection,
                        tenant_id,
                        run_id,
                        session_id=session_id,
                    )
                )
                index = self.get_run_index(
                    tenant_id,
                    run_id,
                    session_id=session_id,
                )
                intent_row = self._connection.execute(
                    """
                    SELECT tenant_id, session_id, run_id, operation_id,
                           idempotency_key, operation_type, request_digest,
                           expected_effect_digest, effect_state, fence_token,
                           external_reference, result_json, result_digest,
                           prepared_revision, committed_revision, request_id,
                           created_at, updated_at
                    FROM idempotency_ledger
                    WHERE tenant_id = ? AND run_id = ?
                      AND operation_type = 'service.start_run'
                    ORDER BY prepared_revision ASC
                    LIMIT 1
                    """,
                    (tenant_id, run_id),
                ).fetchone()
                start_intent = (
                    self._prepared_contract(
                        intent_row,
                        store_generation=self.store_generation,
                    )
                    if intent_row is not None
                    else None
                )
                terminal_row = self._connection.execute(
                    f"""
                    SELECT {self._event_columns()}
                    FROM run_events AS terminal
                    WHERE terminal.tenant_id = ? AND terminal.run_id = ?
                      AND terminal.sequence_number > COALESCE(
                          (SELECT MAX(resumed.sequence_number)
                           FROM run_events AS resumed
                           WHERE resumed.tenant_id = terminal.tenant_id
                             AND resumed.run_id = terminal.run_id
                             AND resumed.event_type = 'run_resumed'),
                          0
                      )
                      AND terminal.event_type IN (
                          'run_completed', 'run_failed', 'run_blocked',
                          'run_cancelled', 'run_timed_out'
                      )
                    ORDER BY terminal.sequence_number DESC
                    LIMIT 1
                    """,
                    (tenant_id, run_id),
                ).fetchone()
                terminal_event = (
                    self._event_contract(terminal_row)
                    if terminal_row is not None
                    else None
                )
                output_row = self._connection.execute(
                    """
                    SELECT tenant_id, session_id, run_id, revision, text,
                           evidence_ids_json, artifact_ids_json, created_at
                    FROM run_outputs
                    WHERE tenant_id = ? AND run_id = ?
                    ORDER BY revision DESC
                    LIMIT 1
                    """,
                    (tenant_id, run_id),
                ).fetchone()
                output = (
                    self._run_output_contract(output_row)
                    if output_row is not None
                    else None
                )
                artifact_rows = self._connection.execute(
                    """
                    SELECT artifact_id, artifact_type, digest, reference,
                           exists_flag, verified, verification_evidence_digest,
                           producer_workflow_id, producer_stage_id,
                           producer_task_id
                    FROM artifact_metadata
                    WHERE tenant_id = ? AND run_id = ?
                    ORDER BY created_revision ASC, artifact_id ASC
                    """,
                    (tenant_id, run_id),
                ).fetchall()
                artifacts = tuple(
                    ArtifactCommitFact(
                        artifact_id=str(row["artifact_id"]),
                        artifact_type=str(row["artifact_type"]),
                        reference=str(row["reference"]),
                        digest=str(row["digest"]),
                        producer_workflow_id=str(row["producer_workflow_id"]),
                        producer_stage_id=str(row["producer_stage_id"]),
                        exists=bool(row["exists_flag"]),
                        verified=bool(row["verified"]),
                        verification_evidence_digest=str(
                            row["verification_evidence_digest"]
                        ),
                        producer_task_id=str(row["producer_task_id"]),
                    )
                    for row in artifact_rows
                )
                origin_row = self._connection.execute(
                    "SELECT origin_planet FROM task_heads "
                    "WHERE tenant_id = ? AND task_id = ?",
                    (tenant_id, head.task_id),
                ).fetchone()
                return RunReadSnapshot(
                    head=head,
                    index=index,
                    start_intent=start_intent,
                    terminal_event=terminal_event,
                    output=output,
                    artifacts=artifacts,
                    origin_planet=(
                        str(origin_row["origin_planet"]) if origin_row else ""
                    ),
                )

    def read_session_summary(
        self, tenant_id: str, session_id: str
    ) -> dict[str, str] | None:
        """Return the durable cross-turn summary for one session."""
        with self._lock:
            self._ensure_open()
            row = self._connection.execute(
                "SELECT through_updated_at, through_run_id, summary "
                "FROM session_summaries WHERE tenant_id = ? AND session_id = ?",
                (tenant_id, session_id),
            ).fetchone()
            if row is None:
                return None
            return {
                "through_updated_at": str(row["through_updated_at"]),
                "through_run_id": str(row["through_run_id"]),
                "summary": str(row["summary"]),
            }

    def write_session_summary(
        self,
        tenant_id: str,
        session_id: str,
        *,
        through_updated_at: str,
        through_run_id: str,
        summary: str,
    ) -> None:
        """Persist one session summary covering runs up to the cutoff."""
        with self._lock:
            self._ensure_open()
            self._connection.execute(
                "INSERT INTO session_summaries "
                "(tenant_id, session_id, through_updated_at, through_run_id, "
                " summary, created_at) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (tenant_id, session_id) DO UPDATE SET "
                "through_updated_at = excluded.through_updated_at, "
                "through_run_id = excluded.through_run_id, "
                "summary = excluded.summary, "
                "created_at = excluded.created_at",
                (
                    tenant_id,
                    session_id,
                    through_updated_at,
                    through_run_id,
                    summary,
                    _now(),
                ),
            )
            self._connection.commit()

    def recent_terminal_run_ids(
        self,
        tenant_id: str,
        session_id: str,
        *,
        exclude_run_id: str,
        limit: int = 50,
        after_updated_at: str | None = None,
        after_run_id: str | None = None,
        before: tuple[str, str] | None = None,
    ) -> tuple[str, ...]:
        """Bounded conversation read, strictly inside the owning session."""
        cutoff = ""
        params: list[object] = [tenant_id, session_id, exclude_run_id]
        if after_updated_at and after_run_id:
            cutoff = (
                "AND (updated_at > ? OR (updated_at = ? AND run_id > ?)) "
            )
            params.extend([after_updated_at, after_updated_at, after_run_id])
        if before:
            cutoff += "AND (updated_at, run_id) < (?, ?) "
            params.extend(before)
        params.append(limit)
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                "SELECT run_id FROM run_heads WHERE tenant_id = ? AND session_id = ? "
                "AND run_id <> ? "
                + cutoff
                + "AND run_status IN "
                "('COMPLETED', 'FAILED_TERMINAL', 'BLOCKED', 'CANCELLED', 'TIMED_OUT') "
                "ORDER BY updated_at DESC, run_id DESC LIMIT ?",
                tuple(params),
            ).fetchall()
            return tuple(str(row["run_id"]) for row in reversed(rows))

    def latest_run_id(
        self,
        tenant_id: str,
        session_id: str,
        *,
        exclude_run_id: str | None = None,
    ) -> str | None:
        """Return the latest logical Run in one tenant/session scope."""

        tenant_id = _require_text(tenant_id, "tenant_id")
        session_id = _require_text(session_id, "session_id")
        with self._lock:
            self._ensure_open()
            query = (
                "SELECT run_id FROM run_heads "
                "WHERE tenant_id = ? AND session_id = ?"
            )
            params: list[Any] = [tenant_id, session_id]
            if exclude_run_id:
                query += " AND run_id <> ?"
                params.append(str(exclude_run_id))
            query += " ORDER BY updated_at DESC, run_id DESC LIMIT 1"
            row = self._connection.execute(query, tuple(params)).fetchone()
            return None if row is None else str(row["run_id"])

    @staticmethod
    def _run_output_contract(row: sqlite3.Row) -> RunOutputRecord:
        try:
            evidence = json.loads(str(row["evidence_ids_json"]))
            artifacts = json.loads(str(row["artifact_ids_json"]))
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise DurableStoreError(
                StoreErrorCode.SCHEMA_INCOMPATIBLE,
                "durable RunOutput identifiers are invalid",
            ) from exc
        if not isinstance(evidence, list) or not isinstance(artifacts, list):
            raise DurableStoreError(
                StoreErrorCode.SCHEMA_INCOMPATIBLE,
                "durable RunOutput identifiers must be JSON arrays",
            )
        return RunOutputRecord(
            tenant_id=str(row["tenant_id"]),
            session_id=str(row["session_id"]),
            run_id=str(row["run_id"]),
            revision=int(row["revision"]),
            text=str(row["text"]),
            evidence_ids=tuple(str(item) for item in evidence),
            artifact_ids=tuple(str(item) for item in artifacts),
            created_at=str(row["created_at"]),
        )

    @staticmethod
    def _insert_artifact_facts_tx(
        connection: sqlite3.Connection,
        *,
        tenant_id: str,
        session_id: str,
        run_id: str,
        revision: int,
        request_id: str,
        artifacts: Sequence[ArtifactCommitFact],
    ) -> None:
        for artifact in artifacts:
            if not isinstance(artifact, ArtifactCommitFact):
                raise DurableStoreError(
                    StoreErrorCode.INVALID_ARGUMENT,
                    "transition artifacts must be ArtifactCommitFact values",
                )
            existing = connection.execute(
                """
                SELECT digest, reference
                FROM artifact_metadata
                WHERE tenant_id = ? AND run_id = ? AND artifact_id = ?
                """,
                (tenant_id, run_id, artifact.artifact_id),
            ).fetchone()
            if existing is not None and (
                str(existing["digest"]) != artifact.digest
                or str(existing["reference"]) != artifact.reference
            ):
                raise DurableStoreError(
                    StoreErrorCode.ARTIFACT_DIGEST_MISMATCH,
                    f"artifact already has a different digest/reference: {artifact.artifact_id}",
                )
            if existing is None:
                connection.execute(
                    """
                    INSERT INTO artifact_metadata
                        (tenant_id, session_id, run_id, artifact_id,
                         artifact_type, digest, reference, exists_flag, verified,
                         verification_evidence_digest, producer_workflow_id,
                         producer_stage_id, producer_task_id, created_revision,
                         last_updated_revision, request_id, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        tenant_id,
                        session_id,
                        run_id,
                        artifact.artifact_id,
                        artifact.artifact_type,
                        artifact.digest,
                        artifact.reference,
                        int(artifact.exists),
                        int(artifact.verified),
                        artifact.verification_evidence_digest,
                        artifact.producer_workflow_id,
                        artifact.producer_stage_id,
                        artifact.producer_task_id,
                        revision,
                        revision,
                        request_id,
                        _now(),
                    ),
                )
            else:
                connection.execute(
                    """
                    UPDATE artifact_metadata
                    SET artifact_type = ?, exists_flag = ?, verified = ?,
                        verification_evidence_digest = ?, producer_workflow_id = ?,
                        producer_stage_id = ?, producer_task_id = ?,
                        last_updated_revision = ?, request_id = ?, updated_at = ?
                    WHERE tenant_id = ? AND run_id = ? AND artifact_id = ?
                    """,
                    (
                        artifact.artifact_type,
                        int(artifact.exists),
                        int(artifact.verified),
                        artifact.verification_evidence_digest,
                        artifact.producer_workflow_id,
                        artifact.producer_stage_id,
                        artifact.producer_task_id,
                        revision,
                        request_id,
                        _now(),
                        tenant_id,
                        run_id,
                        artifact.artifact_id,
                    ),
                )

    @staticmethod
    def _insert_run_output_tx(
        connection: sqlite3.Connection,
        *,
        tenant_id: str,
        session_id: str,
        run_id: str,
        revision: int,
        output: Mapping[str, Any],
    ) -> None:
        if not isinstance(output, Mapping):
            raise DurableStoreError(
                StoreErrorCode.INVALID_ARGUMENT,
                "RunOutput must be a JSON object",
            )
        text = str(output.get("text", ""))
        if not text.strip():
            return
        evidence = output.get("evidence_ids", ())
        artifacts = output.get("artifact_ids", ())
        if isinstance(evidence, str) or not isinstance(evidence, (list, tuple, set)):
            raise DurableStoreError(
                StoreErrorCode.INVALID_ARGUMENT,
                "RunOutput evidence_ids must be a string sequence",
            )
        if isinstance(artifacts, str) or not isinstance(artifacts, (list, tuple, set)):
            raise DurableStoreError(
                StoreErrorCode.INVALID_ARGUMENT,
                "RunOutput artifact_ids must be a string sequence",
            )
        now = str(output.get("created_at", "") or _now())
        connection.execute(
            """
            INSERT OR REPLACE INTO run_outputs
                (tenant_id, session_id, run_id, revision, text,
                 evidence_ids_json, artifact_ids_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                tenant_id,
                session_id,
                run_id,
                int(revision),
                text,
                _canonical_json([str(item) for item in evidence]),
                _canonical_json([str(item) for item in artifacts]),
                now,
            ),
        )

    @staticmethod
    def _event_contract(row: sqlite3.Row) -> DurableEventRecord:
        return DurableEventRecord(
            event_id=str(row["event_id"]),
            sequence_number=int(row["sequence_number"]),
            tenant_id=str(row["tenant_id"]),
            session_id=str(row["session_id"]),
            run_id=str(row["run_id"]),
            workflow_id=(
                None if row["workflow_id"] is None else str(row["workflow_id"])
            ),
            stage_id=None if row["stage_id"] is None else str(row["stage_id"]),
            task_id=None if row["task_id"] is None else str(row["task_id"]),
            event_type=str(row["event_type"]),
            timestamp=str(row["timestamp"]),
            payload_json=str(row["payload_json"]),
            payload_digest=str(row["payload_digest"]),
            run_revision=int(row["run_revision"]),
        )

    @staticmethod
    def _event_columns() -> str:
        return (
            "tenant_id, session_id, run_id, sequence_number, event_id, "
            "event_type, workflow_id, stage_id, task_id, timestamp, "
            "payload_json, payload_digest, run_revision, created_at"
        )

    def _append_event_tx(
        self,
        connection: sqlite3.Connection,
        *,
        tenant_id: str,
        session_id: str,
        run_id: str,
        event_id: str,
        event_type_value: str,
        timestamp: str,
        optional_ids: Mapping[str, str | None],
        payload_json: str,
        payload_digest: str,
        run_revision: int,
    ) -> DurableEventRecord:
        """Append an event inside an already-open writer transaction."""

        self._fetch_head_tx(
            connection,
            tenant_id,
            run_id,
            session_id=session_id,
        )
        existing = connection.execute(
            f"SELECT {self._event_columns()} FROM run_events "
            "WHERE tenant_id = ? AND run_id = ? AND event_id = ?",
            (tenant_id, run_id, event_id),
        ).fetchone()
        if existing is not None:
            same_identity = (
                str(existing["session_id"]) == session_id
                and str(existing["event_type"]) == event_type_value
                and existing["workflow_id"] == optional_ids["workflow_id"]
                and existing["stage_id"] == optional_ids["stage_id"]
                and existing["task_id"] == optional_ids["task_id"]
                and str(existing["timestamp"]) == timestamp
                and str(existing["payload_digest"]) == payload_digest
                and int(existing["run_revision"]) == run_revision
            )
            if not same_identity:
                raise DurableStoreError(
                    StoreErrorCode.IDEMPOTENCY_CONFLICT,
                    "event_id is bound to a different event payload",
                )
            return self._event_contract(existing)

        latest = connection.execute(
            "SELECT event_type FROM run_events "
            "WHERE tenant_id = ? AND run_id = ? "
            "ORDER BY sequence_number DESC LIMIT 1",
            (tenant_id, run_id),
        ).fetchone()
        if latest is not None and str(latest["event_type"]) in {
            "run_completed",
            "run_failed",
            "run_blocked",
            "run_cancelled",
            "run_timed_out",
        } and not (
            str(latest["event_type"]) == "run_blocked"
            and event_type_value == "run_resumed"
        ):
            raise DurableStoreError(
                StoreErrorCode.INVALID_ARGUMENT,
                "a terminal Run event cannot be followed by another event unless a blocked Run resumes",
            )

        now = _now()
        connection.execute(
            """
            INSERT OR IGNORE INTO run_event_heads
                (tenant_id, session_id, run_id, latest_sequence,
                 retained_from_sequence, updated_at)
            VALUES (?, ?, ?, 0, 0, ?)
            """,
            (tenant_id, session_id, run_id, now),
        )
        event_head = connection.execute(
            """
            SELECT latest_sequence
            FROM run_event_heads
            WHERE tenant_id = ? AND run_id = ?
            """,
            (tenant_id, run_id),
        ).fetchone()
        if event_head is None:
            raise DurableStoreError(
                StoreErrorCode.INVALID_ARGUMENT,
                "event head could not be initialized",
            )
        sequence = int(event_head["latest_sequence"]) + 1
        connection.execute(
            """
            INSERT INTO run_events
                (tenant_id, session_id, run_id, sequence_number, event_id,
                 event_type, workflow_id, stage_id, task_id, timestamp,
                 payload_json, payload_digest, run_revision, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                tenant_id,
                session_id,
                run_id,
                sequence,
                event_id,
                event_type_value,
                optional_ids["workflow_id"],
                optional_ids["stage_id"],
                optional_ids["task_id"],
                timestamp,
                payload_json,
                payload_digest,
                run_revision,
                now,
            ),
        )
        cursor = connection.execute(
            """
            UPDATE run_event_heads
            SET latest_sequence = ?, updated_at = ?
            WHERE tenant_id = ? AND run_id = ?
              AND latest_sequence = ?
            """,
            (sequence, now, tenant_id, run_id, sequence - 1),
        )
        if cursor.rowcount != 1:
            raise DurableStoreError(
                StoreErrorCode.REVISION_CONFLICT,
                "event head CAS did not update exactly one row",
            )
        row = connection.execute(
            f"SELECT {self._event_columns()} FROM run_events "
            "WHERE tenant_id = ? AND run_id = ? AND sequence_number = ?",
            (tenant_id, run_id, sequence),
        ).fetchone()
        if row is None:
            raise DurableStoreError(
                StoreErrorCode.INVALID_ARGUMENT,
                "newly appended event could not be reloaded",
            )
        return self._event_contract(row)

    def append_event(
        self,
        tenant_id: str,
        session_id: str,
        run_id: str,
        *,
        event_id: str,
        event_type: str,
        timestamp: str,
        payload: Mapping[str, Any],
        workflow_id: str | None = None,
        stage_id: str | None = None,
        task_id: str | None = None,
        run_revision: int = 0,
        expected_store_generation: str | None = None,
    ) -> DurableEventRecord:
        """Append one event with per-Run sequence and event-id idempotency.

        Sequence allocation and the event insert occur inside the same short
        ``BEGIN IMMEDIATE`` transaction.  No caller-provided sequence is
        accepted, so concurrent connections cannot race on ``MAX + 1``.
        """

        tenant_id = _require_text(tenant_id, "tenant_id")
        session_id = _require_text(session_id, "session_id")
        run_id = _require_text(run_id, "run_id")
        event_id = _require_text(event_id, "event_id")
        event_type_value = getattr(event_type, "value", event_type)
        event_type_value = _require_text(str(event_type_value), "event_type")
        timestamp = _require_text(timestamp, "timestamp")
        if isinstance(run_revision, bool) or run_revision < 0:
            raise DurableStoreError(
                StoreErrorCode.INVALID_ARGUMENT,
                "run_revision must be a non-negative integer",
            )
        if not isinstance(payload, Mapping):
            raise DurableStoreError(
                StoreErrorCode.INVALID_ARGUMENT,
                "event payload must be a JSON object",
            )
        optional_ids = {
            "workflow_id": None if workflow_id is None else _require_text(workflow_id, "workflow_id"),
            "stage_id": None if stage_id is None else _require_text(stage_id, "stage_id"),
            "task_id": None if task_id is None else _require_text(task_id, "task_id"),
        }
        payload_json = _canonical_json(payload)
        payload_digest = _digest_text(payload_json)
        self._check_generation(expected_store_generation)

        with self._write_transaction() as connection:
            return self._append_event_tx(
                connection,
                tenant_id=tenant_id,
                session_id=session_id,
                run_id=run_id,
                event_id=event_id,
                event_type_value=event_type_value,
                timestamp=timestamp,
                optional_ids=optional_ids,
                payload_json=payload_json,
                payload_digest=payload_digest,
                run_revision=run_revision,
            )

    def transition_run_with_event(
        self,
        tenant_id: str,
        session_id: str,
        run_id: str,
        *,
        run_status: str,
        event_id: str,
        event_type: str,
        timestamp: str,
        payload: Mapping[str, Any],
        writer_id: str,
        fence_token: int,
        request_id: str,
        expected_status: str | None = None,
        expected_store_generation: str | None = None,
        run_output: Mapping[str, Any] | None = None,
        artifacts: Sequence[ArtifactCommitFact] | None = None,
        work_item_verification: tuple[str, WorkItemVerificationRecord] | None = None,
        adopt_work_item: bool = False,
    ) -> RunHead:
        """Commit a Run status change and its state event atomically."""

        tenant_id = _require_text(tenant_id, "tenant_id")
        session_id = _require_text(session_id, "session_id")
        run_id = _require_text(run_id, "run_id")
        run_status = _require_text(run_status, "run_status")
        event_id = _require_text(event_id, "event_id")
        event_type_value = _require_text(
            str(getattr(event_type, "value", event_type)),
            "event_type",
        )
        timestamp = _require_text(timestamp, "timestamp")
        writer_id = _require_text(writer_id, "writer_id")
        request_id = _require_text(request_id, "request_id")
        if fence_token <= 0:
            raise DurableStoreError(
                StoreErrorCode.INVALID_ARGUMENT,
                "fence_token must be positive",
            )
        if not isinstance(payload, Mapping):
            raise DurableStoreError(
                StoreErrorCode.INVALID_ARGUMENT,
                "event payload must be a JSON object",
            )
        payload_json = _canonical_json(payload)
        payload_digest = _digest_text(payload_json)
        self._check_generation(expected_store_generation)

        with self._write_transaction() as connection:
            row = self._fetch_head_tx(
                connection,
                tenant_id,
                run_id,
                session_id=session_id,
            )
            if (
                str(row["current_writer_id"]) != writer_id
                or int(row["current_fence_token"]) != fence_token
            ):
                raise DurableStoreError(
                    StoreErrorCode.STALE_WRITER,
                    "only the current fence owner may transition the Run",
                )
            current_status = str(row["run_status"])
            if current_status in _TERMINAL_RUN_STATUSES and run_status != current_status:
                raise DurableStoreError(
                    StoreErrorCode.REVISION_CONFLICT,
                    "a terminal Run cannot transition back to an active state",
                )
            if run_status not in _ALLOWED_RUN_TRANSITIONS.get(current_status, frozenset()):
                raise DurableStoreError(
                    StoreErrorCode.REVISION_CONFLICT,
                    "Run lifecycle transition is not allowed",
                )
            if event_type_value not in _EXPECTED_EVENT_FOR_STATUS.get(run_status, frozenset()):
                raise DurableStoreError(
                    StoreErrorCode.INVALID_ARGUMENT,
                    "Run status and state event type do not match",
                )
            if expected_status is not None and str(row["run_status"]) != expected_status:
                raise DurableStoreError(
                    StoreErrorCode.REVISION_CONFLICT,
                    "Run status changed before the requested transition",
                )
            if work_item_verification is not None:
                task_id, receipt = work_item_verification
                verified_status = "COMPLETED" if receipt.exit_code == 0 else "FAILED_TERMINAL"
                if run_status != verified_status:
                    raise DurableStoreError(
                        StoreErrorCode.INVALID_ARGUMENT, "work item verification and Run outcome differ",
                    )
                self._insert_work_item_verification_tx(connection, tenant_id, task_id, row, receipt)
                if adopt_work_item and receipt.exit_code == 0:
                    connection.execute(
                        """INSERT OR IGNORE INTO work_item_result_reviews (tenant_id, run_id)
                           VALUES (?, ?)""",
                        (tenant_id, receipt.run_id),
                    )
                    connection.execute(
                        """UPDATE work_items SET adopted_verification_run_id = ?, working_commit = '', updated_at = ?
                           WHERE tenant_id = ? AND task_id = ?""",
                        (receipt.run_id, _now(), tenant_id, task_id),
                    )
            if run_output is not None:
                self._insert_run_output_tx(
                    connection,
                    tenant_id=tenant_id,
                    session_id=session_id,
                    run_id=run_id,
                    revision=int(row["current_revision"]),
                    output=run_output,
                )
            self._insert_artifact_facts_tx(
                connection,
                tenant_id=tenant_id,
                session_id=session_id,
                run_id=run_id,
                revision=int(row["current_revision"]),
                request_id=request_id,
                artifacts=artifacts or (),
            )
            self._append_event_tx(
                connection,
                tenant_id=tenant_id,
                session_id=session_id,
                run_id=run_id,
                event_id=event_id,
                event_type_value=event_type_value,
                timestamp=timestamp,
                optional_ids={
                    "workflow_id": None,
                    "stage_id": None,
                    "task_id": None,
                },
                payload_json=payload_json,
                payload_digest=payload_digest,
                run_revision=int(row["current_revision"]),
            )
            now = _now()
            cursor = connection.execute(
                """
                UPDATE run_heads
                SET run_status = ?, request_id = ?, updated_at = ?
                WHERE tenant_id = ? AND run_id = ?
                  AND current_revision = ?
                  AND current_writer_id = ? AND current_fence_token = ?
                """,
                (
                    run_status,
                    request_id,
                    now,
                    tenant_id,
                    run_id,
                    int(row["current_revision"]),
                    writer_id,
                    fence_token,
                ),
            )
            if cursor.rowcount != 1:
                raise DurableStoreError(
                    StoreErrorCode.REVISION_CONFLICT,
                    "Run status CAS did not update exactly one row",
                )
            if run_status in {
                "COMPLETED",
                "FAILED_TERMINAL",
                "BLOCKED",
                "CANCELLED",
                "TIMED_OUT",
            }:
                connection.execute(
                    """
                    DELETE FROM run_worker_leases
                    WHERE tenant_id = ? AND session_id = ? AND run_id = ?
                      AND writer_id = ? AND fence_token = ?
                    """,
                    (tenant_id, session_id, run_id, writer_id, fence_token),
                )
            return self._head_contract(
                self._fetch_head_tx(
                    connection,
                    tenant_id,
                    run_id,
                    session_id=session_id,
                )
            )

    def get_event_head(
        self,
        tenant_id: str,
        run_id: str,
        *,
        session_id: str | None = None,
    ) -> DurableEventHead:
        """Read cursor and terminal metadata from one SQLite snapshot."""

        tenant_id = _require_text(tenant_id, "tenant_id")
        run_id = _require_text(run_id, "run_id")
        if session_id is not None:
            session_id = _require_text(session_id, "session_id")
        with self._lock:
            self._ensure_open()
            with self._connection:
                self._connection.execute("BEGIN")
                head = self._fetch_head_tx(
                    self._connection,
                    tenant_id,
                    run_id,
                    session_id=session_id,
                )
                row = self._connection.execute(
                    """
                    SELECT latest_sequence, retained_from_sequence
                    FROM run_event_heads
                    WHERE tenant_id = ? AND run_id = ?
                    """,
                    (tenant_id, run_id),
                ).fetchone()
                latest_sequence = int(row["latest_sequence"]) if row is not None else 0
                retained_from_sequence = int(row["retained_from_sequence"]) if row is not None else 0
                terminal = self._connection.execute(
                    """
                    SELECT terminal.sequence_number
                    FROM run_events AS terminal
                    WHERE terminal.tenant_id = ? AND terminal.run_id = ?
                      AND terminal.sequence_number > COALESCE(
                          (SELECT MAX(resumed.sequence_number)
                           FROM run_events AS resumed
                           WHERE resumed.tenant_id = terminal.tenant_id
                             AND resumed.run_id = terminal.run_id
                             AND resumed.event_type = 'run_resumed'),
                          0
                      )
                      AND terminal.event_type IN (
                          'run_completed', 'run_failed', 'run_blocked',
                          'run_cancelled', 'run_timed_out'
                      )
                    ORDER BY terminal.sequence_number DESC
                    LIMIT 1
                    """,
                    (tenant_id, run_id),
                ).fetchone()
                return DurableEventHead(
                    tenant_id=tenant_id,
                    session_id=str(head["session_id"]),
                    run_id=run_id,
                    latest_sequence=latest_sequence,
                    retained_from_sequence=retained_from_sequence,
                    terminal_sequence=(
                        None if terminal is None else int(terminal["sequence_number"])
                    ),
                )

    def read_events(
        self,
        tenant_id: str,
        run_id: str,
        *,
        session_id: str,
        after_sequence: int = 0,
        limit: int | None = None,
    ) -> tuple[DurableEventRecord, ...]:
        """Read events using an exclusive, per-Run cursor."""

        tenant_id = _require_text(tenant_id, "tenant_id")
        session_id = _require_text(session_id, "session_id")
        run_id = _require_text(run_id, "run_id")
        if isinstance(after_sequence, bool) or after_sequence < 0:
            raise DurableStoreError(
                StoreErrorCode.INVALID_ARGUMENT,
                "after_sequence must be a non-negative integer",
            )
        if limit is not None and (isinstance(limit, bool) or limit < 1):
            raise DurableStoreError(
                StoreErrorCode.INVALID_ARGUMENT,
                "limit must be a positive integer",
            )
        with self._lock:
            self._ensure_open()
            with self._connection:
                self._connection.execute("BEGIN")
                self._fetch_head_tx(
                    self._connection,
                    tenant_id,
                    run_id,
                    session_id=session_id,
                )
                event_head = self._connection.execute(
                    """
                    SELECT latest_sequence, retained_from_sequence
                    FROM run_event_heads
                    WHERE tenant_id = ? AND run_id = ?
                    """,
                    (tenant_id, run_id),
                ).fetchone()
                latest_sequence = int(event_head["latest_sequence"]) if event_head is not None else 0
                retained_from_sequence = int(event_head["retained_from_sequence"]) if event_head is not None else 0
                if after_sequence < retained_from_sequence:
                    raise DurableStoreError(
                        StoreErrorCode.EVENT_CURSOR_EXPIRED,
                        "event cursor is older than the retained event floor",
                    )
                if after_sequence > latest_sequence:
                    rows: list[sqlite3.Row] = []
                else:
                    limit_sql = "" if limit is None else " LIMIT ?"
                    params: tuple[Any, ...]
                    if limit is None:
                        params = (tenant_id, run_id, after_sequence)
                    else:
                        params = (tenant_id, run_id, after_sequence, limit)
                    rows = list(
                        self._connection.execute(
                            f"SELECT {self._event_columns()} FROM run_events "
                            "WHERE tenant_id = ? AND run_id = ? "
                            "AND sequence_number > ? "
                            "ORDER BY sequence_number ASC" + limit_sql,
                            params,
                        ).fetchall()
                    )
                return tuple(self._event_contract(row) for row in rows)

    def set_event_retention_floor(
        self,
        tenant_id: str,
        session_id: str,
        run_id: str,
        retained_from_sequence: int,
    ) -> None:
        """Set a test/maintenance cursor floor without deleting event rows."""

        tenant_id = _require_text(tenant_id, "tenant_id")
        session_id = _require_text(session_id, "session_id")
        run_id = _require_text(run_id, "run_id")
        if isinstance(retained_from_sequence, bool) or retained_from_sequence < 0:
            raise DurableStoreError(
                StoreErrorCode.INVALID_ARGUMENT,
                "retained_from_sequence must be non-negative",
            )
        with self._write_transaction() as connection:
            self._fetch_head_tx(connection, tenant_id, run_id, session_id=session_id)
            row = connection.execute(
                """
                SELECT latest_sequence, retained_from_sequence
                FROM run_event_heads
                WHERE tenant_id = ? AND run_id = ?
                """,
                (tenant_id, run_id),
            ).fetchone()
            latest_sequence = int(row["latest_sequence"]) if row is not None else 0
            previous_floor = int(row["retained_from_sequence"]) if row is not None else 0
            if retained_from_sequence > latest_sequence or retained_from_sequence < previous_floor:
                raise DurableStoreError(
                    StoreErrorCode.INVALID_ARGUMENT,
                    "retention floor must be monotonic and not exceed latest sequence",
                )
            now = _now()
            connection.execute(
                """
                INSERT INTO run_event_heads
                    (tenant_id, session_id, run_id, latest_sequence,
                     retained_from_sequence, updated_at)
                VALUES (?, ?, ?, 0, ?, ?)
                ON CONFLICT (tenant_id, run_id) DO UPDATE SET
                    retained_from_sequence = excluded.retained_from_sequence,
                    updated_at = excluded.updated_at
                """,
                (tenant_id, session_id, run_id, retained_from_sequence, now),
            )

    @staticmethod
    def _prepared_contract(
        row: sqlite3.Row,
        *,
        store_generation: str,
    ) -> PreparedOperation:
        committed = row["committed_revision"]
        prepared_revision = int(row["prepared_revision"])
        return PreparedOperation(
            tenant_id=str(row["tenant_id"]),
            session_id=str(row["session_id"]),
            run_id=str(row["run_id"]),
            operation_id=str(row["operation_id"]),
            idempotency_key=str(row["idempotency_key"]),
            operation_type=str(row["operation_type"]),
            request_digest=str(row["request_digest"]),
            expected_effect_digest=str(row["expected_effect_digest"]),
            effect_state=str(row["effect_state"]),
            external_reference=str(row["external_reference"]),
            result_json=str(row["result_json"]),
            result_digest=str(row["result_digest"]),
            prepared_revision=prepared_revision,
            committed_revision=int(committed) if committed is not None else None,
            request_id=str(row["request_id"]),
            fence_epoch=int(row["fence_token"]),
            run_revision=int(committed) if committed is not None else prepared_revision,
            store_generation=store_generation,
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )


__all__ = [
    "DEFAULT_BUSY_TIMEOUT_MS",
    "DEFAULT_WAL_AUTOCHECKPOINT",
    "SCHEMA_VERSION",
    "SqliteRuntimeStore",
]
