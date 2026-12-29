"""Read Codex account windows without starting a thread or consuming a reset credit."""
import asyncio
import json
import os
import re
import shutil
import subprocess
from functools import lru_cache
import time
from typing import Any
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


_BUNDLED_CODEX = (
    "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex",
    "/Applications/Codex.app/Contents/Resources/codex",
)
EMPTY_API_KEYS = dict.fromkeys((
    "OPENAI_API_KEY", "LLM_API_KEY", "P2_SECONDARY_API_KEY",
    "DEEPSEEK_API_KEY", "OGROUTER_API_KEY", "TAVILY_API_KEY",
), "")


def codex_binary() -> str:
    return _select_codex(os.getenv("TSAGENT_CODEX_BIN", ""), os.getenv("PATH", ""))


@lru_cache(maxsize=8)
def _select_codex(override: str, path: str) -> str:
    if override:
        return override
    installed = shutil.which("codex", path=path)
    seen: set[Path] = set()
    versions = {}
    for candidate in (installed, *_BUNDLED_CODEX):
        if not candidate or not os.path.isfile(candidate) or not os.access(candidate, os.X_OK):
            continue
        resolved = Path(candidate).resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        try:
            output = subprocess.run(
                [candidate, "--version"], stdin=subprocess.DEVNULL, capture_output=True,
                timeout=2, text=True, errors="replace", env={**os.environ, **EMPTY_API_KEYS},
            ).stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            output = ""
        match = re.fullmatch(r"codex-cli (\d+)\.(\d+)\.(\d+)(?:-([\w.-]+))?(?:\+[\w.-]+)?", output)
        if not match:
            # A PATH wrapper (including an offline test double) takes precedence.
            if candidate == installed:
                return candidate
            continue
        pre = match[4]
        suffix = tuple((0, int(x)) if x.isdigit() else (1, x) for x in pre.split(".")) if pre else ()
        versions[candidate] = (int(match[1]), int(match[2]), int(match[3]), not pre, suffix)
    return max(versions, key=versions.__getitem__, default="codex")


@dataclass(frozen=True)
class CodexQuotaWindow:
    """One Codex rate-limit window from a sampled snapshot (H2)."""

    name: str
    remaining_pct: float
    resets_at: str = ""


@dataclass(frozen=True)
class CodexQuotaSnapshot:
    """H2: Point-in-time Codex quota snapshot with explicit sampling timestamp."""

    sampled_at: str
    windows: tuple[CodexQuotaWindow, ...]


@dataclass(frozen=True)
class QuotaGateResult:
    """Result of pre-dispatch H2 Codex quota gate."""

    allowed: bool
    reason: str
    sampled_at: str
    min_window_remaining_pct: float | None = None
    effective_remaining_pct: float | None = None


