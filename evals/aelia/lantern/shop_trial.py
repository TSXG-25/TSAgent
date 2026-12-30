"""Render the verified file, click the actual controls and measure each state."""
from io import BytesIO
from pathlib import Path
import subprocess
from typing import Literal

from PIL import Image, ImageChops
from pydantic import BaseModel, Field

from agent.desktop import local_vision
from agent.visual_review import save_json_atomic as save, sha256_bytes as digest
from evals.aelia.lantern.project import read

STATES = {"open": 0, "bought": 1, "saved": 3, "withdrawn": 4}


def measure(folder, transactions):
    issues = []
    frames = {}
    for name, index in STATES.items():
        data = read(folder, name + ".json")
        if data["viewport"] != [1280, 800]:
            raise ValueError("Wrong trial viewport")
        gold, bank, amount, status, disabled = transactions[index]
        expected = [gold, bank, f"下场结算预计利息 +{amount} 金（当前存款 {bank}）。",
                    f"💰 12 金 · {status}", disabled]
        if data["state"] != expected:
            issues.append(f"{name} 交易应为 {expected}，窗口读到 {data['state']}")
        if data["issues"]:
            issues.append(f"{name} 遮挡、越界或无法命中：{data['issues']}")
        frames[name] = digest((folder / (name + ".png")).read_bytes())
    if not read(folder, "left.json"):
        issues.append("点击离开后未到达战前预览")
    return dict(frames=frames, issues=issues)


def play(root: Path, folder: Path, html: bytes, transactions):
    path = folder / "play.json"
    if path.exists():
        saved = read(folder, path.name)
        if saved != dict(sha256=digest(html), **measure(folder, transactions)):
            raise ValueError("Saved playtest does not match candidate or frames")
        return saved
    folder.mkdir(exist_ok=True)
    binary = root / "ShopTrial"
    if not binary.exists():
        subprocess.run(["swiftc", str(Path(__file__).with_name("ShopTrial.swift")), "-o", binary], check=True)
    (folder / "index.html").write_bytes(html)
    subprocess.run([binary, folder], check=True, timeout=45)
    result = dict(sha256=digest(html), **measure(folder, transactions))
    save(path, result)
    return result


class Comparison(BaseModel):
    clearer: Literal["top", "bottom", "tie", "unreadable"]
    reason: str = Field(min_length=1)
    change: str


async def compare(original, candidate, version):
    reviews = {}
    for idx, (name, question) in enumerate([
        ("open", "能否一眼把可用金与存款区分开，并看清商品售价？"),
        ("saved", "存入后，预计利息和下排右侧商品金币不足的状态是否醒目、易读？"),
        ("bought", "购买后，右下商品的已售出和顶部剩余可用金是否清楚？"),
    ]):
        file = f"{name}-review.json"
        if not (candidate / file).exists():
            # Alternate placement. Never identify the new design in the prompt.
            top = (version + idx) % 2 == 0
            order = (candidate, original) if top else (original, candidate)
            pair = Image.new("RGB", (1280, 1600))
            for i, folder in enumerate(order):
                with Image.open(folder / (name + ".png")) as image:
                    pair.paste(image.resize((1280, 800)), (0, 800*i))
            above, below = pair.crop((0,0,1280,800)), pair.crop((0,800,1280,1600))
            if ImageChops.difference(above, below).getbbox() is None:
                reviews[name] = dict(candidate="top" if top else "bottom", clearer="tie",
                                     reason="画面逐像素相同", change="请确认 CSS 选择器生效")
                save(candidate / file, reviews[name])
                continue
            buf = BytesIO()
            pair.save(buf, "PNG")
            raw, usage = await local_vision(buf.getvalue(), "image/png",
                "上下两张独立的集市界面。只评同一状态的可读性。" + question +
                "选更清晰的 top 或 bottom，难分高下 tie，无法看清 unreadable。"
                "reason 中文写明两版对应位置的可见差异，change 只写具体改进，不推断交易行为。",
                stage="review", schema=Comparison.model_json_schema())
            judgment = Comparison.model_validate(raw)
            save(candidate / file, dict(candidate="top" if top else "bottom",
                                       **judgment.model_dump(), usage=usage))
        reviews[name] = read(candidate, file)
    return reviews


def visual_result(reviews):
    if any(r["clearer"] == "unreadable" for r in reviews.values()):
        return "missing"
    if any(r["clearer"] not in ("tie", r["candidate"]) for r in reviews.values()):
        return "failed"
    return "passed" if any(r["clearer"] == r["candidate"] for r in reviews.values()) else "failed"
