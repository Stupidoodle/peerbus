"""Runtime settings; each one can be overridden with an environment variable."""

import json
import os
import re
import shlex
import shutil
import socket
from importlib import metadata
from pathlib import Path
from urllib.parse import urlsplit

PACKAGE = "peerbus"
try:
    VERSION = metadata.version(PACKAGE)
except metadata.PackageNotFoundError:
    VERSION = "0"
HOST = os.environ.get("PEERBUS_HOST", "127.0.0.1")
PORT = int(os.environ.get("PEERBUS_PORT", "7787"))
STATE = Path(
    os.environ.get("PEERBUS_HOME") or Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / PACKAGE
)
DB_PATH = Path(os.environ.get("PEERBUS_DB", STATE / "bus.db"))
TOKEN_FILE = STATE / "token"  # on the hub: the token every client must send (`peerbus token`)
HUB_FILE = STATE / "hub.json"  # on other machines: which hub to use and its token (`peerbus connect`)
SERVED_FILE = STATE / "served.json"  # on a hub serving beyond localhost: where its daemon listens
HOST_FILE = STATE / "host"  # this machine's name on the bus, fixed at first use
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
LOCAL_URL = f"http://{HOST}:{PORT}"
CHECKOUT = Path(__file__).resolve().parents[2]  # the repo root when running from a clone or the Claude plugin

MAX_TEXT = 256_000
PAIR_LIMIT = int(os.environ.get("PEERBUS_PAIR_LIMIT", "100"))  # 0 turns the loop guard off
PAIR_WINDOW_S = 600
TAKEOVER_S = float(os.environ.get("PEERBUS_TAKEOVER_S", "60"))
WATCH_S = float(os.environ.get("PEERBUS_WATCH_S", "5"))  # how often a waiting listener looks at its session


def _read(path: Path) -> str:
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def _hub() -> dict[str, str]:
    try:
        return dict(json.loads(_read(HUB_FILE) or "{}"))
    except ValueError:
        return {}


def _machine_name() -> str:
    """Fixed once per machine: macOS renames itself per network, and a session whose host changed would
    collide with its own name. PEERBUS_HOSTNAME overrides (two Macs both called MacBook-Pro)."""
    if name := os.environ.get("PEERBUS_HOSTNAME") or _read(HOST_FILE):
        return name
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", socket.gethostname().split(".")[0]).strip("-.")[:63] or "host"
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        tmp = HOST_FILE.with_suffix(f".{os.getpid()}")
        tmp.write_text(name + "\n")
        os.replace(tmp, HOST_FILE)
    except OSError:
        pass
    return name


HOSTNAME = _machine_name()


def served_url() -> str:
    """Where this machine's own daemon listens when `peerbus serve` runs with a PEERBUS_HOST beyond localhost."""
    try:
        return str(json.loads(_read(SERVED_FILE) or "{}").get("url", ""))
    except ValueError:
        return ""


# Read on every call, not at import: `peerbus token` and `peerbus connect` reach running sessions and the daemon.
def url() -> str:
    return os.environ.get("PEERBUS_URL") or _hub().get("url") or served_url() or LOCAL_URL


def remote() -> bool:
    """True for any bus `peerbus serve` here would not answer (another machine, a tunnel): never start one for it.

    A hub chosen with `peerbus connect` is always remote, even an ssh tunnel on this machine's own port:
    when the tunnel drops, a daemon started here would take the port and the tunnel could not come back."""
    if _hub().get("url") and not os.environ.get("PEERBUS_URL"):
        return True
    u = urlsplit(url())
    return not (u.hostname in LOOPBACK | {HOST} and (u.port or 80) == PORT)


def serve_token() -> str:
    """The token this machine's daemon demands; empty means local clients only, no token."""
    return os.environ.get("PEERBUS_TOKEN") or _read(TOKEN_FILE)


def client_token() -> str:
    """The token to send: the hub's for the hub, this machine's own only to this machine's bus, never elsewhere."""
    if env := os.environ.get("PEERBUS_TOKEN"):
        return env
    if url() == (hub := _hub()).get("url"):
        return hub.get("token", "")
    return _read(TOKEN_FILE) if url() == served_url() or not remote() else ""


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