def load_codex_quota_snapshot(path: Path) -> CodexQuotaSnapshot:
    """Load a Codex quota snapshot JSON file; raises ValueError on unreadable/invalid schema."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"无法读取 Codex 额度快照（{path}）：{exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError("Codex 额度快照格式错误")
    sampled_at = str(raw.get("sampled_at") or "").strip()
    raw_windows = raw.get("windows")
    if not sampled_at or not isinstance(raw_windows, list) or not raw_windows:
        raise ValueError("Codex 额度快照缺少 sampled_at 或 windows")
    windows: list[CodexQuotaWindow] = []
    for entry in raw_windows:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            raise ValueError("Codex 额度窗口条目无效")
        pct = entry.get("remaining_pct")
        if not isinstance(pct, (int, float)) or isinstance(pct, bool) or not (0.0 <= float(pct) <= 100.0):
            raise ValueError(f"窗口 {entry.get('name')} 的 remaining_pct 无效")
        windows.append(CodexQuotaWindow(
            name=entry["name"].strip(),
            remaining_pct=float(pct),
            resets_at=str(entry.get("resets_at") or ""),
        ))
    return CodexQuotaSnapshot(sampled_at=sampled_at, windows=tuple(windows))


def check_codex_quota_gate(
    snapshot: CodexQuotaSnapshot | None,
    *,
    inflight_runs: int = 0,
    min_remaining_pct: float = 50.0,
    per_inflight_pct: float = 5.0,
    read_error: str = "",
) -> QuotaGateResult:
    """H2: Pause new coding dispatch when quota cannot be read or remaining < threshold."""
    if snapshot is None:
        detail = read_error or "未获取到有效快照"
        return QuotaGateResult(
            allowed=False,
            reason=f"Codex 额度快照不可读，已暂停新派工（采样时间：未知；原因：{detail}）",
            sampled_at="未知",
        )
    worst = min(snapshot.windows, key=lambda w: w.remaining_pct)
    effective = max(0.0, worst.remaining_pct - max(0, inflight_runs) * per_inflight_pct)
    if effective < min_remaining_pct:
        return QuotaGateResult(
            allowed=False,
            reason=(
                f"Codex 剩余额度不足（窗口 {worst.name} 剩余 {worst.remaining_pct:.1f}%，"
                f"在途 {inflight_runs} 项折算后 {effective:.1f}% < 保留阈值 {min_remaining_pct:.0f}%，"
                f"采样时间：{snapshot.sampled_at}），已暂停新派工"
            ),
            sampled_at=snapshot.sampled_at,
            min_window_remaining_pct=worst.remaining_pct,
            effective_remaining_pct=effective,
        )
    return QuotaGateResult(
        allowed=True,
        reason=f"Codex 额度充足（最低窗口 {worst.name} {worst.remaining_pct:.1f}%，采样时间：{snapshot.sampled_at}）",
        sampled_at=snapshot.sampled_at,
        min_window_remaining_pct=worst.remaining_pct,
        effective_remaining_pct=effective,
    )


def account_snapshot(response: dict, now: int) -> CodexQuotaSnapshot:
    buckets = response.get("rateLimitsByLimitId")
    account = buckets.get("codex") if buckets else response.get("rateLimits")
    windows = []
    for name in ("primary", "secondary"):
        window = (account or {}).get(name)
        if window:
            used = window["usedPercent"]
            if type(used) not in (float, int) or not 0 <= used <= 100:
                raise ValueError("Codex 返回了无效额度")
            windows.append(CodexQuotaWindow(name, 100 - used, str(window.get("resetsAt") or "")))
    if not windows:
        raise ValueError("未获取到 Codex 账户窗口")
    return CodexQuotaSnapshot(datetime.fromtimestamp(now, timezone.utc).isoformat(), tuple(windows))


async def _query(method: str, timeout: int) -> list[dict[str, Any]]:
    process = await asyncio.create_subprocess_exec(
        await asyncio.to_thread(codex_binary), "app-server", "--listen", "stdio://", stdin=asyncio.subprocess.PIPE,
        env={**os.environ, **EMPTY_API_KEYS},
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, limit=4 * 1024 * 1024)
    assert process.stdin and process.stdout
    writer, reader = process.stdin, process.stdout

    async def request(method, **fields):
        writer.write((json.dumps({"method": method, **fields}) + "\n").encode())
        await writer.drain()
        if "id" not in fields:
            return
        while line := await reader.readline():
            reply = json.loads(line)
            if reply.get("id") == fields["id"]:
                if "error" in reply:
                    raise RuntimeError(f"{method} failed ({reply['error']['code']})")
                return reply["result"]
        raise RuntimeError(f"Codex stopped during {method}")

    try:
        async with asyncio.timeout(timeout):
            await request("initialize", id=1, params={"clientInfo": {"name": "aelia", "version": "4E"}})
            await request("initialized")
            pages: list[dict[str, Any]] = []
            params: dict[str, str] = {}
            while True:
                data = await request(method, id=2 + len(pages), params=params)
                pages.append(data)
                if not data.get("nextCursor"):
                    return pages
                params = {"cursor": data["nextCursor"]}
    finally:
        writer.close()
        if process.returncode is None:
            process.terminate()
        await process.wait()


async def read_limits() -> CodexQuotaSnapshot:
    [data] = await _query("account/rateLimits/read", 25)
    return account_snapshot(data, int(time.time()))


async def list_models() -> list[dict[str, Any]]:
    pages = await _query("model/list", 15)
    return [
        {"id": model["id"], "is_default": model["isDefault"],
         "supported_reasoning_efforts": [option["reasoningEffort"] for option in model["supportedReasoningEfforts"]]}
        for page in pages for model in page["data"] if not model.get("hidden")
    ]
