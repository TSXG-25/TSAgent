"""Aesthetic judgment and taste cultivation (Stage 3 Batch 5: K1-K8).

Keeps comparisons fair, user choices honest, independent critiques recorded
before external feedback, UI defects reproducible, and public casebooks license-safe.
"""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any, Literal

from pydantic import BaseModel, Field

PERMISSIVE_ASSET_LICENSES = frozenset({"MIT", "APACHE-2.0", "BSD-3-CLAUSE", "BSD-2-CLAUSE", "CC-BY-4.0", "CC0-1.0"})


class StyleVariant(BaseModel):
    """One candidate mockup in a K1 pair comparison."""

    label: Literal["A", "B"]
    summary: str = Field(min_length=1)
    content_digest: str = Field(min_length=1)
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    preview_ref: str = ""


class StylePairComparison(BaseModel):
    """K1: Fair same-content, same-size A/B comparison with explicit differences and Aelia's pick."""

    comparison_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    version: str = Field(min_length=1)
    scene: str = Field(min_length=1)
    option_a: StyleVariant
    option_b: StyleVariant
    differences: list[str] = Field(min_length=1)
    aelia_recommendation: Literal["A", "B"]
    allowed_choices: tuple[str, ...] = ("A", "B", "neither", "skip")


def build_style_pair_comparison(
    *,
    comparison_id: str,
    project_id: str,
    version: str,
    scene: str,
    option_a: StyleVariant,
    option_b: StyleVariant,
    differences: list[str],
    aelia_recommendation: Literal["A", "B"],
) -> StylePairComparison:
    """K1: Enforce same content digest and same dimensions across both mockups."""
    if option_a.content_digest != option_b.content_digest:
        raise ValueError("K1 comparison requires identical content_digest for both mockups")
    if (option_a.width, option_a.height) != (option_b.width, option_b.height):
        raise ValueError("K1 comparison requires identical viewport dimensions for both mockups")
    return StylePairComparison(
        comparison_id=comparison_id,
        project_id=project_id,
        version=version,
        scene=scene,
        option_a=option_a,
        option_b=option_b,
        differences=differences,
        aelia_recommendation=aelia_recommendation,
    )


