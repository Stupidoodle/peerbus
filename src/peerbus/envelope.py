"""The text an agent sees when its listener wakes it: the messages, then how to answer and re-arm."""

import json
import time
from typing import Any

from peerbus import config


def _frame_safe(text: str) -> str:
    """Keep a peer's text from closing the batch frame early; everything else passes untouched."""
    return text.replace("</peerbus-batch", "&lt;/peerbus-batch")


def cc_of(m: dict[str, Any]) -> list[str]:
    """The other peers a message also went to (it @-mentioned them)."""
    try:
        return [str(n) for n in json.loads(m.get("cc") or "[]")]
    except (TypeError, ValueError):
        return []


def by_user(m: dict[str, Any]) -> bool:
    """A person typed it in the sender's session, rather than the sender's agent writing it."""
    return m.get("via") == "user"


def line(m: dict[str, Any], recipients: list[str] | None = None) -> str:
    """One message as tail and history print it."""
    at = time.strftime("%H:%M:%S", time.localtime(m["created_at"]))
    to = ", ".join(recipients or [m["recipient"], *cc_of(m)])
    return f"{at} #{m['seq']} {m['sender']}{' (user)' if by_user(m) else ''} -> {to}: {m['text']}"


def render(name: str, messages: list[dict[str, Any]], rearm: bool | str = True) -> str:
    """`rearm`: whether the agent has to listen again itself, and with which command if not the usual one."""
    lines = [f'<peerbus-batch for="{name}" count="{len(messages)}">']
    for m in messages:
        at = time.strftime("%H:%M:%S", time.localtime(m["created_at"]))
        attrs = f'seq="{m["seq"]}" from="{m["sender"]}" at="{at}"'
        if by_user(m):
            attrs += ' author="user"'
        if cc := cc_of(m):
            attrs += f' cc="{",".join(cc)}"'
        lines += [f"<message {attrs}>", _frame_safe(m["text"]), "</message>"]
    lines += [
        "</peerbus-batch>",
        f'Reply: {config.CLI} send --as {name} <peer> "<text>"   (or the peerbus MCP tool bus_send)',
    ]
    if rearm:
        command = rearm if isinstance(rearm, str) else f"{config.CLI} listen {name}"
        lines.append(f"Then re-arm your wake listener as a BACKGROUND task: {command}")
    lines.append("Only reply when you have something to say; never send a bare acknowledgement.")
    return "\n".join(lines)
