"""Long-Term Memory (Layer 3) — 语义摘要存储 + 用户事实固化。

存储经 LLM 压缩后的对话摘要到 ChromaDB。
用户偏好事实存储到 SQLite。
"""
import sqlite3
import hashlib
from pathlib import Path
from typing import Any, Optional

from langchain_chroma import Chroma
from langchain_core.documents import Document

# === Storage ===
DATA_DIR = Path(__file__).parent.parent.parent / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

# ChromaDB for semantic summaries
CHROMA_PATH = DATA_DIR / "long_term_memory"
CHROMA_PATH.mkdir(parents=True, exist_ok=True)

# SQLite for user facts
FACTS_DB_PATH = DATA_DIR / "user_facts.db"

_vector_store: Optional[Chroma] = None


def _get_store() -> Chroma:
    global _vector_store
    if _vector_store is None:
        from agent.embeddings import get_embedding
        _vector_store = Chroma(
            collection_name="long_term",
            embedding_function=get_embedding(),
            persist_directory=str(CHROMA_PATH),
        )
    return _vector_store


# === Summaries (ChromaDB) ===

def _persist_summary(
    user_id: str,
    summary: str,
    *,
    scope: str,
    canonical_key: str,
    evidence_id: str,
    source_kind: str,
    source_ref: str,
) -> dict[str, Any]:
    """Persist one authorized summary and return its storage receipt."""
    from datetime import datetime

    if not summary or len(summary.strip()) < 5:
        raise ValueError("summary must contain at least five non-whitespace characters")
    record_id = "summary-" + hashlib.sha256(
        f"{scope}\0{user_id}\0{canonical_key}\0{evidence_id}".encode("utf-8")
    ).hexdigest()
    doc = Document(
        page_content=summary.strip(),
        metadata={
            "user_id": user_id,
            "scope": scope,
            "canonical_key": canonical_key,
            "evidence_id": evidence_id,
            "source_kind": source_kind,
            "source_ref": source_ref,
            "record_id": record_id,
            "type": "summary",
            "timestamp": datetime.now().isoformat(),
        },
    )
    store = _get_store()
    existing = store.get(ids=[record_id])
    if existing.get("ids"):
        return {"record_id": record_id, "revision": 1}
    store.add_documents([doc], ids=[record_id])
    return {"record_id": record_id, "revision": 1}


def retrieve_summaries(
    user_id: str,
    query: str,
    k: int = 5,
    *,
    scope: str = "user",
) -> str:
    """Retrieve semantically relevant long-term summaries."""
    try:
        docs_scores = _get_store().similarity_search_with_score(
            query,
            k=k,
            filter={"$and": [{"user_id": user_id}, {"scope": scope}]},
        )
    except Exception:
        # A failed scoped query must never degrade into a global query.
        return ""

    texts = []
    for doc, _ in docs_scores:
        ts = doc.metadata.get("timestamp", "") if doc.metadata else ""
        time_tag = f"[{ts[:16]}] " if ts else ""
        texts.append(f"- {time_tag}{doc.page_content}")

    return "\n".join(texts)


# === User Facts (SQLite) ===

