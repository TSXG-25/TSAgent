"""Prepare Venus's style and revision paths at Run admission."""

from __future__ import annotations

import hashlib
from pathlib import Path, PurePosixPath

from agent.services.workspace_service import WorkspaceService

from .contracts import WritingSettings, WritingWork
from .errors import AgentServiceError, ServiceErrorCode

STYLE_PATH = "style.md"
_STYLE_MAX_CHARS = 8000


def resolve_writing_style(personal_text: str, project_text: str | None) -> tuple[str, str]:
    """Returns (source, text) — ``"project"``, ``"personal"`` or ``""``."""
    project = (project_text or "").strip()
    if project:
        return "project", project
    personal = personal_text.strip()
    if personal:
        return "personal", personal
    return "", ""


def prepare_writing(
    settings: WritingSettings | None,
    personal_text: str,
    workspace_root: Path,
    run_id: str,
) -> WritingWork:
    workspace = WorkspaceService.scoped(workspace_root, build_index=False)
    try:
        project_text, _, _ = workspace.read_document(STYLE_PATH)
    except FileNotFoundError:
        project_text = None
    source, text = resolve_writing_style(personal_text, project_text)

    base_path = base_digest = output_path = ""
    if settings is not None:
        if not (settings.base_path and settings.base_digest and settings.workspace_root):
            raise AgentServiceError(ServiceErrorCode.INVALID_REQUEST, "revision requires a document path, digest and workspace root")
        if settings.workspace_root != str(workspace.root):
            raise AgentServiceError(ServiceErrorCode.WORKSPACE_CHANGED, "revision base belongs to a different workspace")
        try:
            _, base_digest, _ = workspace.read_document(settings.base_path)
            base = PurePosixPath(workspace.relative_path(settings.base_path))
        except (OSError, ValueError) as error:
            raise AgentServiceError(ServiceErrorCode.INVALID_REQUEST, f"cannot read revision base: {error}") from error
        if base.suffix.lower() not in {".md", ".txt"}:
            raise AgentServiceError(ServiceErrorCode.INVALID_REQUEST, "revision base must be an md or txt document")
        if settings.base_digest != base_digest:
            raise AgentServiceError(ServiceErrorCode.STALE_DOCUMENT, "revision base changed on disk")
        base_path = base.as_posix()
        token = hashlib.sha256(run_id.encode()).hexdigest()[:16]
        output_path = base.with_stem(f"{base.stem}-rev-{token}").as_posix()

    return WritingWork(
        base_path=base_path,
        style_source=source,
        style_text=text[:_STYLE_MAX_CHARS],
        workspace_root=str(workspace.root),
        base_digest=base_digest,
        output_path=output_path,
    )