class AestheticStore:
    """SQLite persistence for K2 choices, K5 feedback trials, and K7 blind prompts."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self._db_path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS choices(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                comparison_id TEXT NOT NULL,
                project_id TEXT NOT NULL,
                version TEXT NOT NULL,
                scene TEXT NOT NULL,
                choice TEXT NOT NULL,
                reason TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS feedback_trials(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_feedback_id TEXT NOT NULL,
                project_id TEXT NOT NULL,
                version TEXT NOT NULL,
                applied_change TEXT NOT NULL,
                user_verdict TEXT NOT NULL DEFAULT 'unevaluated',
                created_at TEXT NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS blind_queue(
                pair_id TEXT PRIMARY KEY,
                importance REAL NOT NULL,
                payload_json TEXT NOT NULL,
                prompted INTEGER NOT NULL DEFAULT 0,
                answered INTEGER NOT NULL DEFAULT 0,
                choice TEXT NOT NULL DEFAULT ''
            )""")

    def record_choice(
        self,
        *,
        comparison_id: str,
        project_id: str,
        version: str,
        scene: str,
        choice: Literal["A", "B", "neither", "skip"],
        reason: str = "",
    ) -> dict[str, Any]:
        """K2: Record real user choice tied to version & scene; skip is never recorded as dislike."""
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with closing(sqlite3.connect(self._db_path)) as db, db:
            db.execute(
                """INSERT INTO choices(comparison_id, project_id, version, scene, choice, reason, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (comparison_id, project_id, version, scene, choice, reason.strip(), now),
            )
        return {
            "comparison_id": comparison_id,
            "choice": choice,
            "recorded_as_preference": choice in {"A", "B", "neither"},
            "recorded_as_dislike": choice == "neither",
        }

    def list_real_preferences(self, project_id: str | None = None) -> list[dict[str, Any]]:
        """K2: Return only genuine choices (A/B/neither); skipped comparisons are excluded."""
        with closing(sqlite3.connect(self._db_path)) as db:
            if project_id:
                rows = db.execute(
                    "SELECT comparison_id, project_id, version, scene, choice, reason FROM choices WHERE project_id=? AND choice != 'skip'",
                    (project_id,),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT comparison_id, project_id, version, scene, choice, reason FROM choices WHERE choice != 'skip'"
                ).fetchall()
        return [
            {"comparison_id": r[0], "project_id": r[1], "version": r[2], "scene": r[3], "choice": r[4], "reason": r[5]}
            for r in rows
        ]

    def record_feedback_trial(
        self, *, source_feedback_id: str, project_id: str, version: str, applied_change: str,
    ) -> int:
        """K5: Apply past feedback to a new design; verdict starts strictly 'unevaluated' (no self-praise)."""
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with closing(sqlite3.connect(self._db_path)) as db, db:
            cur = db.execute(
                """INSERT INTO feedback_trials(source_feedback_id, project_id, version, applied_change, user_verdict, created_at)
                   VALUES (?, ?, ?, ?, 'unevaluated', ?)""",
                (source_feedback_id, project_id, version, applied_change.strip(), now),
            )
            assert cur.lastrowid is not None
            return int(cur.lastrowid)

    def set_trial_user_verdict(
        self, trial_id: int, *, verdict: Literal["accepted", "rejected", "unevaluated"], actor: str,
    ) -> dict[str, Any]:
        """K5: Only the user may record accepted/rejected; model self-evaluation is forbidden."""
        if actor != "user":
            raise PermissionError("体验好坏只能由用户评价，模型不能自行报好评")
        with closing(sqlite3.connect(self._db_path)) as db, db:
            db.execute("UPDATE feedback_trials SET user_verdict=? WHERE id=?", (verdict, int(trial_id)))
            row = db.execute(
                "SELECT id, source_feedback_id, project_id, version, applied_change, user_verdict FROM feedback_trials WHERE id=?",
                (int(trial_id),),
            ).fetchone()
        assert row is not None
        return {
            "trial_id": int(row[0]), "source_feedback_id": row[1], "project_id": row[2],
            "version": row[3], "applied_change": row[4], "user_verdict": row[5],
        }

    def enqueue_disagreement(self, *, pair_id: str, importance: float, blind_a: str, blind_b: str) -> None:
        """K7: Store a blind pair (stripped of author/model identity) for occasional user choice."""
        payload = json.dumps({"blind_a": blind_a, "blind_b": blind_b}, ensure_ascii=False)
        with closing(sqlite3.connect(self._db_path)) as db, db:
            db.execute(
                "INSERT OR REPLACE INTO blind_queue(pair_id, importance, payload_json, prompted, answered, choice) VALUES(?,?,?,0,0,'')",
                (pair_id, float(importance), payload),
            )

    def next_blind_prompt(self) -> dict[str, Any] | None:
        """K7: Pop the single highest-importance unprompted blind pair; never nag unanswered pairs again."""
        with closing(sqlite3.connect(self._db_path)) as db, db:
            row = db.execute(
                "SELECT pair_id, importance, payload_json FROM blind_queue WHERE prompted=0 AND answered=0 ORDER BY importance DESC LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            db.execute("UPDATE blind_queue SET prompted=1 WHERE pair_id=?", (row[0],))
        data = json.loads(row[2])
        return {"pair_id": row[0], "importance": float(row[1]), **data}


class IndependentCritique(BaseModel):
    """K3: Lock Aelia's own observation before viewing external reviews; track evidence for any revision."""

    subject: str = Field(min_length=1)
    initial_observation: str = Field(min_length=1)
    final_observation: str = Field(min_length=1)
    external_feedback: str = ""
    evidence_for_change: str = ""
    changed: bool = False


def start_independent_critique(*, subject: str, initial_observation: str) -> IndependentCritique:
    """K3: Record Aelia's independent initial observation prior to reading external opinions."""
    return IndependentCritique(
        subject=subject.strip(),
        initial_observation=initial_observation.strip(),
        final_observation=initial_observation.strip(),
    )


def compare_with_external_opinion(
    critique: IndependentCritique,
    *,
    external_feedback: str,
    revised_observation: str,
    evidence_for_change: str = "",
) -> IndependentCritique:
    """K3: Changing initial judgment requires citing concrete evidence; preserves initial view."""
    revised = revised_observation.strip()
    changed = revised != critique.initial_observation
    if changed and not evidence_for_change.strip():
        raise ValueError("修改独立意见必须提供导致改变的具体证据")
    return critique.model_copy(update={
        "external_feedback": external_feedback.strip(),
        "final_observation": revised,
        "evidence_for_change": evidence_for_change.strip(),
        "changed": changed,
    })


class StructuredDefect(BaseModel):
    """K4: Replace vague '难用' with exact location, consequence, viewport size, and reverify action."""

    location: str = Field(min_length=2)
    consequence: str = Field(min_length=2)
    viewport_size: str = Field(min_length=3, pattern=r"^\d+x\d+$")
    reverify_action: str = Field(min_length=2)


def save_public_case(
    casebook_dir: Path,
    *,
    case_id: str,
    url: str,
    description: str,
    license_spdx: str,
    asset_bytes: bytes | None = None,
    asset_ext: str = ".png",
) -> dict[str, Any]:
    """K6: Save local asset only for clearly permissive licenses; unknown licenses keep link & description only."""
    casebook_dir.mkdir(parents=True, exist_ok=True)
    norm_lic = license_spdx.strip().upper()
    allow_asset = bool(asset_bytes) and norm_lic in PERMISSIVE_ASSET_LICENSES
    stored_asset = ""
    if allow_asset and asset_bytes is not None:
        asset_path = casebook_dir / f"{case_id}{asset_ext}"
        asset_path.write_bytes(asset_bytes)
        stored_asset = str(asset_path)
    meta = {
        "case_id": case_id,
        "url": url.strip(),
        "description": description.strip(),
        "license": norm_lic or "UNKNOWN",
        "asset_saved": allow_asset,
        "stored_asset_path": stored_asset,
        "asset_sha256": hashlib.sha256(asset_bytes).hexdigest() if allow_asset and asset_bytes else "",
    }
    (casebook_dir / f"{case_id}.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


@dataclass(frozen=True)
class VisualMentorReviewResult:
    """K8: Honest visual mentor gate declaring whether an actual image was viewed."""

    allowed: bool
    review_mode: Literal["image_and_description", "description_only"]
    saw_image: bool
    statement: str


def visual_mentor_review_gate(
    *,
    project_authorized: bool,
    has_private_data: bool,
    window_bound: bool,
    image_attached: bool,
) -> VisualMentorReviewResult:
    """K8: Restrict visual mentor to authorized non-private windows; never claim to have seen an absent image."""
    if not project_authorized or has_private_data or not window_bound:
        raise PermissionError("仅允许对已授权且无私人数据的指定项目窗口执行视觉复核")
    if image_attached:
        return VisualMentorReviewResult(
            allowed=True,
            review_mode="image_and_description",
            saw_image=True,
            statement="已查看绑定的项目窗口原图并进行独立复核。",
        )
    return VisualMentorReviewResult(
        allowed=True,
        review_mode="description_only",
        saw_image=False,
        statement="未收到原图，本次仅基于文字描述审查，未看过实际画面。",
    )
