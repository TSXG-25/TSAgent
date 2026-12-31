"""Projection from one durable Store read snapshot to public DTOs."""

from __future__ import annotations

import json
from dataclasses import asdict, fields
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any, Mapping

from agent.runtime_store.contracts import RunReadSnapshot

from .contracts import (
    AnimationWork,
    WritingWork,
    ArtifactSummary,
    FailureSummary,
    RunHandle,
    RunLookupRequest,
    RunOutput,
    RunSnapshot,
    RunStatus,
)
from .errors import AgentServiceError, ServiceErrorCode

if TYPE_CHECKING:
    from agent.llm import LLMConfiguration


_REQUEST_PREFIX = "tsagent-service-request-v1:"


def encode_request_reference(
    request: Any,
    *,
    run_id: str,
    workspace_root: str = "",
    context_refs: tuple[str, ...] | list[str] = (),
    model_configuration: LLMConfiguration | None = None,
    animation: AnimationWork | None = None,
    writing: WritingWork | None = None,
) -> str:
    from .contracts import _thaw_json

    payload = {
        "tenant_id": request.tenant_id,
        "user_id": request.user_id,
        "session_id": request.session_id,
        "run_id": run_id,
        "request_id": request.request_id,
        "request_text": getattr(request, "request_text", ""),
        "workspace_root": workspace_root,
        "context_refs": [str(ref) for ref in context_refs],
        "metadata": _thaw_json(getattr(request, "metadata", {}) or {}),
    }
    if model_configuration is not None:
        payload["model_configuration"] = asdict(model_configuration)
    if animation is not None:
        payload["animation"] = {
            key: value for key, value in animation.to_dict().items()
            if key not in {"workspace_root", "source_artifact_id", "video_artifact_id"}
        }
    if writing is not None:
        payload["writing"] = {
            key: value for key, value in writing.to_dict().items()
            if key != "workspace_root"
        }
    return _REQUEST_PREFIX + json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _request_record(read: RunReadSnapshot) -> dict[str, Any]:
    intent = read.start_intent
    return decode_request_reference(intent.external_reference if intent else "")


def decode_request_reference(reference: str) -> dict[str, Any]:
    if not reference.startswith(_REQUEST_PREFIX):
        raise AgentServiceError(
            ServiceErrorCode.RUN_NOT_FOUND,
            "Run has no public Service ownership record",
        )
    try:
        record = json.loads(reference[len(_REQUEST_PREFIX) :])
    except (TypeError, ValueError, json.JSONDecodeError) as error:
        raise AgentServiceError(
            getattr(
                ServiceErrorCode,
                "DURABLE_STORE_FAILURE",
                ServiceErrorCode.INVALID_REQUEST,
            ),
            "durable Service request metadata is invalid",
        ) from error
    if not isinstance(record, dict):
        raise AgentServiceError(
            ServiceErrorCode.RUN_NOT_FOUND,
            "Run Service ownership record is unavailable",
        )
    return record


def request_workspace_root(read: RunReadSnapshot) -> str | None:
    """Workspace root recorded on the start intent; ``None`` when absent.

    Requests recorded before the field existed carry no key — callers may
    fall back to the session binding for those only.  An explicitly
    recorded empty string stays empty: admission resolved no workspace
    root, so nothing may silently rebind the run."""
    record = _request_record(read)
    if "workspace_root" not in record:
        return None
    return str(record["workspace_root"] or "")


def request_context_refs(read: RunReadSnapshot) -> tuple[str, ...]:
    """Validated context refs recorded on the start intent."""
    refs = _request_record(read).get("context_refs") or ()
    return tuple(str(ref) for ref in refs)


def request_model_configuration(read: RunReadSnapshot) -> LLMConfiguration | None:
    configuration = _request_record(read).get("model_configuration")
    if configuration is None:
        return None
    from agent.llm import LLMConfiguration

    return LLMConfiguration(**configuration)


def request_writing(read: RunReadSnapshot) -> WritingWork | None:
    record = _request_record(read)
    job = record.get("writing")
    if job is None:
        return None
    return WritingWork.from_dict({**job, "workspace_root": record["workspace_root"]})


def request_animation(read: RunReadSnapshot) -> AnimationWork | None:
    record = _request_record(read)
    job = record.get("animation")
    if job is None:
        return None
    artifact_ids = {artifact.reference: artifact.artifact_id for artifact in read.artifacts if artifact.verified}
    return AnimationWork.from_dict({
        **job,
        "workspace_root": record["workspace_root"],
        "source_artifact_id": artifact_ids.get(job["source_path"], ""),
        "video_artifact_id": artifact_ids.get(job["video_path"], ""),
    })


