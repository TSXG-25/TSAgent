"""Stable error classification for Runtime recovery decisions.

Some failures are deterministic boundary violations or unavailable required
capabilities.  Replanning them only repeats the same failure and burns LLM
budget, so they must be visible to Runtime as non-retriable facts.
"""

from __future__ import annotations

from agent.failure.taxonomy import FailureCode


class StaleFrame(PermissionError):
    """The desktop changed after observation. Re-observe before another input."""


class ModelOutputError(ValueError):
    """The model answer violates the current output contract."""

    code = "MODEL_OUTPUT_INVALID"


class ProviderError(RuntimeError):
    """A failure originating at the LLM boundary, preserving its category."""

    def __init__(self, message: str, cause: Exception) -> None:
        super().__init__(message)
        self.code = classify_execution_error(cause) or "PROVIDER_UNAVAILABLE"


NON_RETRIABLE_CODES = frozenset({
    FailureCode.EXECUTION_ENVIRONMENT_UNAVAILABLE.value,
    "PROTECTED_INTERNAL_PATH",
    "UNSUPPORTED_BINARY",
    "IDENTITY_MISMATCH",
    "RESEARCH_TOOL_UNAVAILABLE",
    "UNKNOWN_TOOL",
    "UNSUPPORTED_CAPABILITY",
    "UNVERIFIED_EFFECT",
    "FILE_OPERATION_FAILED",
    "FILE_WRITE_UNVERIFIED",
    "FILE_OPERATION_UNVERIFIED",
    "EMPTY_WRITE_CONTENT",
    "PRESERVATION_VIOLATION",
    # Provider outage is not a planning problem. A separate retry/failover
    # policy may handle it, but Planner replan must not repeat the same call.
    "PROVIDER_UNAVAILABLE",
})


def classify_execution_error(error: object) -> str:
    """Map tool/compiler text to a stable non-retriable error code."""
    if isinstance(error, StaleFrame):
        return "STALE_FRAME"
    if isinstance(error, ProviderError):
        return error.code
    text = str(error or "")
    upper = text.upper()
    for code in NON_RETRIABLE_CODES:
        if code in upper:
            return code
    if "COMMAND_NONZERO_EXIT" in upper:
        return "COMMAND_NONZERO_EXIT"
    if "BROWSER_URL_BLOCKED" in upper:
        return "BROWSER_URL_BLOCKED"
    if "网络搜索功能不可用" in text or "未找到关于" in text:
        return "RESEARCH_TOOL_UNAVAILABLE"
    if "无法解码文件" in text or "请确保文件是文本格式" in text:
        return "UNSUPPORTED_BINARY"
    if "OFFICE 二进制" in text or "OFFICE BINARY" in upper:
        return "UNSUPPORTED_BINARY"
    if "UNKNOWN_TOOL" in upper or "未找到工具" in text or "工具不存在" in text:
        return "UNKNOWN_TOOL"
    error_type = type(error).__name__.upper()
    if isinstance(error, TimeoutError) or "TIMEOUT" in error_type or "TIMED OUT" in upper or "超时" in text:
        return "PROVIDER_TIMEOUT"
    if "所有 LLM 提供商均不可用" in text or "PROVIDER_UNAVAILABLE" in upper:
        return "PROVIDER_UNAVAILABLE"
    if (
        "CONNECTION" in upper
        or "NETWORK" in upper
        or "DNS" in upper
        or "连接" in text
        or "网络" in text
    ):
        return "PROVIDER_NETWORK"
    if (
        "RESPONSE_FORMAT" in upper
        or "BAD REQUEST" in upper
        or "INVALID REQUEST" in upper
        or "STATUS CODE 400" in upper
        or "HTTP 400" in upper
    ):
        return "PROVIDER_REQUEST_INVALID"
    return ""


def is_non_retriable(code: str) -> bool:
    return str(code or "") in NON_RETRIABLE_CODES


def stable_error_message(error: object, *, fallback: str = "operation failed") -> str:
    """Return a non-empty, sanitized diagnostic for exceptions with empty str()."""
    message = str(error or "").strip()
    if message:
        return message
    return f"{type(error).__name__}: {fallback}"


__all__ = [
    "NON_RETRIABLE_CODES",
    "classify_execution_error",
    "is_non_retriable",
    "stable_error_message",
]
