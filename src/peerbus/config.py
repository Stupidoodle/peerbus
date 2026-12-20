"""Runtime settings; each one can be overridden with an environment variable."""

import json
import os
import shlex
import shutil
from importlib import metadata
from pathlib import Path

PACKAGE = "peerbus"
HOST = os.environ.get("PEERBUS_HOST", "127.0.0.1")
PORT = int(os.environ.get("PEERBUS_PORT", "7787"))
URL = os.environ.get("PEERBUS_URL", f"http://{HOST}:{PORT}")
STATE = Path(
    os.environ.get("PEERBUS_HOME") or Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / PACKAGE
)
DB_PATH = Path(os.environ.get("PEERBUS_DB", STATE / "bus.db"))
CHECKOUT = Path(__file__).resolve().parents[2]  # the repo root when running from a clone or the Claude plugin

MAX_TEXT = 256_000
PAIR_LIMIT = int(os.environ.get("PEERBUS_PAIR_LIMIT", "100"))  # 0 turns the loop guard off
PAIR_WINDOW_S = 600


def _source() -> str:
    """Where uvx should get peerbus from: the git URL this copy was installed from (PEP 610), else PyPI."""
    try:
        direct = json.loads(metadata.distribution(PACKAGE).read_text("direct_url.json") or "{}")
    except metadata.PackageNotFoundError:
        return PACKAGE
    return f"git+{direct['url']}" if "vcs_info" in direct else PACKAGE


def launcher() -> list[str]:
    """A command that starts this CLI from any shell, now and later. Agents and other harnesses get this one."""
    if cmd := os.environ.get("PEERBUS_CMD"):
        return shlex.split(cmd)
    if (script := CHECKOUT / "scripts" / PACKAGE).is_file():
        return [str(script)]
    if (found := shutil.which(PACKAGE)) and not any(m in found for m in ("/uv/", "archive-v0")):
        return [found]  # a real install, not one of uvx's throwaway environments
    uvx = shutil.which("uvx") or "uvx"  # absolute, for harnesses started without the login shell's PATH
    source = _source()
    return [uvx, PACKAGE] if source == PACKAGE else [uvx, "--from", source, PACKAGE]


CLI = shlex.join(launcher())