def _public_status(value: str) -> RunStatus:
    normalized = str(value or "").upper()
    if normalized == "PENDING":
        normalized = "CREATED"
    try:
        return RunStatus(normalized)
    except ValueError:
        return RunStatus.RUNNING


def _dataclass_kwargs(cls: type[Any], values: Mapping[str, Any]) -> dict[str, Any]:
    names = {item.name for item in fields(cls)}
    return {key: value for key, value in values.items() if key in names}


def _artifact_summary(
    artifact: Any,
    *,
    tenant_id: str,
    run_id: str,
    revision: int,
    workspace_path: str,
) -> ArtifactSummary:
    values: dict[str, Any] = {
        "artifact_id": artifact.artifact_id,
        "artifact_type": artifact.artifact_type or "artifact",
        "digest": artifact.digest,
        # The reference stays opaque even when Venus also receives a path.
        "reference": f"artifact://{tenant_id}/{run_id}/{artifact.artifact_id}",
        "exists": bool(artifact.exists),
        "verified": bool(artifact.verified),
        "producer_workflow_id": artifact.producer_workflow_id,
        "producer_stage_id": getattr(artifact, "producer_stage_id", None),
        "run_id": run_id,
        "display_name": PurePosixPath(artifact.reference).name,
        "workspace_path": workspace_path,
        "size": None,
        "created_revision": revision,
        "created_at": "",
    }
    return ArtifactSummary(**_dataclass_kwargs(ArtifactSummary, values))  # type: ignore[arg-type]


_FAILURE_MESSAGES = {
    "INVALID_REQUEST": "The request was empty or contained only punctuation",
    "RUNTIME_BUDGET_EXHAUSTED": "Run stopped after reaching its execution budget",
    "PROVIDER_TIMEOUT": "Required provider operation timed out",
    "PROVIDER_NETWORK": "Required provider operation was unavailable on the network",
    "PROVIDER_REQUEST_INVALID": "The provider rejected the request",
    "PROVIDER_UNAVAILABLE": "A required provider was unavailable",
    "RESEARCH_TOOL_UNAVAILABLE": "A required research tool was unavailable",
    "UNKNOWN_TOOL": "The execution plan referenced an unavailable tool",
    "UNSUPPORTED_CAPABILITY": "The requested external capability is not available",
    "UNVERIFIED_EFFECT": "The requested effect has no verified execution evidence",
    "UNSUPPORTED_BINARY": "The requested file operation does not support this binary format",
    "PROTECTED_INTERNAL_PATH": "The requested path is protected runtime state",
    "MODEL_OUTPUT_INVALID": "模型输出自动修正一次后仍不符合要求，请查看具体原因。",
    "RUNTIME_EXCEPTION": "The Runtime stopped because of an internal execution error",
    "RUNTIME_EXECUTION_INCOMPLETE": "The Run did not produce all required outputs",
    "TASK_EXECUTION_FAILED": "At least one required task failed",
    "MISSING_USER_OUTPUT": "The Run completed its internal work but produced no user-visible output",
    "MISSING_PREVIOUS_OUTPUT": "No previous user-visible Run output is available",
}


