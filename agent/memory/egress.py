"""J7: Blackhole egress guard — scan outbound payloads before they leave local-only surfaces."""
from __future__ import annotations

from typing import Any

from agent.memory.long_term import enforce_blackhole_isolation


def assert_no_blackhole_egress(payload: Any, *, provider_mode: str, target_surface: str) -> None:
    """Scan a payload recursively for blackhole-scoped memory entries and block the export.

    Any dict carrying ``scope == "blackhole"`` is blackhole memory content; exporting it to a
    cloud endpoint, daily brief, or external workbench raises PermissionError via
    ``enforce_blackhole_isolation``. Non-blackhole payloads pass through unchanged.
    """
    stack = [payload]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if node.get("scope") == "blackhole":
                enforce_blackhole_isolation(provider_mode=provider_mode, target_surface=target_surface)
            stack.extend(node.values())
        elif isinstance(node, (list, tuple)):
            stack.extend(node)
