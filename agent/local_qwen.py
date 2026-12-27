"""Local Qwen connections for project planning and research."""
import json
import logging
import os
from time import monotonic

import httpx


MODEL = "sc117-qwen4-35b"


def omni_configuration(configuration):
    """Keep the user's Omni conversation on the local server, including intent."""
    from dataclasses import replace

    if os.environ.get("TSAGENT_QWEN_PORT"):
        return replace(configuration, provider_mode="llama_cpp", ollama_model=MODEL)
    return replace(configuration, provider_mode="ollama")


def endpoint() -> str:
    port = os.environ.get("TSAGENT_QWEN_PORT")
    if not port:
        raise ValueError("Configure TSAGENT_QWEN_PORT for the shared local Qwen instance")
    host = os.environ.get("TSAGENT_QWEN_HOST", "127.0.0.1").strip() or "127.0.0.1"
    return f"http://{host}:{int(port)}"


def response_format(schema: dict) -> dict:
    return {"type": "json_schema", "schema": schema}


metrics = logging.getLogger("aelia.inference")


class IncompleteResponse(ValueError):
    """The model ran out of output tokens before completing its response."""


def record_response(result: dict, stage: str, limit: int, started: float) -> dict:
    """Record metadata before parsing so truncated calls leave evidence too."""
    reason = result["choices"][0]["finish_reason"]
    receipt = {
        "stage": stage, "model": result["model"], "max_tokens": limit,
        "elapsed_ms": round((monotonic() - started) * 1000),
        "finish_reason": reason, "usage": result.get("usage"),
    }
    metrics.info(json.dumps(receipt))
    if reason != "stop":
        error = IncompleteResponse if reason == "length" else ValueError
        raise error(f"{stage} response incomplete: {reason} (limit={limit})")
    return receipt


async def ask_ollama(system: str, user_content: str, json_schema: dict, *, stage: str, max_tokens: int) -> tuple[str, dict]:
    """Use the same local Ollama instance for Work as for research when no Mini port is configured."""
    started = monotonic()
    base_url = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1").rstrip("/")
    chat_url = base_url.removesuffix("/v1") + "/api/chat"
    model = os.environ.get("OLLAMA_MODEL", "qwen3:8b")
    payload = {
        "model": model,
        "stream": False,
        "think": False,
        "format": json_schema,
        "options": {"temperature": 0, "num_predict": max_tokens},
        "messages": [
            {"role": "system", "content": system + "\n严格按给定 JSON Schema 输出纯 JSON。"},
            {"role": "user", "content": user_content},
        ],
    }
    async with httpx.AsyncClient(trust_env=False, timeout=180) as client:
        response = await client.post(chat_url, json=payload)
        result = response.raise_for_status().json()
    raw = str((result.get("message") or {}).get("content") or "")
    receipt = {
        "stage": stage,
        "provider": "ollama",
        "model": model,
        "seconds": round(monotonic() - started, 3),
        "prompt_tokens": int(result.get("prompt_eval_count") or 0),
        "completion_tokens": int(result.get("eval_count") or 0),
    }
    if result.get("done_reason") == "length":
        raise IncompleteResponse(f"{stage} response incomplete: length (limit={max_tokens})")
    return raw, receipt
