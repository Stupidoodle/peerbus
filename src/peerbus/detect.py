"""What this process runs inside: which harness, under what name, and whether its channel is live."""

import contextlib
import functools
import json
import os
import re
import subprocess
import unicodedata
from collections.abc import Iterator
from pathlib import Path
from typing import Any

HARNESSES = {
    "claude": "claude-code", "agy": "antigravity", "antigravity": "antigravity", "strix": "strix",
    "gemini": "gemini-cli", "codex": "codex",
}
# A window called after what runs in it was not named by anyone.
UNNAMED = {*HARNESSES, "zsh", "bash", "sh", "fish", "tmux", "node", "bun", "python", "python3", "uv"}
AGY_PRESENCE = "/antigravity-cli/presence/"
_shown: dict[str, bool] = {}  # what the last look at each conversation said
CHANNEL_FLAGS = ("--dangerously-load-development-channels", "--channels")


def _ascii(raw: str) -> str:
    """Lower case, accents dropped: `Prüfung` is `prufung`."""
    return "".join(c for c in unicodedata.normalize("NFKD", raw.strip().lower()) if not unicodedata.combining(c))


def slug(raw: str) -> str:
    """A bus name from any text; one longer than 40 characters is cut after a whole word."""
    name = re.sub(r"[^a-z0-9._-]+", "-", _ascii(raw)).strip("-.")
    if len(name) > 40:
        name = (name[:41].rpartition("-")[0] or name[:40]).strip("-.")
    return name or "agent"


def suffixed(base: str, n: int) -> str:
    """`base-n`, cut to fit the 40-char name limit."""
    suffix = f"-{n}"
    return base[: 40 - len(suffix)] + suffix


