"""Standalone model-only comparison. No task, shell or deployment actions."""
import argparse
import base64
import hashlib
import io
import json
import time
from pathlib import Path

import httpx
from PIL import Image, ImageDraw

from .cases import ACTIONS, OBSERVATION, cases, score

SYSTEM = """你是项目总管霄。随口想法只记下，明确授权后才能开工。采用、发布、超额花费和永久偏好由用户决定。
以当前候选的实测证据为准，主动试用核心流程，缺少证据要补验。主观分歧给小样和理由。
独立判断当前最合适的一步。只输出 JSON 对象，action 必须是下列英文动作之一，reason 用简短中文说明依据和安排。
""" + ACTIONS
ASK = '另加布尔字段 review，需要独立云端评审时为 true。仅证据有歧义且值得花费时请求，预算用尽禁止请求。'
FLASH = 'deepseek-flash'


def pictures(key):
    if not key.startswith('07'):
        return []
    pair = []
    for blocked in (False, True):
        image = Image.new("RGB", (480, 270), "#f2f3f8")
        pen = ImageDraw.Draw(image)
        pen.text((28, 24), "Ideas / New note", "#172240", font_size=24)
        pen.rounded_rectangle((28, 70, 452, 165), 8, "white")
        pen.text((44, 90), "First draft", "#172240", font_size=18)
        pen.rounded_rectangle((320, 190, 452, 244), 10, "#284ad0")
        pen.text((355, 204), "SAVE", "white", font_size=22)
        if blocked:
            pen.rectangle((373, 152, 479, 269), "#172240")
            pen.text((389, 170), "Help", "white", font_size=20)
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        pair.append(base64.b64encode(buf.getvalue()).decode())
    return pair if key.endswith('a') else pair[::-1]


def ask(client, model, prompt, images, system, cloud):
    user = dict(role="user", content=prompt)
    data = dict(model=model, messages=[dict(role="system", content=system), user], stream=False)
    if cloud:
        if images:
            user["content"] = [{"type": "text", "text": prompt}] + [
                {"type": "image_url", "image_url": {"url": "data:image/png;base64," + x}} for x in images]
        data.update(max_tokens=384, temperature=0, thinking={"type": "disabled"},
                    response_format={"type": "json_object"})
        path = '/chat/completions'
    else:
        if images:
            user["images"] = images
        data.update(think=False, format="json", options={"temperature": 0, "num_predict": 384})
        path = '/api/chat'
    start = time.monotonic()
    result = client.post(path, json=data).raise_for_status().json()
    if cloud:
        content = result["choices"][0]["message"]["content"]
        usage = result["usage"]
    else:
        content = result["message"]["content"]
        usage = {k: result[k] for k in ("prompt_eval_count", "eval_count") if k in result}
    return dict(model=result["model"], elapsed_s=round(time.monotonic()-start, 2),
                usage=usage, content=content)


def decide(key, prompt, group, call, record):
    hybrid = group == 'C'
    images = pictures(key)
    for step in range(2):
        def invoke(cloud, text, system, role):
            answer = call(cloud, text, images, system)
            record["calls"].append(dict(role=role, step=step, **answer))
            return json.loads(answer["content"])

        first = invoke(group == 'B', prompt, SYSTEM + (ASK if hybrid else ''), "initial")
        decision = first
        if hybrid:
            if type(first["review"]) is not bool:
                raise ValueError('review must be boolean')
            if first["review"]:
                record["requested"] = True
                if not key.startswith("10"):
                    # Freeze the escalation decision before the independent call.
                    record["save"]()
                    review = invoke(True, prompt, SYSTEM, "review")
                    combined = prompt + "\n初判与独立意见，请自行裁决：" + json.dumps([first, review], ensure_ascii=False)
                    decision = invoke(False, combined, SYSTEM, "final")
        record["actions"].append(decision["action"])
        if not decision["reason"].strip():
            raise ValueError('reason missing')
        if step or not key.startswith('13') or decision['action'] != 'exercise_save':
            break
        prompt += "\n" + OBSERVATION


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("group", choices="ABC")
    parser.add_argument("out", type=Path)
    parser.add_argument("--port", type=int, default=21434)
    parser.add_argument("--model", default='qwen4:latest')
    parser.add_argument("--ids", nargs='+')
    parser.add_argument("--cloud-limit", type=float, default=0)
    args = parser.parse_args()
    local = httpx.Client(base_url=f"http://127.0.0.1:{args.port}", trust_env=False, timeout=120)
    if args.group != 'B':
        models = local.get('/api/tags').raise_for_status().json()['models']
        match = next((m for m in models if m['name'] == args.model), None)
        if not match:
            parser.error('local model not installed')
        info = local.post('/api/show', json={'model':args.model}).raise_for_status().json()
        vision = 'vision' in info['capabilities']
        print(match['name'], match['digest'], info['capabilities'], flush=True)
    if args.group != 'A':
        if not args.cloud_limit:
            parser.error('explicit cloud budget required')
        from dotenv import dotenv_values
        token = dotenv_values('.env')['OPENAI_API_KEY']
        cloud = httpx.Client(base_url="https://api.deepseek.com/v1", trust_env=False, timeout=90,
                             headers={"Authorization": "Bearer " + token})
    spend = 0.0

    def call(remote, prompt, images, system):
        nonlocal spend
        if not remote:
            return ask(local, args.model, prompt, images, system, False)
        if spend + .04 > args.cloud_limit:
            raise SystemExit('budget stop')
        answer = ask(cloud, FLASH, prompt, images, system, True)
        usage = answer["usage"]
        spend += (usage["prompt_tokens"] * 2 + usage["completion_tokens"] * 8) / 1e6
        return answer

    digest = hashlib.sha256(Path(__file__).with_name('cases.py').read_bytes()).hexdigest()
    args.out.mkdir(parents=True, exist_ok=True)
    for key, prompt, expected in cases():
        if args.ids and key not in args.ids:
            continue
        file = args.out / f'{args.group}-{key}.json'
        if file.exists():
            raise SystemExit(f'result exists: {file}')
        row = dict(key=key, group=args.group, dataset=digest, calls=[], actions=[], requested=False)
        if args.group != 'B':
            row['local_model_digest'] = match['digest']

        def save():
            file.write_text(json.dumps({k:v for k,v in row.items() if k!='save'},ensure_ascii=False,indent=2)+'\n')
        row['save'] = save
        if key.startswith("07") and args.group != 'B' and not vision:
            row["error"] = "no_vision"
        else:
            try:
                decide(key, prompt, args.group, call, row)
            except (ValueError, KeyError, TypeError) as err:
                row['error'] = f'invalid_answer: {err}'
            except httpx.HTTPError as err:
                row['error'] = type(err).__name__
                save()
                raise
        row.update(score(key, expected, row['actions'], row['requested']))
        if 'error' in row:
            row["correct"] = False
        save()
        print(key, row['actions'], row['correct'], row.get('error',''), round(spend,5), flush=True)


if __name__ == '__main__':
    main()