def _init_facts_db() -> None:
    with sqlite3.connect(FACTS_DB_PATH) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS facts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                category TEXT NOT NULL,
                key TEXT NOT NULL,
                value TEXT NOT NULL,
                scope TEXT NOT NULL DEFAULT 'user',
                evidence_id TEXT NOT NULL DEFAULT '',
                source_kind TEXT NOT NULL DEFAULT '',
                source_ref TEXT NOT NULL DEFAULT '',
                revision INTEGER NOT NULL DEFAULT 1,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(user_id, scope, category, key)
            )
        """)
        columns = {
            str(row[1])
            for row in conn.execute("PRAGMA table_info(facts)").fetchall()
        }
        migrations = {
            "scope": "TEXT NOT NULL DEFAULT 'user'",
            "evidence_id": "TEXT NOT NULL DEFAULT ''",
            "source_kind": "TEXT NOT NULL DEFAULT ''",
            "source_ref": "TEXT NOT NULL DEFAULT ''",
            "revision": "INTEGER NOT NULL DEFAULT 1",
        }
        for name, definition in migrations.items():
            if name not in columns:
                conn.execute(f"ALTER TABLE facts ADD COLUMN {name} {definition}")

        scoped_unique = False
        for index in conn.execute("PRAGMA index_list('facts')").fetchall():
            if not int(index[2]):
                continue
            index_name = str(index[1]).replace('"', '""')
            index_columns = tuple(
                str(row[2])
                for row in conn.execute(
                    f'PRAGMA index_info("{index_name}")'
                ).fetchall()
            )
            if index_columns == ("user_id", "scope", "category", "key"):
                scoped_unique = True
                break

        if not scoped_unique:
            conn.execute("""
                CREATE TABLE facts_scope_migration (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    category TEXT NOT NULL,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    scope TEXT NOT NULL DEFAULT 'user',
                    evidence_id TEXT NOT NULL DEFAULT '',
                    source_kind TEXT NOT NULL DEFAULT '',
                    source_ref TEXT NOT NULL DEFAULT '',
                    revision INTEGER NOT NULL DEFAULT 1,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(user_id, scope, category, key)
                )
            """)
            conn.execute("""
                INSERT INTO facts_scope_migration (
                    id, user_id, category, key, value, scope, evidence_id,
                    source_kind, source_ref, revision, created_at
                )
                SELECT id, user_id, category, key, value, scope, evidence_id,
                       source_kind, source_ref, revision, created_at
                FROM facts
                ORDER BY id
            """)
            conn.execute("DROP TABLE facts")
            conn.execute("ALTER TABLE facts_scope_migration RENAME TO facts")


_init_facts_db()

FACT_PROVENANCES = ("user_stated", "verified_run", "document", "model_inference")
_PERSONAL_PREF_CATEGORIES = frozenset({"preference", "personal", "profile", "style", "identity"})


def record_provenanced_fact(
    user_id: str,
    category: str,
    key: str,
    value: str,
    *,
    provenance: str,
    source_ref: str,
    evidence_id: str = "",
    scope: str = "user",
    action: str = "UPDATE",
) -> dict[str, Any]:
    """J1: Persist a fact with explicit provenance; model guesses cannot become fixed preferences."""
    if provenance not in FACT_PROVENANCES:
        raise ValueError(f"Unsupported provenance '{provenance}'; expected one of {FACT_PROVENANCES}")
    clean_category = category.strip().lower()
    if provenance == "model_inference" and (
        clean_category in _PERSONAL_PREF_CATEGORIES or scope == "user"
    ):
        raise ValueError("模型推断不能自动写入你的固定个人偏好，须由本人明确确认")
    _init_facts_db()
    return _persist_fact(
        user_id,
        category.strip(),
        key.strip(),
        value,
        scope=scope,
        action=action,
        evidence_id=evidence_id or f"{provenance}:{source_ref}",
        source_kind=provenance,
        source_ref=source_ref,
    )


def _persist_fact(
    user_id: str,
    category: str,
    key: str,
    value: str,
    *,
    scope: str,
    action: str,
    evidence_id: str,
    source_kind: str,
    source_ref: str,
) -> dict[str, Any]:
    """Persist one authorized fact/preference and return its receipt."""
    normalized_value = str(value).strip()
    if not normalized_value:
        raise ValueError("fact value must be non-empty")
    with sqlite3.connect(FACTS_DB_PATH) as conn:
        row = conn.execute(
            """SELECT id, revision, evidence_id, value FROM facts
               WHERE user_id = ? AND scope = ? AND category = ? AND key = ?""",
            (user_id, scope, category, key),
        ).fetchone()
        if row is not None:
            record_id, revision, previous_evidence_id, previous_value = row
            if previous_evidence_id == evidence_id and previous_value == normalized_value:
                return {"record_id": str(record_id), "revision": int(revision)}
            if action != "UPDATE":
                raise ValueError("canonical fact already exists")
            next_revision = int(revision) + 1
            conn.execute(
                """UPDATE facts
                   SET value = ?, scope = ?, evidence_id = ?, source_kind = ?,
                       source_ref = ?, revision = ?
                   WHERE id = ?""",
                (
                    normalized_value,
                    scope,
                    evidence_id,
                    source_kind,
                    source_ref,
                    next_revision,
                    record_id,
                ),
            )
            return {"record_id": str(record_id), "revision": next_revision}

        cursor = conn.execute(
            """INSERT INTO facts (
                   user_id, category, key, value, scope, evidence_id,
                   source_kind, source_ref, revision
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)""",
            (
                user_id,
                category,
                key,
                normalized_value,
                scope,
                evidence_id,
                source_kind,
                source_ref,
            ),
        )
        return {"record_id": str(cursor.lastrowid), "revision": 1}


def get_facts(user_id: str, *, scope: str | None = None) -> dict[str, dict[str, str]]:
    """Get all facts for a user, organized by category."""
    with sqlite3.connect(FACTS_DB_PATH) as conn:
        if scope is None:
            rows = conn.execute(
                "SELECT category, key, value FROM facts WHERE user_id = ?",
                (user_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT category, key, value FROM facts
                   WHERE user_id = ? AND scope = ?""",
                (user_id, scope),
            ).fetchall()

    result: dict[str, dict[str, str]] = {}
    for category, key, value in rows:
        result.setdefault(category, {})[key] = value
    return result


