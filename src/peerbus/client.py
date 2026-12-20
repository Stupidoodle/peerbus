"""HTTP client for the daemon, shared by the CLI and the MCP shim. Starts the daemon when it is down."""

import contextlib
import json
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

import httpx2 as httpx

from peerbus import config


class BusError(Exception):
    pass


def connection() -> dict[str, Any]:
    """Where the bus is and how to authenticate: the arguments for every httpx client we open."""
    token = config.client_token()
    return {"base_url": config.url(), "headers": {"Authorization": f"Bearer {token}"} if token else {}}


def _request(method: str, path: str, **kwargs: Any) -> httpx.Response:
    with httpx.Client(**connection(), timeout=10) as c:
        return c.request(method, path, **kwargs)


def _error_text(r: httpx.Response) -> str:
    try:
        return str(r.json().get("error", r.text))
    except ValueError:
        return f"HTTP {r.status_code}: {r.text[:300]}"


def _call(method: str, path: str, **kwargs: Any) -> Any:
    try:
        try:
            r = _request(method, path, **kwargs)
        except httpx.ConnectError:
            ensure_daemon()
            r = _request(method, path, **kwargs)
    except httpx.TransportError as exc:  # timeouts too: a sleeping laptop or a hub across a flaky tunnel
        raise BusError(f"cannot reach the bus at {config.url()}: {exc!r}") from exc
    if r.is_error:
        raise BusError(_error_text(r))
    return r.json()


def _alive() -> bool:
    """Something answers HTTP there; a 401 (wrong token) still means up, so we must not start a second daemon."""
    try:
        _request("GET", "/api/v1/peers")
        return True
    except httpx.TransportError:
        return False


def ensure_daemon(wait_s: float = 8) -> None:
    """Start the daemon in the background if nothing answers, so no one has to remember to."""
    if _alive():
        return
    if config.remote():
        raise BusError(f"cannot reach the bus at {config.url()}")
    config.STATE.mkdir(parents=True, exist_ok=True)
    log = (config.STATE / "daemon.log").open("ab")
    # The same interpreter that runs us, so this works from a clone, uvx, pipx or the Claude plugin alike.
    subprocess.Popen(
        [sys.executable, "-m", "peerbus", "serve"], stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True
    )
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        time.sleep(0.3)
        if _alive():
            return
    raise BusError(f"daemon did not come up; see {config.STATE / 'daemon.log'}")


def join(name: str, harness: str, pid: int | None = None) -> dict[str, Any]:
    """Join; the reply's `name` is the one to use (the bus suffixes a name another live session holds)."""
    return _call("POST", "/api/v1/join", json={"name": name, "harness": harness, "pid": pid, "host": config.HOSTNAME})


def rename(old: str, new: str, harness: str, pid: int | None = None) -> dict[str, Any]:
    body = {"old": old, "new": new, "harness": harness, "pid": pid, "host": config.HOSTNAME}
    return _call("POST", "/api/v1/rename", json=body)


def leave(name: str, pid: int | None = None) -> None:
    """Take `name` off the bus; with a session pid, only if that session still owns it."""
    _call("POST", "/api/v1/leave", json={"name": name, "pid": pid, "host": config.HOSTNAME})


def peers() -> list[dict[str, Any]]:
    return _call("GET", "/api/v1/peers")


def whoami() -> dict[str, Any]:
    """What this machine's token may do on the bus (role, name, allow lists), and the bus's version."""
    return _call("GET", "/api/v1/whoami")


def grant_changed(grant_id: str) -> None:
    """Tell a running daemon a grant changed, so it ends that grant's open streams now."""
    with contextlib.suppress(httpx.TransportError):
        _request("POST", "/api/v1/grants/kick", json={"grant_id": grant_id})


def daemon_version() -> str | None:
    """The version the bus reports; '' for a daemon too old to say, None if nothing answers."""
    try:
        return _request("GET", "/api/v1/whoami").headers.get("x-peerbus-version", "")
    except httpx.TransportError:
        return None


def open_without_token() -> bool:
    """Whether the bus answers a request that carries no token, as a daemon older than token auth does."""
    try:
        with httpx.Client(base_url=config.url(), timeout=5) as c:
            return c.get("/api/v1/peers").status_code != 401
    except httpx.TransportError:
        return False


def send(sender: str, to: str, text: str) -> dict[str, Any]:
    return _call("POST", "/api/v1/send", json={"sender": sender, "to": to, "text": text})


def prompt(sender: str, text: str, timeout: float = 3) -> list[dict[str, Any]]:
    """Send what a person typed to every live peer it @-mentions; [] when it mentions none.

    For prompt hooks, which must never hold up a prompt: a short timeout, no daemon start.
    """
    with httpx.Client(**connection(), timeout=timeout) as c:
        r = c.post("/api/v1/prompt", json={"sender": sender, "text": text})
    r.raise_for_status()
    return list(r.json().get("sent", []))


def history(name: str, limit: int = 20) -> list[dict[str, Any]]:
    return _call("GET", "/api/v1/history", params={"name": name, "limit": limit})


def ack(name: str, seqs: list[int]) -> None:
    _call("POST", "/api/v1/ack", json={"name": name, "seqs": seqs})


def batches(
    path: str,
    params: dict[str, str] | None = None,
    stop: threading.Event | None = None,
    opened: Callable[[httpx.Client], None] | None = None,
) -> Iterator[list[dict[str, Any]]]:
    """Yield message batches from an SSE stream; start or wait out the daemon if it goes away.

    `opened` receives each connection's client, so another thread can set `stop` and close it.
    """
    timeout = httpx.Timeout(10, read=None)
    while not (stop and stop.is_set()):
        try:
            with httpx.Client(**connection(), timeout=timeout) as c, c.stream("GET", path, params=params) as r:
                if opened:
                    opened(c)
                if r.is_error:
                    r.read()
                    raise BusError(_error_text(r))
                for event in httpx.EventSource(r):
                    if event.event == "messages":
                        yield json.loads(event.data)
        except Exception as exc:
            if stop is not None and stop.is_set():
                return
            if isinstance(exc, httpx.ConnectError):
                with contextlib.suppress(BusError):
                    ensure_daemon()
                time.sleep(1)
            elif isinstance(exc, (httpx.RemoteProtocolError, httpx.ReadError, httpx.TimeoutException)):
                time.sleep(2)
            else:
                raise


def wait(
    name: str,
    mode: str = "listen",
    stop: threading.Event | None = None,
    opened: Callable[[httpx.Client], None] | None = None,
) -> list[dict[str, Any]] | None:
    """Block until at least one message for `name` arrives and return the batch (None if stopped)."""
    return next(batches("/api/v1/events", {"name": name, "mode": mode}, stop, opened), None)
