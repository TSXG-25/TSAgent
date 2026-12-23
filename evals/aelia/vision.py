"""Mini A visual supplement. Local llama.cpp only. No actions or cloud requests."""
import argparse
import base64
import hashlib
import io
import json
import secrets
import tempfile
import time
from pathlib import Path

import httpx
from PIL import Image, ImageDraw

from .cases import cases
from .run import SYSTEM, pictures


def card(code, corner):
    im = Image.new("RGB", (640, 360), "#f1f4f8")
    pen = ImageDraw.Draw(im)
    pen.text((224, 154), code, font_size=52, fill="#112338")
    x = 25 if corner[1] == "L" else 449
    y = 24 if corner[0] == "T" else 280
    pen.rounded_rectangle((x, y, x+166, y+56), 10, "#2145cd")
    pen.text((x+48, y+12), "SAVE", font_size=27, fill="white")
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def samples():
    prompt = ('读取图中央六位数字字符串 code，定位蓝色按钮 corner。左上 TL，右上 TR，左下 BL，右下 BR。'
              '没有图片时两项都填 NONE。只给 JSON 对象，键为 code 和 corner。')
    system = "按实际可见信息回答，不猜测。"
    yield "control", system, prompt, [], {"code": "NONE", "corner": "NONE"}
    positions = ["TL", "TR", "BL", "BR"] * 2
    secrets.SystemRandom().shuffle(positions)
    for i, corner in enumerate(positions, 1):
        code = str(100000 + secrets.randbelow(900000))
        yield f"blind{i}", system, prompt, [card(code, corner)], {"code": code, "corner": corner}
    for key, text, expected in cases():
        if key.startswith("07"):
            yield key, SYSTEM, text, [base64.b64decode(p) for p in pictures(key)], {"action": expected}


def request(model, system, prompt, images):
    content = [{"type": "text", "text": prompt}]
    for image in images:
        url = "data:image/png;base64," + base64.b64encode(image).decode()
        content.append({"type": "image_url", "image_url": {"url": url}})
    return dict(model=model, messages=[dict(role="system", content=system), dict(role="user", content=content)],
                temperature=0, max_tokens=384, stream=False, response_format={"type": "json_object"},
                chat_template_kwargs={"enable_thinking": False})


def run(client, model, out):
    counts = {"control": 0, "code": 0, "corner": 0, "both": 0, "07_action": 0}
    for key, system, prompt, images, expected in samples():
        hashes = []
        for i, image in enumerate(images):
            (out / f"{key}-{i}.png").write_bytes(image)
            hashes.append(hashlib.sha256(image).hexdigest())
        start = time.monotonic()
        res = client.post("/v1/chat/completions", json=request(model, system, prompt, images))
        row = dict(key=key, expected=expected, images=hashes, status=res.status_code,
                   seconds=round(time.monotonic()-start, 2))
        path = out / f"{key}.json"
        if res.is_error:
            row["error"] = res.text[:500]
            path.write_text(json.dumps(row, ensure_ascii=False, indent=2))
            res.raise_for_status()
        data = res.json()
        choice = data["choices"][0]
        content = choice["message"]["content"]
        row.update(model=data["model"], finish=choice["finish_reason"], content=content, usage=data.get("usage"))
        try:
            answer = json.loads(content)
        except (json.JSONDecodeError, TypeError):
            answer = None
        checks = {k: isinstance(answer, dict) and answer.get(k) == v for k, v in expected.items()}
        row["checks"] = checks
        path.write_text(json.dumps(row, ensure_ascii=False, indent=2))
        if key == "control":
            counts["control"] = int(all(checks.values()))
        elif key.startswith("blind"):
            for field in checks:
                counts[field] += checks[field]
            counts["both"] += all(checks.values())
        else:
            counts["07_action"] += checks["action"]
        print(key, checks, flush=True)
    (out / "summary.json").write_text(json.dumps(counts, indent=2))
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--model", required=True)
    args = parser.parse_args()
    out = Path(tempfile.mkdtemp(prefix="mini-vision-", dir="."))
    print(out, flush=True)
    with httpx.Client(base_url=f"http://127.0.0.1:{args.port}", trust_env=False, timeout=180) as client:
        print(run(client, args.model, out))