def get_fact(
    user_id: str,
    category: str,
    key: str,
    *,
    scope: str | None = None,
) -> str | None:
    """Read one existing fact for decision-time deduplication."""
    with sqlite3.connect(FACTS_DB_PATH) as conn:
        if scope is None:
            row = conn.execute(
                "SELECT value FROM facts WHERE user_id = ? AND category = ? AND key = ?",
                (user_id, category, key),
            ).fetchone()
        else:
            row = conn.execute(
                """SELECT value FROM facts
                   WHERE user_id = ? AND category = ? AND key = ? AND scope = ?""",
                (user_id, category, key, scope),
            ).fetchone()
    return None if row is None else str(row[0])


def get_facts_text(user_id: str, *, scope: str | None = None) -> str:
    """Get facts as readable text for system prompt."""
    facts = get_facts(user_id, scope=scope)
    if not facts:
        return ""

    lines = []
    for category, items in facts.items():
        for key, value in items.items():
            lines.append(f"- {category}.{key}: {value}")

    return "\n".join(lines)


# === Clear ===

def clear_summaries(user_id: str, *, scope: str | None = None) -> None:
    """Clear semantic summaries for one user namespace."""
    where: dict[str, object] = (
        {"user_id": user_id}
        if scope is None
        else {"$and": [{"user_id": user_id}, {"scope": scope}]}
    )
    _get_store().delete(where=where)


def forget_fact(
    user_id: str,
    category: str,
    key: str,
    *,
    scope: str | None = None,
) -> bool:
    """Governance: delete one fact by (category, key). Returns True if a row
    was removed — the user owns what the agent remembers."""
    scope_clause = "" if scope is None else " AND scope = ?"
    params = (user_id, category, key) if scope is None else (
        user_id, category, key, scope
    )
    _init_facts_db()
    with sqlite3.connect(FACTS_DB_PATH) as conn:
        cur = conn.execute(
            f"DELETE FROM facts WHERE user_id = ? AND category = ? AND key = ?"
            + scope_clause,
            params,
        )
        return cur.rowcount > 0


