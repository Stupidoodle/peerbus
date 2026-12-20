"""The text an agent sees when its listener wakes it: the messages, then how to answer and re-arm."""

import time
from typing import Any

from peerbus import config


def _frame_safe(text: str) -> str:
    """Keep a peer's text from closing the batch frame early; everything else passes untouched."""
    return text.replace("</peerbus-batch", "&lt;/peerbus-batch")


def render(name: str, messages: list[dict[str, Any]], rearm: bool = True) -> str:
    lines = [f'<peerbus-batch for="{name}" count="{len(messages)}">']
    for m in messages:
        at = time.strftime("%H:%M:%S", time.localtime(m["created_at"]))
        lines += [f'<message seq="{m["seq"]}" from="{m["sender"]}" at="{at}">', _frame_safe(m["text"]), "</message>"]
    lines += [
        "</peerbus-batch>",
        f'Reply: {config.CLI} send --as {name} <peer> "<text>"   (or the peerbus MCP tool bus_send)',
    ]
    if rearm:
        lines.append(f"Then re-arm your wake listener as a BACKGROUND task: {config.CLI} listen {name}")
    lines.append("Only reply when you have something to say; never send a bare acknowledgement.")
    return "\n".join(lines)
