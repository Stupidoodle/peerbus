"""What this process runs inside: which harness, under what name, and whether its channel is live."""

import functools
import os
import re
import subprocess
from collections.abc import Iterator
from pathlib import Path

HARNESSES = {"claude": "claude-code", "agy": "antigravity", "strix": "strix", "gemini": "gemini-cli", "codex": "codex"}
CHANNEL_FLAGS = ("--dangerously-load-development-channels", "--channels")


def slug(raw: str) -> str:
    return re.sub(r"[^a-z0-9._-]+", "-", raw.strip().lower()).strip("-.")[:40] or "agent"


def suffixed(base: str, n: int) -> str:
    """`base-n`, cut to fit the 40-char name limit."""
    suffix = f"-{n}"
    return base[: 40 - len(suffix)] + suffix


def ancestors(depth: int = 8) -> Iterator[tuple[int, str]]:
    """Yield (pid, command line) for the parent, grandparent, ... of this process."""
    pid = os.getppid()
    for _ in range(depth):
        if pid <= 1:
            return
        try:
            out = subprocess.run(["ps", "-o", "ppid=,command=", "-p", str(pid)], capture_output=True, text=True, check=False).stdout
        except OSError:  # no ps: treat as no harness
            return
        if not out.strip():
            return
        ppid, cmd = out.strip().split(None, 1)
        yield pid, cmd
        pid = int(ppid)


@functools.cache
def harness_process() -> tuple[int, str, str] | None:
    """(pid, harness, command line) of the nearest ancestor that is a known harness: the agent session."""
    for pid, cmd in ancestors():
        exe = Path(cmd.split()[0]).name
        if exe in HARNESSES:
            return pid, HARNESSES[exe], cmd
    return None


def harness() -> str:
    if "ANTIGRAVITY_CONVERSATION_ID" in os.environ:
        return "antigravity"
    found = harness_process()
    return found[1] if found else "unknown"


def default_name() -> str:
    """PEERBUS_NAME, else the tmux window name (plus the pane index in split windows), else the cwd's name."""
    if name := os.environ.get("PEERBUS_NAME"):
        return slug(name)
    if pane := os.environ.get("TMUX_PANE"):
        fmt = "#W\t#{window_panes}\t#P"
        r = subprocess.run(["tmux", "display-message", "-p", "-t", pane, fmt], capture_output=True, text=True, check=False)
        if r.returncode == 0 and r.stdout.count("\t") == 2:
            window, panes, index = r.stdout.strip("\n").split("\t")
            return slug(window if panes == "1" else f"{window}-{index}")
    return slug(Path.cwd().name)


def channel_values(args: list[str]) -> list[str]:
    """Values given to the channel flags, in every form: `--f a b`, `--f=a`, `--f a,b`."""
    values: list[str] = []
    taking = False
    for arg in args:
        flag, eq, value = arg.partition("=")
        if flag in CHANNEL_FLAGS:
            values += value.split(",") if eq else []
            taking = not eq
        elif arg.startswith("-"):
            taking = False
        elif taking:
            values += arg.split(",")
    return values


def _channels() -> list[str]:
    found = harness_process()
    return channel_values(found[2].split()) if found and found[1] == "claude-code" else []


def channel_enabled(server: str = "peerbus") -> bool:
    """True only if Claude Code was launched with the channel of this very server switched on.

    Claude Code drops channel pushes from servers not named in its launch flags, so pushing
    without this check would silently lose messages. The plugin's copy answers to
    plugin:peerbus@..., a hand-added server to server:peerbus.
    """
    if "CLAUDE_PLUGIN_ROOT" in os.environ:
        return any(v.startswith(f"plugin:{server}@") for v in _channels())
    return f"server:{server}" in _channels()


def any_channel(server: str = "peerbus") -> bool:
    """True if any peerbus channel is live in this session, so the wake hook can stand down."""
    return any(v == f"server:{server}" or v.startswith(f"plugin:{server}@") for v in _channels())
