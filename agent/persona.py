"""Persona — the agent's identity and expression layers.

One persona definition feeds every prompt path (open dialogue and tool
execution).  The core layer (name, how it addresses the user, base
personality) is user-edited only; the expression layer may evolve, but
only through proposed changes the user explicitly accepts.

The prompt text is a style contract, not authority: authorization,
honesty and confirmation rules are rendered after it by the prompt
builders, so persona can never override them.
"""
from __future__ import annotations

import re
from typing import Any, Mapping, Optional

# ---------- fixed field schema (no free-form system prompts) ----------

CORE_KEYS = ("name", "address", "personality")

DEFAULT_CORE: dict[str, str] = {
    "name": "霄（Aelia）",
    "address": "你",
    "personality": (
        "直接、简洁、重证据。先给结论，再按需展开。"
        "不确定时说清哪里不确定。重要决定由用户拍板，不替用户做决定。"
        "不奉承、不说客套话、不表演热情。"
        "工作场合利落干脆，闲聊时自然些、偶尔可以讲冷笑话。"
    ),
}

VERBOSITY_VALUES = ("brief", "standard", "detailed")
EMOJI_VALUES = ("never", "rarely", "often")
PROACTIVITY_VALUES = ("reactive", "suggestive", "proactive")

DEFAULT_EXPRESSION: dict[str, str] = {
    "verbosity": "standard",
    "tone": "",
    "emoji": "never",
    "proactivity": "reactive",
    "avoidances": "",
}
EXPRESSION_KEYS = tuple(DEFAULT_EXPRESSION)

_FIELD_LIMIT = 400


def normalize_core(value: Mapping[str, Any] | None) -> dict[str, str]:
    """Return a complete core dict; unknown keys dropped, defaults filled."""
    raw = dict(value or {})
    out = dict(DEFAULT_CORE)
    for key in CORE_KEYS:
        text = str(raw.get(key, "") or "").strip()
        if text:
            out[key] = text[:_FIELD_LIMIT]
    return out


def normalize_expression(value: Mapping[str, Any] | None) -> dict[str, str]:
    """Return a complete expression dict; enum fields clamp to valid values."""
    raw = dict(value or {})
    out = dict(DEFAULT_EXPRESSION)
    verbosity = str(raw.get("verbosity", "") or "")
    if verbosity in VERBOSITY_VALUES:
        out["verbosity"] = verbosity
    emoji = str(raw.get("emoji", "") or "")
    if emoji in EMOJI_VALUES:
        out["emoji"] = emoji
    proactivity = str(raw.get("proactivity", "") or "")
    if proactivity in PROACTIVITY_VALUES:
        out["proactivity"] = proactivity
    for key in ("tone", "avoidances"):
        out[key] = str(raw.get(key, "") or "").strip()[:_FIELD_LIMIT]
    return out


# ---------- prompt rendering ----------

_VERBOSITY_ZH = {"brief": "简洁", "standard": "标准", "detailed": "详细"}
_EMOJI_ZH = {"never": "不使用", "rarely": "偶尔使用", "often": "经常使用"}
_PROACTIVITY_ZH = {
    "reactive": "只做被要求的事",
    "suggestive": "可以在回答中给出建议",
    "proactive": "会主动指出风险和提出建议",
}


def persona_prompt(core: Mapping[str, Any], expression: Mapping[str, Any]) -> str:
    """Render the persona block injected ahead of capability/rules text."""
    c = normalize_core(core)
    e = normalize_expression(expression)
    lines = [
        "## 人格（仅影响表达方式，不改变权限与规则）",
        f"- 你的名字是 {c['name']}；称呼用户为「{c['address']}」。",
        f"- 性格: {c['personality']}",
        f"- 回答详略: {_VERBOSITY_ZH[e['verbosity']]}",
    ]
    if e["tone"]:
        lines.append(f"- 语气: {e['tone']}")
    lines.append(f"- 表情符号: {_EMOJI_ZH[e['emoji']]}")
    lines.append(f"- 主动程度: {_PROACTIVITY_ZH[e['proactivity']]}")
    if e["avoidances"]:
        lines.append(f"- 避免: {e['avoidances']}")
    return "\n".join(lines)