def _failure_summary(read: RunReadSnapshot) -> FailureSummary | None:
    event = read.terminal_event
    if event is None or event.event_type not in {"run_failed", "run_blocked"}:
        return None
    try:
        payload = json.loads(event.payload_json)
    except (TypeError, ValueError, json.JSONDecodeError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    code = str(payload.get("failure_code", "") or "")
    if not code:
        code = "RUN_BLOCKED" if event.event_type == "run_blocked" else "RUNTIME_EXECUTION_FAILED"
    details: dict[str, Any] = {}
    for key in (
        "failure_class",
        "failed_component",
        "diagnostic_event_id",
        "failure_detail",
    ):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            details[key] = value.strip()[:300 if key == "failure_detail" else 120]
    return FailureSummary(
        code=code,
        message=_FAILURE_MESSAGES.get(code, "The Run did not complete successfully"),
        retryable=bool(payload.get("retryable", False)),
        details=details,
    )


def _run_output(read: RunReadSnapshot) -> RunOutput | None:
    output = getattr(read, "output", None)
    if output is None:
        return None
    return RunOutput(
        run_id=output.run_id,
        revision=output.revision,
        text=output.text,
        evidence_ids=output.evidence_ids,
        artifact_ids=output.artifact_ids,
        created_at=output.created_at,
    )


class RunProjector:
    """Project one ``RunReadSnapshot`` without performing additional reads."""

    def project(self, read: RunReadSnapshot, request: RunLookupRequest) -> RunSnapshot:
        record = _request_record(read)
        expected = {
            "tenant_id": request.tenant_id,
            "user_id": request.user_id,
            "session_id": request.session_id,
            "run_id": request.run_id,
        }
        for key, value in expected.items():
            recorded = str(record.get(key, ""))
            # A generated Run ID is assigned by the atomic Store reservation;
            # the durable head is authoritative for that one field.
            if key == "run_id" and not recorded:
                recorded = read.head.run_id
            if recorded != value:
                # Public lookup must not reveal whether another scope owns the
                # requested run.
                raise AgentServiceError(
                    ServiceErrorCode.RUN_NOT_FOUND,
                    "Run was not found in the requested scope",
                )

        index = read.index
        completed = tuple(getattr(index, "completed_workflow_ids", ())) if index else ()
        pending = tuple(getattr(index, "pending_workflow_ids", ())) if index else ()
        active_id = getattr(index, "active_workflow_id", "") if index else ""
        active = index.workflow(active_id) if index and active_id else None
        # The durable Run head is the only public status source: a partially
        # published RunResumeIndex must never project a terminal state before
        # the Launcher commits it.  The index still supplies progress fields.
        status = _public_status(read.head.run_status)
        if status is RunStatus.COMPLETED:
            verifier = "VERIFIED"
        elif active is not None:
            verifier = str(active.verifier_status or "UNKNOWN")
        else:
            verifier = None

        # Public artifacts come from the committed publication only; an
        # already-committed empty list is a valid result.
        artifacts = tuple(
            _artifact_summary(
                artifact,
                tenant_id=request.tenant_id,
                run_id=request.run_id,
                revision=read.head.current_revision,
                workspace_path=artifact.reference if read.origin_planet == "venus" else "",
            )
            for artifact in read.artifacts
        )
        values: dict[str, Any] = {
            "tenant_id": request.tenant_id,
            "run_id": request.run_id,
            "session_id": request.session_id,
            "task_id": read.head.task_id,
            "origin_planet": read.origin_planet,
            "animation": request_animation(read),
            "writing": request_writing(read),
            "status": status,
            "request_text": str(record.get("request_text", "")),
            "active_workflow_id": active_id or None,
            "request_id": str(record.get("request_id", read.start_intent.request_id if read.start_intent else "")),
            "created_at": str(read.start_intent.created_at if read.start_intent else read.head.updated_at),
            "updated_at": read.head.updated_at,
            "completed_workflow_ids": completed,
            "pending_workflow_ids": pending,
            "artifacts": artifacts,
            "verifier_status": verifier,
            "verifier_summary": ({"status": verifier} if verifier else None),
            "failure": _failure_summary(read),
            "failure_summary": _failure_summary(read),
            "output": _run_output(read),
            "resume_summary": None,
            "revision": read.head.current_revision,
        }
        try:
            return RunSnapshot(**_dataclass_kwargs(RunSnapshot, values))  # type: ignore[arg-type]
        except (TypeError, ValueError) as error:
            raise AgentServiceError(
                ServiceErrorCode.INTERNAL_MODEL_LEAK
                if "model" in str(error).lower()
                else ServiceErrorCode.INVALID_REQUEST,
                "Run snapshot projection failed",
            ) from error

    def artifacts(
        self,
        read: RunReadSnapshot,
        request: RunLookupRequest,
    ) -> tuple[ArtifactSummary, ...]:
        snapshot = self.project(read, request)
        return snapshot.artifacts


def handle_from_head(head: Any, *, request_id: str) -> RunHandle:
    values = {
        "tenant_id": head.tenant_id,
        "session_id": head.session_id,
        "run_id": head.run_id,
        "request_id": request_id,
        "task_id": head.task_id,
        "status": _public_status(head.run_status),
        "revision": head.current_revision,
        "created_at": head.updated_at,
        "updated_at": head.updated_at,
    }
    return RunHandle(**_dataclass_kwargs(RunHandle, values))  # type: ignore[arg-type]


__all__ = [
    "RunProjector",
    "encode_request_reference",
    "handle_from_head",
    "request_workspace_root",
    "request_context_refs",
]