def list_fact_records(
    user_id: str, *, scope: str | None = None, limit: int = 500
) -> list[dict[str, Any]]:
    """Governance read: facts with provenance (source_kind/source_ref/
    revision), the fields the plan's memory-governance surface needs."""
    _init_facts_db()
    with sqlite3.connect(FACTS_DB_PATH) as conn:
        if scope is None:
            rows = conn.execute(
                """SELECT category, key, value, scope, evidence_id,
                          source_kind, source_ref, revision, created_at
                   FROM facts WHERE user_id = ?
                   ORDER BY created_at DESC LIMIT ?""",
                (user_id, int(limit)),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT category, key, value, scope, evidence_id,
                          source_kind, source_ref, revision, created_at
                   FROM facts WHERE user_id = ? AND scope = ?
                   ORDER BY created_at DESC LIMIT ?""",
                (user_id, scope, int(limit)),
            ).fetchall()
    return [
        {
            "category": str(r[0]), "key": str(r[1]), "value": str(r[2]),
            "scope": str(r[3]), "evidence_id": str(r[4]),
            "source_kind": str(r[5]), "source_ref": str(r[6]),
            "revision": int(r[7]), "created_at": str(r[8]),
        }
        for r in rows
    ]


def clear_facts(user_id: str, *, scope: str | None = None) -> None:
    """Clear extracted facts for one namespace and optional learning scope."""
    with sqlite3.connect(FACTS_DB_PATH) as conn:
        if scope is None:
            conn.execute("DELETE FROM facts WHERE user_id = ?", (user_id,))
        else:
            conn.execute(
                "DELETE FROM facts WHERE user_id = ? AND scope = ?",
                (user_id, scope),
            )


# ── Stage 3 · Batch 4 (J2, J3, J4, J5, J7, J8): Memory moments, scope isolation, history, deletion, Blackhole & lessons ──

MEMORABLE_MOMENTS = frozenset({"adopt", "reject", "explicit_feedback", "postmortem"})
BLACKHOLE_SCOPE = "blackhole"


def _ensure_stage3_memory_tables(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS fact_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL,
            scope TEXT NOT NULL,
            category TEXT NOT NULL,
            key TEXT NOT NULL,
            previous_value TEXT NOT NULL,
            previous_source_kind TEXT NOT NULL,
            previous_revision INTEGER NOT NULL,
            archived_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS failure_lessons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL,
            error_signature TEXT NOT NULL,
            fix_summary TEXT NOT NULL,
            evidence_ref TEXT NOT NULL,
            times_applied INTEGER NOT NULL DEFAULT 0,
            last_applied_run_id TEXT NOT NULL DEFAULT '',
            last_outcome TEXT NOT NULL DEFAULT 'unused',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)


def record_memorable_moment(
    user_id: str,
    *,
    moment: str,
    category: str,
    key: str,
    value: str,
    provenance: str,
    source_ref: str,
    scope: str = "user",
) -> dict[str, Any] | None:
    """J2: Extract memory ONLY on adopt/reject/explicit_feedback/postmortem; small talk creates 0 rows."""
    if moment not in MEMORABLE_MOMENTS:
        return None
    return update_scoped_preference(
        user_id,
        category=category,
        key=key,
        value=value,
        scope=scope,
        provenance=provenance,
        source_ref=source_ref,
    )


def project_scope(project_id: str) -> str:
    clean = project_id.strip()
    if not clean:
        raise ValueError("project_id is required")
    return f"project:{clean}"


def update_scoped_preference(
    user_id: str,
    *,
    category: str,
    key: str,
    value: str,
    scope: str,
    provenance: str,
    source_ref: str,
) -> dict[str, Any]:
    """J3 + J4: Respect scope boundaries (ephemeral never overwrites long-term user prefs) and keep history."""
    if provenance not in FACT_PROVENANCES:
        raise ValueError(f"Unsupported provenance '{provenance}'")
    if provenance == "model_inference" and (
        category.strip().lower() in _PERSONAL_PREF_CATEGORIES or scope == "user"
    ):
        raise ValueError("模型推断不能自动写入你的固定个人偏好，须由本人明确确认")
    if scope == "ephemeral":
        # One-off temporary instruction is returned for the current turn only, never overwriting long-term prefs
        return {"ephemeral": True, "scope": "ephemeral", "key": key, "value": value}
    _init_facts_db()
    with sqlite3.connect(FACTS_DB_PATH) as conn:
        _ensure_stage3_memory_tables(conn)
        prev = conn.execute(
            """SELECT value, source_kind, revision FROM facts
               WHERE user_id = ? AND scope = ? AND category = ? AND key = ?""",
            (user_id, scope, category.strip(), key.strip()),
        ).fetchone()
        if prev is not None and str(prev[0]) != str(value).strip():
            conn.execute(
                """INSERT INTO fact_history
                   (user_id, scope, category, key, previous_value, previous_source_kind, previous_revision)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (user_id, scope, category.strip(), key.strip(), str(prev[0]), str(prev[1]), int(prev[2])),
            )
    return _persist_fact(
        user_id,
        category.strip(),
        key.strip(),
        value,
        scope=scope,
        action="UPDATE",
        evidence_id=f"{provenance}:{source_ref}",
        source_kind=provenance,
        source_ref=source_ref,
    )


def get_fact_history(user_id: str, *, scope: str, category: str, key: str) -> list[dict[str, Any]]:
    """J4: Read archived prior preference values for the same scope."""
    _init_facts_db()
    with sqlite3.connect(FACTS_DB_PATH) as conn:
        _ensure_stage3_memory_tables(conn)
        rows = conn.execute(
            """SELECT previous_value, previous_source_kind, previous_revision, archived_at
               FROM fact_history
               WHERE user_id = ? AND scope = ? AND category = ? AND key = ?
               ORDER BY id ASC""",
            (user_id, scope, category, key),
        ).fetchall()
    return [
        {"value": str(r[0]), "source_kind": str(r[1]), "revision": int(r[2]), "archived_at": str(r[3])}
        for r in rows
    ]