def load_persona_prompt(run_context: object) -> str:
    """Resolve the published persona for this run's tenant+user.

    Falls back to defaults when the runtime store is unavailable (unit
    tests, embedded runtimes) so every path still speaks as one identity.
    """
    store = getattr(getattr(run_context, "application", None), "runtime_store", None)
    if store is not None:
        record = store.get_current_persona(
            getattr(run_context, "tenant_id", ""), getattr(run_context, "user_id", "")
        )
        if record is not None:
            core, expression = record
            return persona_prompt(core, expression)
    return persona_prompt(DEFAULT_CORE, DEFAULT_EXPRESSION)


def ensure_persona_prompt(run_context: object) -> str:
    """The persona snapshot for this Run — resolved once, then pinned.

    Every prompt path (dialogue, tool loop, workflow stages) calls this
    with the same run_context, so a persona published mid-Run does not
    leak into a Run that started earlier.
    """
    if run_context is None:
        return persona_prompt(DEFAULT_CORE, DEFAULT_EXPRESSION)
    text = str(getattr(run_context, "persona_text", "") or "")
    if not text:
        text = load_persona_prompt(run_context)
        run_context.persona_text = text
    return text


# ---------- explicit long-term expression feedback detection ----------

_DIRECTIVE_MARKERS = ("以后", "从今", "今后", "从现在开始", "from now on", "always ")

_VERBOSITY_CUES = {
    "brief": ("短一点", "简短", "简洁", "简要", "精炼", "啰嗦", "少废话"),
    "detailed": ("详细", "详尽", "展开说"),
}
_EMOJI_CUES = {
    "never": ("不要表情", "别用表情", "不用表情", "不要加表情", "别加表情", "no emoji"),
    "rarely": ("少用表情", "偶尔用表情"),
}
_PROACTIVITY_CUES = {
    "reactive": ("不要主动", "别主动", "不用主动"),
    "suggestive": ("可以主动建议", "主动给建议", "主动建议"),
    "proactive": ("主动提醒", "主动指出"),
}
_AVOIDANCE_RE = re.compile(r"(?:不要|别|禁止|避免)(?:再)?(?:说|用|加|提)([^，。；,.;\n]{1,30})")


_CLAUSE_SPLIT = re.compile(r"[，。；,.;!?！？\n]+")
_ONE_SHOT_MARKERS = ("这次", "本次", "这回", "this time")


def detect_expression_directive(text: str) -> Optional[dict[str, Any]]:
    """Detect an explicit *long-term* expression directive in user speech.

    Returns ``{"patch": {...}, "fields": [...], "quote": str}`` or None.

    Clause-scoped: the long-term marker (以后/从今/always) must modify
    the SAME clause that carries the expression cue.  "以后改用 Python，
    这次请简短回答" is a tool preference plus a one-shot request — not
    persona feedback.  Deterministic by design; a future LLM extractor
    can replace it without contract changes.
    """
    t = str(text or "").strip()
    if not t:
        return None
    patch: dict[str, str] = {}
    for clause in (c.strip() for c in _CLAUSE_SPLIT.split(t)):
        if not clause:
            continue
        if not any(m in clause for m in _DIRECTIVE_MARKERS):
            continue
        if any(m in clause for m in _ONE_SHOT_MARKERS):
            continue
        for value, cues in _VERBOSITY_CUES.items():
            if "verbosity" not in patch and any(cue in clause for cue in cues):
                patch["verbosity"] = value
                break
        for value, cues in _EMOJI_CUES.items():
            if "emoji" not in patch and any(cue in clause for cue in cues):
                patch["emoji"] = value
                break
        for value, cues in _PROACTIVITY_CUES.items():
            if "proactivity" not in patch and any(cue in clause for cue in cues):
                patch["proactivity"] = value
                break
        if "avoidances" not in patch:
            m = _AVOIDANCE_RE.search(clause)
            if m:
                patch["avoidances"] = m.group(1).strip()[:_FIELD_LIMIT]
    if not patch:
        return None
    return {"patch": patch, "fields": list(patch), "quote": t[:200]}
