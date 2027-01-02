"""Read a curated local catalog and bind approved redistributable files to a Work attempt."""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import re
from pathlib import Path
from typing import Literal

from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from agent.security import is_sensitive_path

FILE_LIMIT = 10 * 1024**2
TOTAL_LIMIT = 30 * 1024**2
FORMATS = {".png", ".jpg", ".jpeg", ".webp", ".glb", ".gltf", ".bin", ".ogg", ".wav",
           ".ttf", ".otf", ".woff2", ".txt"}


class Asset(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, str_min_length=1, extra="forbid")
    source: str
    description: str
    license: Literal["CC0-1.0", "CC-BY-4.0"]
    redistribute: StrictBool
    entry: str
    dependencies: list[str] = Field(default_factory=list)
    attribution: str
    preview: str | None = None


def _file(root: Path, name: str) -> bytes:
    path = root / name
    if (not re.fullmatch(r'[\w -][\w ./-]*', name) or Path(name).as_posix() != name
            or any(part.startswith(".") or part.lower() in {"references", "node_modules", "cache"}
                   for part in Path(name).parts) or is_sensitive_path(name)
            or path.suffix.lower() not in FORMATS or path.resolve() != path or not path.is_file()):
        raise ValueError(f"文件缺失或路径/格式未授权 {name}")
    size = path.stat().st_size
    if size > FILE_LIMIT:
        raise ValueError(f"{name} 增量 {size} B 超过单文件限额，请选轻量版或另行确认")
    return path.read_bytes()


def _pack(root: Path, key: str) -> tuple[dict, dict[str, bytes]]:
    if not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,63}', key):
        raise ValueError("素材 ID 无效")
    folder = root / key
    meta = folder / "asset.json"
    if meta.resolve() != meta or not meta.is_file() or meta.stat().st_size > 65536:
        raise ValueError("清单路径无效")
    try:
        spec = Asset.model_validate_json(meta.read_bytes())
    except ValueError:
        raise ValueError("许可、署名或清单字段不完整或不支持") from None
    if not spec.redistribute or spec.preview in [spec.entry, *spec.dependencies]:
        raise ValueError("未明确允许分发或混入预览")
    prefix = f"assets/{key}/"
    notice = f"{spec.source}\n{spec.license}\n{spec.attribution}\n".encode()
    files = {prefix + "CREDITS.txt": notice}
    total = len(notice)
    for name in [spec.entry, *spec.dependencies]:
        dest = prefix + name
        if dest.casefold() in {x.casefold() for x in files}:
            raise ValueError("重复路径")
        data = _file(folder, name)
        files[dest] = data
        total += len(data)
        if total > TOTAL_LIMIT:
            raise ValueError(f"增量至少 {total} B 超限，请选轻量版或另行确认")
    if spec.entry.lower().endswith(".gltf"):
        model = json.loads(files[prefix + spec.entry])
        if not isinstance(model, dict):
            raise ValueError("glTF 无效")
        for group in ("buffers", "images"):
            if not isinstance(model.get(group, []), list):
                raise ValueError("glTF 依赖格式无效")
            for part in model.get(group, []):
                if not isinstance(part, dict) or not isinstance(part.get("uri", ""), str):
                    raise ValueError("glTF 引用无效")
                uri = part.get("uri", "")
                if uri and not uri.startswith("data:") and (Path(spec.entry).parent / uri).as_posix() not in spec.dependencies:
                    raise ValueError("缺少 glTF 依赖 " + uri)
    record = dict(id=key, source=spec.source, license=spec.license, entry=prefix + spec.entry,
                  description=spec.description, size=total, preview=spec.preview,
                  files={k: hashlib.sha256(v).hexdigest() for k, v in files.items()})
    return record, files


def _visual_features(raw: bytes) -> dict:
    # Only computed properties. Never send descriptions, EXIF, OCR or preview captions.
    try:
        with Image.open(io.BytesIO(raw), formats=["PNG", "JPEG", "WEBP"]) as image:
            if image.width * image.height > 16_000_000:
                return {}
            rgb = image.convert("RGB").resize((1, 1), Image.Resampling.BOX).tobytes()
            return {"dimensions": list(image.size), "mean_rgb": list(rgb)}
    except (OSError, Image.DecompressionBombError):
        return {}


def _read_catalog(location: str) -> tuple[dict, list[str], list[tuple[str, bytes]]]:
    root = Path(location).expanduser().resolve()
    if not root.is_dir():
        return {}, ["素材库不可用，优先复用项目资源或原创制作。"], []
    catalog: dict[str, dict] = {}
    notes: list[str] = []
    previews: list[tuple[str, bytes]] = []
    for meta in sorted(root.glob("*/asset.json")):
        key = meta.parent.name
        try:
            record, files = _pack(root, key)
            sample = files[record["entry"]]
            if record["preview"]:
                preview = _file(meta.parent, record["preview"])
                if preview in files.values():
                    raise ValueError("预览与分发文件内容重复")
                sample = preview
                if len(previews) < 4:
                    previews.append((key, preview))
            record["visual"] = _visual_features(sample)
            catalog[key] = record
        except (OSError, ValueError) as error:
            notes.append(f"{key} 未纳入 · {error if isinstance(error, ValueError) else '无法读取'}")
    return catalog, notes, previews


async def catalog_for_plan(goal: str, calls: list) -> tuple[dict, list[str]]:
    from agent.project_research import review_images

    location = os.getenv("TSAGENT_ASSET_LIBRARY")
    if not location:
        return {}, []
    catalog, notes, previews = await asyncio.to_thread(_read_catalog, location)
    if previews:
        errors, board, usage = await review_images(previews, goal, asset_preview=True)
        notes.extend(errors)
        calls.extend(usage)
        for item in board:
            catalog[item["source"]].update(preview_scene=item["scene"], preview_fit=item["fit"])
    return catalog, notes


def public_capability(record: dict) -> dict:
    capability = {"format": Path(record["entry"]).suffix.lower()[1:], "size": record["size"],
                  "license": record["license"], "visual": record["visual"]}
    if "preview_fit" in record:
        capability["preview_fit"] = record["preview_fit"]
    return capability


def describe_assets(records: list[dict]) -> str:
    lines = [f"- {r['source']} · {r['license']} · +{r['size']} B · " + "、".join(f"`{f}`" for f in r["files"])
             for r in records]
    return f"### 本地素材 · 共 +{sum(r['size'] for r in records)} B\n" + "\n".join(lines)


def stage_assets(edit: Path, records: list[dict], allowed: tuple[str, ...]) -> None:
    location = os.getenv("TSAGENT_ASSET_LIBRARY")
    if not location:
        raise ValueError("确认的素材库已不可用，请更新方案")
    root = Path(location).expanduser().resolve()
    targets: dict[Path, bytes] = {}
    for approved in records:
        record, files = _pack(root, approved["id"])
        if record["files"] != approved["files"] or record["entry"] != approved["entry"]:
            raise ValueError("素材或授权已变化，请重新确认")
        for name, data in files.items():
            target = edit / name
            if (not any(Path(name).is_relative_to(p) for p in allowed)
                    or target.resolve() != target or target.exists() or target.is_symlink()):
                raise ValueError(f"素材目标越界或冲突 {name}")
            targets[target] = data
    if sum(map(len, targets.values())) > TOTAL_LIMIT:
        raise ValueError("素材总增量超限")
    for target, data in targets.items():
        target.parent.mkdir(exist_ok=True, parents=True)
        with target.open("xb") as stream:
            stream.write(data)