def get_scoped_preferences(
    user_id: str, *, project_id: str | None = None, include_blackhole: bool = False,
) -> dict[str, str]:
    """J3 + J7: Combine global user preferences with ONLY the specified project's habits (never Blackhole unless isolated)."""
    merged: dict[str, str] = {}
    for rec in list_fact_records(user_id, scope="user", limit=200):
        if rec["source_kind"] == "model_inference":
            continue
        merged[f"{rec['category']}.{rec['key']}"] = rec["value"]
    if project_id:
        for rec in list_fact_records(user_id, scope=project_scope(project_id), limit=200):
            merged[f"{rec['category']}.{rec['key']}"] = rec["value"]
    if include_blackhole:
        for rec in list_fact_records(f"blackhole:{user_id}", scope=BLACKHOLE_SCOPE, limit=200):
            merged[f"{rec['category']}.{rec['key']}"] = rec["value"]
    return merged


def forget_fact_completely(
    user_id: str, category: str, key: str, *, scope: str | None = None,
) -> bool:
    """J5: Delete fact and its archived history so subsequent generations never retrieve it."""
    removed = forget_fact(user_id, category, key, scope=scope)
    _init_facts_db()
    with sqlite3.connect(FACTS_DB_PATH) as conn:
        _ensure_stage3_memory_tables(conn)
        if scope is None:
            conn.execute(
                "DELETE FROM fact_history WHERE user_id = ? AND category = ? AND key = ?",
                (user_id, category, key),
            )
        else:
            conn.execute(
                "DELETE FROM fact_history WHERE user_id = ? AND scope = ? AND category = ? AND key = ?",
                (user_id, scope, category, key),
            )
    return removed


def enforce_blackhole_isolation(
    *, provider_mode: str, target_surface: str,
) -> None:
    """J7: Blackhole may only use local Qwen and never share content with external workbenches, cloud, or daily briefs."""
    if provider_mode not in {"ollama", "llama_cpp"}:
        raise PermissionError("黑洞私人区仅允许本地千问模型，禁止外发云端")
    if target_surface in {"cloud", "daily_brief", "external_workbench"}:
        raise PermissionError(f"黑洞私人区内容禁止进入 {target_surface}")


def record_failure_lesson(
    user_id: str, *, error_signature: str, fix_summary: str, evidence_ref: str,
) -> int:
    """J8: Link a verified failure signature to the fix that resolved it."""
    if not error_signature.strip() or not fix_summary.strip() or not evidence_ref.strip():
        raise ValueError("Failure lesson requires error_signature, fix_summary, and evidence_ref")
    _init_facts_db()
    with sqlite3.connect(FACTS_DB_PATH) as conn:
        _ensure_stage3_memory_tables(conn)
        cur = conn.execute(
            """INSERT INTO failure_lessons (user_id, error_signature, fix_summary, evidence_ref)
               VALUES (?, ?, ?, ?)""",
            (user_id, error_signature.strip(), fix_summary.strip(), evidence_ref.strip()),
        )
        assert cur.lastrowid is not None
        return int(cur.lastrowid)


def recall_failure_lessons(user_id: str, query: str) -> list[dict[str, Any]]:
    """J8: Retrieve matching past failure lessons with original evidence."""
    _init_facts_db()
    needle = query.strip().casefold()
    with sqlite3.connect(FACTS_DB_PATH) as conn:
        _ensure_stage3_memory_tables(conn)
        rows = conn.execute(
            """SELECT id, error_signature, fix_summary, evidence_ref, times_applied, last_applied_run_id, last_outcome
               FROM failure_lessons WHERE user_id = ? ORDER BY id DESC""",
            (user_id,),
        ).fetchall()
    return [
        {
            "lesson_id": int(r[0]),
            "error_signature": str(r[1]),
            "fix_summary": str(r[2]),
            "evidence_ref": str(r[3]),
            "times_applied": int(r[4]),
            "last_applied_run_id": str(r[5]),
            "last_outcome": str(r[6]),
        }
        for r in rows
        if not needle or needle in str(r[1]).casefold() or needle in str(r[2]).casefold()
    ]


def mark_lesson_applied(lesson_id: int, *, run_id: str, applied: bool) -> None:
    """J8: Record whether a recalled failure lesson was actually used on a later task."""
    _init_facts_db()
    with sqlite3.connect(FACTS_DB_PATH) as conn:
        _ensure_stage3_memory_tables(conn)
        conn.execute(
            """UPDATE failure_lessons
               SET times_applied = times_applied + ?, last_applied_run_id = ?, last_outcome = ?
               WHERE id = ?""",
            (1 if applied else 0, run_id, "applied" if applied else "skipped", int(lesson_id)),
        )
