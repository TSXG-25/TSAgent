"""Metered project calls on the key-holding machine. No model substitution."""
from __future__ import annotations

import base64
import hashlib
import json
import os
from time import monotonic
from typing import Any
from urllib.parse import urlsplit
from urllib.request import getproxies_environment, proxy_bypass

import httpx

from agent import flash_budget, local_qwen
from agent.model_policy import PROJECT_MODELS

GATEWAY = "https://ogrouter.ai/v1"


async def ask(system: str, data: dict, *, stage: str, model: str, schema: dict,
              limit: int, image: bytes | None = None, api_key: str | None = None,
              allocation: flash_budget.Allocation | None = None,
              idempotency_key: str | None = None) -> tuple[str, dict]:
    from agent import llm
    from agent.project_research import public_proxy

    if model not in PROJECT_MODELS:
        raise ValueError("Unknown project model")
    req_digest = (
        hashlib.sha256(f"{model}\0{idempotency_key}".encode("utf-8")).hexdigest()
        if idempotency_key
        else ""
    )
    if req_digest:
        cached = flash_budget.lookup_receipt(req_digest, allocation=allocation)
        if cached is not None:
            cached_text, cached_receipt = cached
            return cached_text, {**cached_receipt, "reused": True, "upper_micro_cny": 0}
    gateway = model in flash_budget.USD_CAPS
    key = api_key if api_key is not None else (os.getenv("OGROUTER_API_KEY") if gateway else llm.DEEPSEEK_API_KEY)
    if not key:
        missing = "Missing OGROUTER_API_KEY" if gateway else "Missing DeepSeek key"
        raise ValueError(f"{missing}。请配置密钥，或改选本地千问并关闭云端独立复审。")
    headers = {"Authorization": f"Bearer {key}"}
    url = GATEWAY if gateway else llm.DEEPSEEK_BASE_URL
    # J7: blackhole memory content never leaves for a cloud endpoint
    from agent.memory.egress import assert_no_blackhole_egress
    assert_no_blackhole_egress(data, provider_mode=model, target_surface="cloud")
    system += "\n只输出一个 JSON 对象，遵守以下 JSON Schema：" + json.dumps(schema, ensure_ascii=False)
    text = json.dumps(data, ensure_ascii=False)
    # Bound the two messages by UTF-8 byte count plus envelope. Images have a
    # separate allowance; the trial caller caps the resolution before encoding.
    overhead = len(system.encode()) + 1024 + (32768 if image else 0)
    inputs = overhead + len(text.encode())
    if inputs > 120_000 and ("项目节选" in data or ("项目画像" in data and isinstance(data["项目画像"], dict))):
        # Preserve requirements, research, summary and directory tree first.
        # Shrink file excerpts using actual wire bytes.
        working = dict(data)
        if isinstance(working.get("项目节选"), dict):
            excerpts = dict(working["项目节选"])
            while inputs > 120_000 and excerpts:
                name = max(excerpts, key=lambda key: len(excerpts[key]))
                excerpt = excerpts.pop(name)
                if len(excerpt) > 1:
                    excerpts[name] = excerpt[:len(excerpt) // 2]
                working["项目节选"] = excerpts
                text = json.dumps(working, ensure_ascii=False)
                inputs = overhead + len(text.encode())
        if inputs > 120_000 and isinstance(working.get("项目画像"), dict):
            profile = dict(working["项目画像"])
            files = dict(profile.get("files") or {})
            while inputs > 120_000 and files:
                name = max(files, key=lambda key: len(files[key]))
                excerpt = files.pop(name)
                if len(excerpt) > 256:
                    files[name] = excerpt[:len(excerpt) // 2]
                profile["files"] = files
                working["项目画像"] = profile
                text = json.dumps(working, ensure_ascii=False)
                inputs = overhead + len(text.encode())
            tree = list(profile.get("tree") or [])
            while inputs > 120_000 and len(tree) > 40:
                tree = tree[:len(tree) // 2]
                profile["tree"] = tree
                working["项目画像"] = profile
                text = json.dumps(working, ensure_ascii=False)
                inputs = overhead + len(text.encode())
    if inputs > 120_000:
        raise ValueError("Project input exceeds limit")
    content: Any = text
    if image:
        content = [{"type": "text", "text": text}, {"type": "image_url", "image_url": {
            "url": "data:image/png;base64," + base64.b64encode(image).decode("ascii")}}]
    body: dict[str, Any] = dict(model=model, max_tokens=limit, stream=False, messages=[
        {"role": "system", "content": system}, {"role": "user", "content": content}])
    if gateway and stage not in ("replay", "public_design"):
        prompt, completion = flash_budget.USD_CAPS[model]
        body["provider"] = dict(allow_fallbacks=False, data_collection="deny",
                                max_price=dict(prompt=prompt, completion=completion))
    elif not gateway:
        body.update(response_format={"type": "json_object"}, temperature=0, thinking={"type": "disabled"})
    output_bound = limit
    # Leave explicit environment routes and bypass rules to HTTPX.
    env = getproxies_environment()
    proxy = None if env.get("https") or env.get("all") or proxy_bypass(urlsplit(url).netloc) else public_proxy()
    async with httpx.AsyncClient(trust_env=True, proxy=proxy, timeout=420) as client:
        if gateway:
            catalog = (await client.get(url + "/models", headers=headers)).raise_for_status().json()
            entry = next((e for e in catalog["data"] if e["id"] == model), None)
            if entry is None:
                raise ValueError(f"OGrouter does not offer {model} for this key")
            if image and "image" not in entry["modalities"]:
                raise ValueError(f"OGrouter does not offer images for {model}")
            # OGrouter bills hidden reasoning separately from visible tokens.
            output_bound = entry["max_completion_tokens"]
            if not output_bound:
                raise ValueError("OGrouter did not publish a completion bound")
        ticket = flash_budget.reserve(
            stage, output_bound, model=model, input_limit=inputs,
            allocation=allocation, request_digest=req_digest,
        )
        started = monotonic()
        try:
            response = await client.post(url + "/chat/completions", headers=headers, json=body)
        except (httpx.ConnectError, httpx.ConnectTimeout):
            flash_budget.settle(ticket, {"prompt_tokens": 0, "completion_tokens": 0})
            raise
        no_route = (gateway and response.status_code == 503
                    and response.headers.get("content-type", "").startswith("application/json")
                    and response.json()["error"]["code"] == "no_candidate")
        if gateway and (no_route or response.status_code in (400,401,402,403,404,422,429)
                        or "X-OGRouter-Insured" in response.headers):
            flash_budget.settle(ticket, {"prompt_tokens": 0, "completion_tokens": 0})
            response.raise_for_status()
            raise ValueError("OGrouter reported zero completion")
        result = response.raise_for_status().json()
    if gateway:
        if response.headers.get("X-OGRouter-Model") != model:
            raise ValueError("OGrouter returned unexpected model, reservation retained")
        if response.headers.get("X-OGRouter-Usage-Estimated", "").lower() in ("1", "true"):
            raise ValueError("Estimated usage, reservation retained")
        result["model"] = model
    if not result.get("usage"):
        raise ValueError("Unknown usage, reservation retained")
    try:
        receipt = local_qwen.record_response(result, stage, limit, started)
    except ValueError:
        # Incomplete responses still consume tokens, but cannot be replayed.
        flash_budget.settle(ticket, result["usage"])
        raise
    if gateway and "X-OGRouter-Cost" in response.headers:
        receipt["cost_usd"] = response.headers["X-OGRouter-Cost"]
    receipt.update(charge_id=ticket.ident, reserved_micro_cny=ticket.ceiling, reused=False)
    content_text = result["choices"][0]["message"]["content"]
    receipt["upper_micro_cny"] = flash_budget.settle(
        ticket, result["usage"], request_digest=req_digest, response_text=content_text, receipt=receipt,
    )
    return content_text, receipt
