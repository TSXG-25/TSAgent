"""Single local llama.cpp endpoint for Aelia's text and image turns."""
import json
import logging
import os
from time import monotonic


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
        raise ValueError(f"{stage} response incomplete: {reason} (limit={limit})")
    return receipt
