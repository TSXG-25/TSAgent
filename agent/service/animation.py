"""Neptune's built-in style catalog and local animation render command."""

from __future__ import annotations

import hashlib
import json
import shlex
import shutil
import sys
from dataclasses import asdict
from pathlib import Path

from agent.skills import SKILLS_DIR

from .contracts import AnimationSettings, AnimationWork
from .errors import AgentServiceError, ServiceErrorCode


_SKILL = SKILLS_DIR / "code-animation-prompts"
_RENDERER = _SKILL / "scripts" / "render_video.py"


def missing_render_dependencies() -> list[str]:
    missing = []
    if shutil.which("ffmpeg") is None:
        missing.append("ffmpeg")
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        missing.append("playwright")
    else:
        with sync_playwright() as playwright:
            if not Path(playwright.chromium.executable_path).is_file():
                missing.append("chromium")
    return missing


def prepare_animation(
    settings: AnimationSettings, request_text: str, run_id: str, workspace_root: Path,
) -> tuple[AnimationWork, str]:
    catalog = json.loads((_SKILL / "references" / "catalog.json").read_text(encoding="utf-8"))
    style = next((entry for entry in catalog["entries"] if entry["id"] == settings.style_id), None)
    if style is None:
        raise AgentServiceError(ServiceErrorCode.INVALID_REQUEST, f"unknown animation style: {settings.style_id}")
    missing = missing_render_dependencies()
    if missing:
        raise AgentServiceError(ServiceErrorCode.INVALID_REQUEST, "missing animation render dependencies: " + ", ".join(missing))

    directory = f"animations/{hashlib.sha256(run_id.encode()).hexdigest()[:16]}"
    work = AnimationWork(
        **asdict(settings),
        style_name=style["name"],
        source_path=f"{directory}/animation.html",
        video_path=f"{directory}/animation.mp4",
        workspace_root=str(workspace_root),
    )
    command = shlex.join([
        sys.executable, str(_RENDERER), work.source_path,
        "--output", work.video_path,
        "--duration", str(settings.duration_seconds),
        "--width", str(settings.width), "--height", str(settings.height),
    ])
    notes = (_SKILL / style["file"]).read_text(encoding="utf-8")
    prompt = (
        f"制作动画视频。用户内容：\n{request_text}\n\n"
        f"采用 {style['id']} {style['name']}，时长 {settings.duration_seconds} 秒，"
        f"尺寸 {settings.width}×{settings.height}，30 fps。\n"
        f"必须交付两个文件：{work.source_path} 和 {work.video_path}。"
        "先在工作区写可独立运行的 HTML 动画，提供 window.renderAt(t)，t 为秒。"
        "动画在 ?export=1 时只由 renderAt 推进画面，使用本地资源。\n"
        "再用 shell 执行以下渲染命令，timeout 设为 180，"
        f'output_paths 填 ["{work.video_path}"]：\n{command}\n'
        "只有实际渲染成功才报告 MP4 已完成。\n\n"
        f"风格参考（按上面的交付方式使用）：\n{notes}"
    )
    return work, prompt
