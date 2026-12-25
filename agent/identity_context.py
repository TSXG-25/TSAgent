"""J6: Cross-model identity context — one canonical loader + compact constraint renderer.

Shared by the service (coding attempts) and Omni planning so qwen / Flash / Codex
all see the same 霄 persona and user boundary facts. Never includes unconfirmed
model inferences or blackhole entries.
"""
from __future__ import annotations

import asyncio
from typing import Any

from agent.memory.long_term import list_fact_records
from agent.persona import DEFAULT_CORE, DEFAULT_EXPRESSION, normalize_core, normalize_expression

_MAX_BOUNDARY_FACTS = 8


async def load_cross_model_identity_context(
    store: Any,
    tenant_id: str,
    user_id: str,
    *,
    task_id: str = "",
    coordinator_model: str = "",
) -> dict[str, Any]:
    """Load durable persona, verified user preferences, and adopted work-item state
    from TSAgent storage so switching coordinator models preserves continuity."""
    published = store.get_current_persona(tenant_id, user_id)
    core = normalize_core(published[0]) if published else dict(DEFAULT_CORE)
    expression = normalize_expression(published[1]) if published else dict(DEFAULT_EXPRESSION)
    raw_facts = await asyncio.to_thread(list_fact_records, f"{tenant_id}:{user_id}", scope="user", limit=200)
    # J1 + J6: Never feed unconfirmed model_inference into cross-model personal facts
    trusted_facts = [f for f in raw_facts if f.get("source_kind") != "model_inference"]
    work_item_ctx: dict[str, Any] | None = None
    if task_id:
        item = store.get_work_item(tenant_id, user_id, task_id)
        work_item_ctx = {
            "task_id": item.task_id,
            "goal": item.goal or item.original_text,
            "adopted_verification_run_id": item.adopted_verification_run_id,
            "base_commit": store.work_item_base_commit(tenant_id, item),
        }
    return {
        "coordinator_model": coordinator_model,
        "persona_core": core,
        "persona_expression": expression,
        "trusted_facts": trusted_facts,
        "work_item": work_item_ctx,
    }


def render_identity_constraint(ctx: dict[str, Any]) -> str:
    """Compact cross-model identity/style boundary summary for downstream model prompts."""
    core = ctx.get("persona_core") or {}
    name = str(core.get("name") or "霄（Aelia）")
    personality = str(core.get("personality") or "").strip()
    lines = [f"[跨模型身份约束] 你是{name}。{personality}".rstrip("。") + "。"]
    facts = list(ctx.get("trusted_facts") or [])[:_MAX_BOUNDARY_FACTS]
    if facts:
        boundary = "；".join(f"{f['key']}：{f['value']}" for f in facts if f.get("key") and f.get("value"))
        if boundary:
            lines.append(f"用户已确认的边界与偏好：{boundary}。")
    lines.append("以上身份与边界只约束表达与决策风格，不扩大任务范围或授权。")
    return "\n".join(lines)
