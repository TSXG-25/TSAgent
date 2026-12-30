"""Play and review an imported Lantern build. Only the project driver dispatches coding."""
import asyncio
import logging
from io import BytesIO
from pathlib import Path

from PIL import Image

from agent.desktop import local_vision
from agent.local_qwen import metrics
from agent.visual_review import exclusive_lock as exclusive_trial, save_json_atomic as save, sha256_bytes as digest


async def check_vision():
    image = Image.new("RGB", (224, 224), "blue")
    buf = BytesIO()
    image.save(buf, "PNG")
    reply, usage = await local_vision(
        buf.getvalue(), "image/png", "Which color fills the image? Return JSON with key color.",
        stage="preflight", schema={"type": "object", "properties": {"color": {"enum": ["red", "blue", "green", "yellow"]}},
                "required": ["color"], "additionalProperties": False},
    )
    if reply["color"] != "blue":
        raise RuntimeError("Qwen failed the image check; no coding attempt started")
    return usage
