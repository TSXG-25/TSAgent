"""Run one approved coding attempt and verify its Git candidate."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import sys
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any

from agent.interruption import CancellationCoordinator, CancellationSafetyClass, SafeCancellationBoundary
from agent.interruption.view import CancellationView, RunInterruptionRequested, await_interruptibly
from agent.runtime_store.contracts import WorkItemVerificationRecord
from agent.runtime_store.errors import DurableStoreError, StoreErrorCode
from agent.security import is_sensitive_path, redact_sensitive_text

if TYPE_CHECKING:
    from agent.runtime_store.view import DurableRuntimeStoreView


CODEX_TIMEOUT_SECONDS = 30 * 60
VERIFICATION_TIMEOUT_SECONDS = 15 * 60
# Host variables the verifier may inherit; everything else (tokens, cloud
# credentials) stays out of unreviewed candidate code.
_VERIFICATION_ENV_KEYS = ("HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR")


@dataclass(frozen=True)
class CodexWorkItemAttempt:
    task_id: str
    original_text: str
    goal: str
    repository_root: str
    base_commit: str
    allowed_paths: tuple[str, ...]
    verification_command: str
    worktree_path: str


class WorkItemExecutionError(RuntimeError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


@asynccontextmanager
async def _process(*argv: str, cwd: Path, env: dict[str, str] | None = None):
    process = await asyncio.create_subprocess_exec(
        *argv, cwd=cwd, env=env, start_new_session=True, limit=1_048_576,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        yield process
    except BaseException:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        await process.communicate()
        raise


async def _git(root: Path, *args: str) -> bytes:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    async with _process("git", "--literal-pathspecs", "-c", "core.hooksPath=/dev/null", *args, cwd=root, env=env) as process:
        stdout, stderr = await process.communicate()
        if process.returncode != 0:
            raise WorkItemExecutionError("GIT_FAILED", stderr.decode(errors="replace").strip())
        return stdout


async def inspect_repository(registered_path: str) -> tuple[str, str]:
    path = Path(registered_path).expanduser().resolve()
    top = Path((await _git(path, "rev-parse", "--show-toplevel")).decode().strip()).resolve()
    if top != path:
        raise WorkItemExecutionError("NOT_REPOSITORY_ROOT", "choose the Git repository's root directory")
    commit = (await _git(path, "rev-parse", "--verify", "HEAD^{commit}")).decode().strip()
    return str(path), commit


async def _add_worktree(stack: AsyncExitStack, repository: Path, path: Path, commit: str) -> None:
    await _git(repository, "worktree", "add", "--detach", str(path), commit)
    stack.push_async_callback(_git, repository, "worktree", "remove", "--force", str(path))


def _append_codex_event(view: DurableRuntimeStoreView, sequence: str, payload: dict[str, Any]) -> None:
    view.store.append_event(
        view.tenant_id, view.session_id, view.run_id,
        event_id=f"codex:{view.run_id}:{sequence}", event_type="codex_event", timestamp=_timestamp(),
        payload=payload, run_revision=view.head().current_revision,
        expected_store_generation=view.store_generation,
    )


def _event_payload(event: dict[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {"type": event["type"]}
    for field in ("thread_id", "message"):
        if isinstance(event.get(field), str):
            payload[field] = redact_sensitive_text(event[field])[:4000]
    item = event.get("item")
    if isinstance(item, dict):
        payload["item"] = {
            field: redact_sensitive_text(item[field])[:4000]
            for field in ("id", "type", "status", "command", "text", "aggregated_output")
            if isinstance(item.get(field), str) and (field != "text" or item.get("type") == "agent_message")
        }
        if isinstance(item.get("exit_code"), int):
            payload["item"]["exit_code"] = item["exit_code"]
    return payload


async def _codex(
    view: DurableRuntimeStoreView, cancellation: CancellationView, attempt: CodexWorkItemAttempt,
    root: Path, scratch: Path,
) -> str:
    cancellation.raise_if_requested(SafeCancellationBoundary.BEFORE_TOOL, CancellationSafetyClass.BOUNDARY_ONLY)
    prompt = (
        f"原始想法：{attempt.original_text}\n确认的目标：{attempt.goal}\n"
        f"允许修改的路径：{', '.join(attempt.allowed_paths)}\n"
        f"验收命令：{attempt.verification_command}\n"
        "请在当前代码副本完成修改。候选提交和最终核验由 TSAgent 执行。"
    )
    shell_env = {**_offline_environment(root, scratch / "runtime.db"), "TMPDIR": str(scratch)}
    settings = ", ".join(f"{key}={json.dumps(value, ensure_ascii=False)}" for key, value in shell_env.items())
    async with _process(
        "codex", "--ask-for-approval", "never",
        "-c", f"sandbox_workspace_write.writable_roots=[{json.dumps(str(scratch), ensure_ascii=False)}]",
        "-c", "sandbox_workspace_write.exclude_slash_tmp=true",
        "-c", "sandbox_workspace_write.exclude_tmpdir_env_var=true",
        "-c", "sandbox_workspace_write.network_access=false",
        "-c", f"shell_environment_policy.set={{{settings}}}",
        "exec", "--json", "--ignore-user-config",
        "--sandbox", "workspace-write", "--cd", str(root), "-", cwd=root,
    ) as process:
        async def collect() -> tuple[str, str, bytes]:
            assert process.stdin is not None and process.stdout is not None and process.stderr is not None
            stderr = asyncio.create_task(process.stderr.read())
            try:
                process.stdin.write(prompt.encode())
                try:
                    await process.stdin.drain()
                except (BrokenPipeError, ConnectionResetError):
                    # The exit receipt is authoritative when exec stops before reading the prompt.
                    pass
                process.stdin.close()
                terminal = answer = ""
                sequence = 0
                async for line in process.stdout:
                    try:
                        event = json.loads(line)
                        if not isinstance(event, dict) or not isinstance(event.get("type"), str):
                            raise ValueError("expected a typed event object")
                    except ValueError as error:
                        raise WorkItemExecutionError("CODEX_PROTOCOL_ERROR", "invalid Codex JSONL event") from error
                    sequence += 1
                    payload = _event_payload(event)
                    _append_codex_event(view, str(sequence), payload)
                    event_type = event["type"]
                    if event_type in ("turn.completed", "turn.failed"):
                        terminal = event_type
                    item = payload.get("item", {})
                    if event_type == "item.completed" and item.get("type") == "agent_message":
                        answer = item.get("text", "")
                await process.wait()
                return terminal, answer, await stderr
            finally:
                stderr.cancel()
                await asyncio.gather(stderr, return_exceptions=True)

        try:
            terminal, answer, stderr = await await_interruptibly(
                collect(), view=cancellation, timeout=CODEX_TIMEOUT_SECONDS,
            )
        except TimeoutError as error:
            raise WorkItemExecutionError(
                "CODEX_TIMEOUT", f"Codex did not finish within {CODEX_TIMEOUT_SECONDS} seconds",
            ) from error
        _append_codex_event(view, "exit", {"type": "process.exited", "exit_code": process.returncode})
        if process.returncode != 0 or terminal != "turn.completed":
            detail = stderr.decode(errors="replace").strip()
            raise WorkItemExecutionError(
                "CODEX_FAILED", f"Codex exited {process.returncode}, {terminal or 'missing terminal event'}\n{detail}",
            )
        return answer


def _changed_files(raw: bytes) -> dict[str, str]:
    entries = raw.decode().split("\x00")[:-1]
    return {path: status for status, path in zip(entries[::2], entries[1::2], strict=True)}


def _in_scope(path: str, allowed_paths: tuple[str, ...]) -> bool:
    return any(PurePosixPath(path).is_relative_to(allowed) for allowed in allowed_paths)


def _verification_file(path: str, command: str) -> bool:
    file = PurePosixPath(path)
    return (
        any(part in {"test", "tests", "__tests__"} for part in file.parts)
        or file.name.startswith("test_")
        or ".test." in file.name or ".spec." in file.name
        or file.name in {"conftest.py", "pytest.ini", "pyproject.toml", "setup.cfg", "Makefile", "package.json"}
        or path in command
    )


async def _change_evidence(
    root: Path, base: str, candidate: str, files: dict[str, str], command: str,
) -> dict[str, Any]:
    previews: dict[str, str] = {}
    remaining = 20_000
    truncated = False
    for path in files:
        if not remaining:
            truncated = True
            break
        if is_sensitive_path(path):
            continue
        contents = await _git(root, "diff", "--no-ext-diff", "--no-textconv", "--no-renames", base, candidate, "--", path)
        diff = redact_sensitive_text(contents.decode(errors="replace"))
        preview = diff[:min(remaining, 4000)]
        previews[path] = preview
        remaining -= len(preview)
        truncated |= len(preview) != len(diff)
    return {
        "git": True,
        "agent_files": list(files),
        "added": [path for path, status in files.items() if status == "A"],
        "deleted": [path for path, status in files.items() if status == "D"],
        "modified": [path for path, status in files.items() if status not in {"A", "D"}],
        "verification_files": [path for path in files if _verification_file(path, command)],
        "diff": previews,
        "diff_truncated": truncated,
    }


def _offline_environment(root: Path, database: Path) -> dict[str, str]:
    return {
        "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}",
        "PYTHONPATH": "",
        "TSAGENT_RUNTIME_DB": str(database),
        "TSAGENT_WORKSPACE_ROOT": str(root),
        "OPENAI_API_KEY": "",
        "LLM_API_KEY": "",
        "P2_SECONDARY_API_KEY": "",
        "TSAGENT_LLM_PROVIDER": "ollama",
        "OLLAMA_BASE_URL": "http://127.0.0.1:1/v1",
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
    }


async def _verify(
    root: Path, command: str, cancellation: CancellationView,
) -> tuple[int, str]:
    from agent.sandbox import verification_shell_argv

    env = {key: os.environ[key] for key in _VERIFICATION_ENV_KEYS if key in os.environ}
    env.update(_offline_environment(root, root / ".tsagent" / "runtime.db"))
    argv = await asyncio.to_thread(verification_shell_argv, command, root)
    cancellation.raise_if_requested(SafeCancellationBoundary.BEFORE_TOOL, CancellationSafetyClass.BOUNDARY_ONLY)
    async with _process(*argv, cwd=root, env=env) as process:
        try:
            stdout, stderr = await await_interruptibly(
                process.communicate(), view=cancellation, timeout=VERIFICATION_TIMEOUT_SECONDS,
            )
        except TimeoutError as error:
            raise WorkItemExecutionError(
                "VERIFICATION_TIMEOUT", f"verification did not finish within {VERIFICATION_TIMEOUT_SECONDS} seconds",
            ) from error
        assert process.returncode is not None
        return process.returncode, redact_sensitive_text((stdout + stderr).decode(errors="replace"))[-6000:]


async def _execute_attempt(
    view: DurableRuntimeStoreView, cancellation: CancellationView, attempt: CodexWorkItemAttempt,
) -> tuple[WorkItemVerificationRecord, str, dict[str, Any], str]:
    repository = Path(attempt.repository_root)
    edit = Path(attempt.worktree_path)
    async with AsyncExitStack() as stack:
        edit.parent.mkdir(parents=True, exist_ok=True)
        scratch = Path(stack.enter_context(TemporaryDirectory(prefix=f"{edit.name}-scratch-", dir=edit.parent)))
        await _add_worktree(stack, repository, edit, attempt.base_commit)
        answer = await _codex(view, cancellation, attempt, edit, scratch)
        if (await _git(edit, "rev-parse", "HEAD")).decode().strip() != attempt.base_commit:
            raise WorkItemExecutionError("CODEX_MOVED_HEAD", "Codex moved the worktree off the approved base")
        await _git(edit, "add", "--all", "--", ".")
        files = _changed_files(await _git(edit, "diff", "--cached", "--no-renames", "--name-status", "-z", attempt.base_commit, "--"))
        outside = [path for path in files if not _in_scope(path, attempt.allowed_paths)]
        if outside:
            raise WorkItemExecutionError("WORK_ITEM_SCOPE_VIOLATION", ", ".join(outside))
        if not files:
            raise WorkItemExecutionError("WORK_ITEM_NO_CHANGES", "Codex produced no Git changes")
        await _git(
            edit, "-c", "user.name=TSAgent", "-c", "user.email=tsagent@localhost",
            "-c", "commit.gpgsign=false", "commit", "-m", f"Work item {attempt.task_id} Run {view.run_id}",
        )
        candidate = (await _git(edit, "rev-parse", "HEAD")).decode().strip()
        await _git(repository, "branch", f"item/{attempt.task_id}/{view.run_id}", candidate)
        evidence = await _change_evidence(edit, attempt.base_commit, candidate, files, attempt.verification_command)

        verification_root = edit.with_name(f"{edit.name}-check")
        await _add_worktree(stack, repository, verification_root, candidate)
        exit_code, output = await _verify(verification_root, attempt.verification_command, cancellation)
        receipt = WorkItemVerificationRecord(
            view.run_id, attempt.base_commit, candidate, attempt.verification_command, exit_code, _timestamp(),
        )
    return receipt, answer, evidence, output


async def execute_work_item(view: DurableRuntimeStoreView, attempt: CodexWorkItemAttempt) -> None:
    cancellation = CancellationView(
        view.store, tenant_id=view.tenant_id, session_id=view.session_id, run_id=view.run_id,
    )
    try:
        view.transition_run_with_event(
            run_status="RUNNING", expected_status="CREATED", event_id=f"run-started:{view.run_id}",
            event_type="run_started", timestamp=_timestamp(), payload={"request_id": view.request_id},
        )
        try:
            receipt, answer, changes, output = await _execute_attempt(view, cancellation, attempt)
        except (WorkItemExecutionError, OSError) as error:
            code = error.code if isinstance(error, WorkItemExecutionError) else "EXECUTION_ENVIRONMENT_UNAVAILABLE"
            detail = redact_sensitive_text(str(error))[:4000]
            view.transition_run_with_event(
                run_status="FAILED_TERMINAL", expected_status="RUNNING", event_id=f"run-failed:{view.run_id}",
                event_type="run_failed", timestamp=_timestamp(),
                payload={"failure_code": code, "failure_class": "execution", "failure_detail": detail},
                run_output={"text": detail, "evidence_ids": [], "artifact_ids": []},
            )
            return

        passed = receipt.exit_code == 0
        payload = {
            "candidate_commit": receipt.candidate_commit,
            "base_commit": receipt.base_commit,
            "exit_code": receipt.exit_code,
            "continuation": {
                "workspace_changes": changes,
                "observations": [{
                    "tool": "shell", "input": {"cmd": redact_sensitive_text(receipt.command)},
                    "result": {"ok": passed, "content": output},
                }],
            },
        }
        if not passed:
            payload.update(failure_code="WORK_ITEM_VERIFICATION_FAILED", failure_class="verification", failure_detail=output)
        summary = f"独立核验{'通过' if passed else '失败'}（退出码 {receipt.exit_code}）。候选提交 {receipt.candidate_commit}。"
        view.transition_run_with_event(
            run_status="COMPLETED" if passed else "FAILED_TERMINAL", expected_status="RUNNING",
            event_id=f"work-item-verified:{view.run_id}", event_type="run_completed" if passed else "run_failed",
            timestamp=_timestamp(), payload=payload, work_item_verification=(attempt.task_id, receipt),
            run_output={"text": "\n\n".join(part for part in (summary, answer, output) if part), "evidence_ids": [], "artifact_ids": []},
        )
    except (RunInterruptionRequested, DurableStoreError) as error:
        # A cancel can win between a subprocess exit and publication.
        if isinstance(error, DurableStoreError) and error.code is not StoreErrorCode.REVISION_CONFLICT:
            raise
        interruption = cancellation.current()
        if interruption is None:
            raise
        CancellationCoordinator(view.store).mark_safe_to_interrupt(
            tenant_id=view.tenant_id, session_id=view.session_id, run_id=view.run_id,
            request_id=interruption.intent.request_id, writer_id=view.writer_id, fence_token=view.fence_epoch,
        )
