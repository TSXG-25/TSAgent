"""Explicit Context construction for the AgentService boundary."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any
import uuid

if TYPE_CHECKING:
    from agent.runtime_context import ApplicationContext, RunContext, SessionContext
    from agent.runtime_store import SqliteRuntimeStore
    from agent.runtime_store.contracts import RunReadSnapshot

from .contracts import ResumeRunRequest, StartRunRequest


class ServiceContextFactory:
    """Owns only process-local Context objects; durable state stays in SQLite."""

    def __init__(
        self,
        store: SqliteRuntimeStore,
        *,
        workspace_root: Path | None = None,
        workspace_for_run: Callable[[str, str, str], Path | None] | None = None,
        writer_id: str | None = None,
    ) -> None:
        self.workspace_root = workspace_root.resolve() if workspace_root else None
        # Session→workspace binding lives in the store; make the lookup the
        # default so every construction path (sidecar, CLI, in-process)
        # resolves a bound session's workspace instead of silently falling
        # back to the process-level root.
        # True when resolution is the built-in session-binding lookup —
        # a custom per-run resolver owns its own semantics and the Service
        # must not auto-bind its results to the session.
        self.uses_default_resolver = workspace_for_run is None
        self.workspace_for_run = workspace_for_run or (
            lambda tenant, session, _run: (
                (p := store.session_workspace_path(tenant, session)) and Path(p)
            ) or None
        )
        self._store = store
        self._writer_id = str(writer_id or f"writer-{uuid.uuid4().hex}")
        self._application: Any | None = None
        self._sessions: dict[tuple[str, str], SessionContext] = {}
        self._closed = False

    @property
    def application(self):
        if self._application is None:
            from agent.runtime_context import ApplicationContext

            self._application = ApplicationContext(
                workspace_root=self.workspace_root,
                runtime_store=self._store,
                runtime_writer_id=self._writer_id,
            )
        return self._application

    @property
    def application_if_started(self):
        """The shared ApplicationContext, if any context was ever built."""
        return self._application

    @property
    def writer_id(self) -> str:
        return self._writer_id

    @property
    def closed(self) -> bool:
        return self._closed

    def create_run(
        self,
        request: StartRunRequest | ResumeRunRequest,
        *,
        run_id: str,
        takeover_writer: bool = False,
    ) -> RunContext:
        if self._closed:
            raise RuntimeError("service context factory is closed")
        key = (request.tenant_id, request.session_id)
        session = self._sessions.get(key)
        if session is None or session.closed:
            from agent.runtime_context import SessionContext

            session = SessionContext(
                self.application,
                session_id=request.session_id,
                user_id=request.user_id,
                tenant_id=request.tenant_id,
                memory_namespace=f"{request.tenant_id}:{request.session_id}",
                learning_namespace=f"{request.tenant_id}:{request.user_id}",
                memory_scope="user",
            )
            # ApplicationContext predates tenant-scoped session keys. Keep
            # the composite key here so equal session IDs in two tenants do
            # not collide.
            self.application._sessions[key] = session  # type: ignore[attr-defined,index]
            self._sessions[key] = session
        elif session.user_id != request.user_id:
            raise ValueError("session identity belongs to another user")

        existing = session.get_run(run_id)
        if existing is not None and not existing.closed:
            return existing
        # Start 与 Resume 共用接纳时记录的 workspace — 之后的改绑只影响
        # 下一次接纳。仅历史记录缺字段（或直接 create_run）才回落到
        # 当前会话绑定。
        from .run_projector import request_animation, request_model_configuration, request_workspace_root, request_writing

        admitted = self._admission_snapshot(request, run_id)
        recorded_root = request_workspace_root(admitted) if admitted is not None else None
        explicit_root = str(getattr(request, "workspace_root", "") or "")
        if recorded_root is not None:
            workspace = Path(recorded_root).resolve() if recorded_root else None
        elif explicit_root:
            workspace = Path(explicit_root).resolve()
        else:
            workspace = self._run_workspace(request, run_id)
        from agent.runtime_context import RunContext

        context = session.create_run(
            run_id,
            # The Service boundary owns an explicit workspace root.  Passing
            # it here is mandatory: omitting it silently routes the Runtime
            # to the legacy process-global filesystem facade.
            workspace=workspace,
            request_id=request.request_id,
            writer_id=self.writer_id,
            takeover_writer=takeover_writer,
            worker_lease=True,
        )
        if admitted is not None:
            context.model_configuration = request_model_configuration(admitted)
            context.animation = request_animation(admitted)
            context.writing = request_writing(admitted)
        # Resume requests have no start metadata. Reuse the original surface's
        # tool permissions even after restarting the service.
        if isinstance(request, StartRunRequest):
            context.chat_only = request.metadata.get("chat_only") is True
        elif admitted is not None:
            from .run_projector import _request_record

            context.chat_only = _request_record(admitted)["metadata"].get("chat_only") is True
        if (isinstance(request, StartRunRequest) and request.origin_planet == "sun"
                and request.user_utterance and not context.chat_only):
            from agent.work_item_chat import WorkItemChat

            context.work_item_chat = WorkItemChat(
                self._store, request.tenant_id, request.user_id, run_id, request.request_text,
                plan_request=request.metadata.get("project_plan"),
                research_request=request.metadata.get("project_research"),
            )
        context.agent_profile = dict(
            (getattr(request, "metadata", None) or {}).get("agent_profile") or {}
        )
        context.context_refs = tuple(
            getattr(request, "context_refs", ()) or ()
        )
        context.delegation_depth = int(
            (getattr(request, "metadata", None) or {}).get("delegation_depth", 0)
            or 0
        )
        return context

    def session_workspace(self, tenant_id: str, session_id: str) -> Path | None:
        """Resolved workspace for a session — bound folder, else factory root."""
        root = self.workspace_for_run(tenant_id, session_id, "") or self.workspace_root
        return root.resolve() if root is not None else None

    def run_workspace(
        self, tenant_id: str, session_id: str, run_id: str
    ) -> Path | None:
        """Per-run workspace resolution — the registered callable sees the
        real run_id (per-run roots) and returns None when unbound, in which
        case the factory root applies."""
        root = self.workspace_for_run(tenant_id, session_id, run_id) or self.workspace_root
        return root.resolve() if root is not None else None

    def _run_workspace(
        self, request: StartRunRequest | ResumeRunRequest, run_id: str
    ) -> Path | None:
        return self.run_workspace(request.tenant_id, request.session_id, run_id)

    def _admission_snapshot(
        self, request: StartRunRequest | ResumeRunRequest, run_id: str
    ) -> RunReadSnapshot | None:
        from agent.runtime_store.errors import DurableStoreError, StoreErrorCode

        try:
            return self._store.read_run_snapshot(
                request.tenant_id,
                run_id,
                session_id=request.session_id,
            )
        except DurableStoreError as error:
            if error.code != StoreErrorCode.RUN_NOT_FOUND:
                raise
            # Direct create_run without a reservation (unit tests, tools).
            return None

    def release_run(self, run: RunContext) -> None:
        if not run.closed:
            run.close()

    def close(self) -> None:
        if self._closed:
            return
        if self._application is not None:
            self._application.close()
        self._sessions.clear()
        self._closed = True


__all__ = ["ServiceContextFactory"]