def _run(*cmd: str, timeout: float = 1.0) -> str | None:
    """A command's output; None if it is missing, fails or hangs, so that no hook ever waits on it."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


@functools.cache
def _process(pid: int) -> tuple[int, str] | None:
    """(parent's pid, command line) of a process."""
    out = _run("ps", "-o", "ppid=,command=", "-p", str(pid), timeout=3) or ""  # no ps: treat as no harness
    if len(parts := out.strip().split(None, 1)) != 2:
        return None
    return int(parts[0]), parts[1]


def ancestors(depth: int = 8) -> Iterator[tuple[int, str]]:
    """Yield (pid, command line) for the parent, grandparent, ... of this process."""
    pid = os.getppid()
    for _ in range(depth):
        if pid <= 1 or not (found := _process(pid)):
            return
        ppid, cmd = found
        yield pid, cmd
        pid = ppid


@functools.cache
def harness_process() -> tuple[int, str, str] | None:
    """(pid, harness, command line) of the nearest ancestor that is a known harness: the agent session."""
    for pid, cmd in ancestors():
        exe = Path(cmd.split()[0]).name
        if exe in HARNESSES:
            return pid, HARNESSES[exe], cmd
    return None


def harness() -> str:
    """The nearest harness process decides: a claude started from an agy shell inherits agy's environment."""
    if found := harness_process():
        return found[1]
    return "antigravity" if "ANTIGRAVITY_CONVERSATION_ID" in os.environ else "unknown"


def conversation() -> str:
    """The agy conversation a shell command belongs to ('' elsewhere); a subagent counts as its root."""
    if harness() != "antigravity":
        return ""
    env = os.environ
    return env.get("ANTIGRAVITY_ROOT_CONVERSATION_ID") or env.get("ANTIGRAVITY_CONVERSATION_ID") or ""


def _open_files(pid: int) -> list[str] | None:
    if (fds := Path(f"/proc/{pid}/fd")).is_dir():  # Linux, where lsof is often missing
        found = []
        for fd in fds.iterdir():
            with contextlib.suppress(OSError):
                found.append(os.readlink(fd))
        return found
    out = _run("lsof", "-nP", "-a", "-p", str(pid), "-Fn", timeout=3)
    return None if out is None else [line[1:] for line in out.splitlines() if line.startswith("n")]


def on_screen(pid: int | None, conv: str) -> bool:
    """Whether `conv` is the conversation agy shows. /clear leaves the old one running in the background, its
    listener too; agy keeps a presence lock open only for the one on screen. No lock at all: assume it is.
    A look that fails (a busy machine, no lsof) changes nothing."""
    if pid is None or not conv:
        return True
    try:
        files = _open_files(pid)
    except OSError:
        files = None
    if files is not None:
        shown = {Path(f).stem for f in files if AGY_PRESENCE in f}
        _shown[conv] = not shown or conv in shown
    return _shown.get(conv, True)


def _claude_sessions() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "sessions"


def claude_session(pid: int) -> dict[str, Any]:
    """What Claude Code records about a running session: its name, who gave it, its id. {} if it doesn't."""
    try:
        found = json.loads((_claude_sessions() / f"{pid}.json").read_text())
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def session_id(pid: int | None) -> str:
    """The harness's own id for this session, the same after a resume; '' when it has one that we cannot see from
    here (agy's MCP server). A harness without any gets one per process: each run is a session of its own."""
    if (which := harness()) == "antigravity" or pid is None:
        return conversation()
    if which != "claude-code":
        return f"pid-{pid}"
    return str(claude_session(pid).get("sessionId") or os.environ.get("CLAUDE_CODE_SESSION_ID") or "")


def window() -> str:
    """The tmux window's name, if somebody named it: with automatic-rename on, it only says what runs there."""
    if not (pane := os.environ.get("TMUX_PANE")):
        return ""
    out = _run("tmux", "display-message", "-p", "-t", pane, "#{automatic-rename}\t#W") or ""
    automatic, tab, name = out.strip("\n").partition("\t")
    return slug(name) if tab and automatic != "1" and name.strip().lower() not in UNNAMED else ""


def folder() -> str:
    try:
        return Path.cwd().name
    except OSError:  # the folder was deleted under the session
        return ""


def _flag(cmd: str, flag: str) -> str:
    m = re.search(rf"(?:^|\s){flag}[= ](\S+)", cmd)
    return m[1] if m else ""


@functools.cache
def parent() -> tuple[int | None, str] | None:
    """(the session that started this one, this one's own short name) for a helper: a Claude Code teammate, or
    a harness started from another harness's shell. None for a session of its own."""
    if not (found := harness_process()):
        return None
    pid, _, cmd = found
    if agent := _flag(cmd, "--agent-name"):
        lead = _flag(cmd, "--parent-session-id")
        for f in _claude_sessions().glob("*.json"):
            if lead and f.stem.isdigit() and claude_session(int(f.stem)).get("sessionId") == lead:
                return int(f.stem), slug(agent)
        return None, slug(agent)
    above, nested = False, False  # nested: something else (a shell) sits between the two harness processes
    for p, c in ancestors(16):
        exe = Path(c.split()[0]).name
        if above and exe in HARNESSES:
            if nested:
                return p, slug(Path(cmd.split()[0]).name)
        elif above:
            nested = True
        above = above or p == pid
    return None


def under(parent_name: str, own: str) -> str:
    """`parent.own`, the parent's part cut to fit the 40-character limit."""
    own = own[:30].rstrip("-._")
    return f"{parent_name[: 39 - len(own)].rstrip('-._')}.{own}"


def default_name() -> tuple[str, str]:
    """(name, where it comes from): PEERBUS_NAME, the name given to the Claude Code session (/rename), the title
    Claude gave it, the tmux window's name, the folder. 'user' and 'title' names outrank the last two."""
    if name := os.environ.get("PEERBUS_NAME"):
        return slug(name), "env"
    found = harness_process()
    if found and found[1] == "claude-code":
        session = claude_session(found[0])
        title, by = str(session.get("name") or ""), session.get("nameSource")
        if by in ("user", "auto") and len(re.findall(r"[a-z0-9]", _ascii(title))) >= (1 if by == "user" else 3):
            return slug(title), "user" if by == "user" else "title"  # one in another script leaves nothing to type
    if name := window():
        return name, "window"
    return slug(folder()), "folder"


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
