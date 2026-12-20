"""peerbus command line: run the daemon, join, send, listen (the wake primitive), tail, or serve MCP."""

import argparse
import contextlib
import getpass
import json
import os
import queue
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any
lazy import fcntl

lazy from peerbus import (
    access_cli,
    client,
    config,
    daemon,
    detect,
    envelope,
    identity,
    mcp_server,
    setup,
)


def _join(a: argparse.Namespace) -> None:
    joined = client.join(a.name, a.harness or detect.harness(), identity.session_pid())
    name = identity.adopt(a.name, joined["name"])
    print(f"joined as {name}. peers: {', '.join(p['name'] for p in joined['peers'])}")
    print(f"arm your wake listener as a BACKGROUND task: {config.CLI} listen {name}")


def _peers(_: argparse.Namespace) -> None:
    for p in client.peers():
        seen = time.strftime("%H:%M:%S", time.localtime(p["last_seen"]))
        print(f"{p['name']:<24} {p.get('host') or '-':<14} {p['harness']:<14} {p['mode'] or 'asleep':<10} seen {seen}")
    _warn_if_stale()


def _older(theirs: str, ours: str) -> bool:
    def parts(v: str) -> tuple[int, ...]:
        return tuple(int(x) for x in re.findall(r"\d+", v)[:3]) or (0,)

    return parts(theirs) < parts(ours)


def _warn_if_stale() -> None:
    """This machine's daemon outlives upgrades; say so when it is older than this CLI."""
    if config.remote() or (theirs := client.daemon_version()) is None or not _older(theirs, _version()):
        return
    print(
        f"note: the bus daemon runs peerbus {theirs or 'older than 0.5'}, this is {_version()}; new features and "
        f"access rules apply once it restarts: {config.CLI} restart",
        file=sys.stderr,
    )


def _restart(_: argparse.Namespace) -> None:
    """Replace this machine's daemon with the installed version; sessions reconnect by themselves."""
    if config.remote():
        raise client.BusError(f"the bus at {config.url()} runs on another machine: restart it there")
    pid = None
    with contextlib.suppress(client.BusError):
        pid = client.whoami().get("pid")
    if not pid:  # a daemon older than whoami: find it by its port
        out = subprocess.run(["lsof", "-ti", f"tcp:{config.PORT}", "-sTCP:LISTEN"], capture_output=True, text=True, check=False)
        pid = int(out.stdout.split()[0]) if out.stdout.split() else None
    command = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True, check=False).stdout
    if pid and not re.search(r"\bpeerbus serve\b", command):  # only ever stop a peerbus daemon
        raise client.BusError(f"port {config.PORT} is held by pid {pid}, which is not peerbus: not stopping it")
    if pid:
        os.kill(pid, signal.SIGTERM)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and client.daemon_version() is not None:
            time.sleep(0.2)
    client.ensure_daemon()
    print(f"bus daemon restarted: peerbus {client.daemon_version()}")


def _write_private(path: Path, text: str) -> None:
    """Write a secret-bearing file readable by this user only, atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text + "\n")
    os.replace(tmp, path)


def _token(a: argparse.Namespace) -> None:
    if a.new or not config.TOKEN_FILE.exists():
        _write_private(config.TOKEN_FILE, secrets.token_urlsafe(32))
    require_enforcing(grants=False)
    print(config.TOKEN_FILE.read_text().strip())
    print(f"on your other machines: {config.CLI} connect <this bus's URL>, then paste the token", file=sys.stderr)


def require_enforcing(grants: bool) -> None:
    """Hand out no secret the running daemon would ignore: offer a restart in a terminal, else refuse."""
    if config.remote() or (theirs := client.daemon_version()) is None:
        return  # another machine's bus, or none running: the next daemon starts from this code
    if not client.open_without_token() and not (grants and _older(theirs, "0.5.0")):
        return
    what = f"the running bus daemon (peerbus {theirs or 'older than 0.5'}) cannot enforce this"
    if sys.stdin.isatty() and sys.stderr.isatty():
        print(f"{what}. Restart it now? [Y/n] ", end="", file=sys.stderr, flush=True)
        if sys.stdin.readline().strip().lower() in ("", "y", "yes"):
            _restart(argparse.Namespace())
            return
    raise client.BusError(f"{what} yet: run {config.CLI} restart first")


def _connect(a: argparse.Namespace) -> None:
    if a.off:
        config.HUB_FILE.unlink(missing_ok=True)
        print("using this machine's own bus again")
        return
    if shadow := [v for v in ("PEERBUS_URL", "PEERBUS_TOKEN") if os.environ.get(v)]:
        raise client.BusError(f"{' and '.join(shadow)} set in this shell would override the saved hub: unset first")
    if not a.url.startswith(("http://", "https://")):
        raise client.BusError("give the hub's URL, e.g. https://hub.your-tailnet.ts.net")
    token = os.environ.get("PEERBUS_TOKEN") or (
        getpass.getpass("token (from `peerbus token` on the hub): ") if sys.stdin.isatty() else sys.stdin.readline()
    )
    _write_private(config.HUB_FILE, json.dumps({"url": a.url.rstrip("/"), "token": token.strip()}))
    try:
        me = client.whoami()
    except client.BusError as exc:
        if "404" not in str(exc) and "Not Found" not in str(exc):
            config.HUB_FILE.unlink(missing_ok=True)
            raise
        me = {"role": "admin", "count": len(client.peers())}  # a hub older than whoami
    scope = "" if me["role"] == "admin" else f" as {me['name']} ({me['role']}, reaches {', '.join(me['allow_to']) or 'no one'})"
    print(f"connected to {config.url()}{scope}. Sessions started from now on use it.")


def _rename(a: argparse.Namespace) -> None:
    old = identity.claim()
    renamed = client.rename(old, detect.slug(a.name), detect.harness(), identity.session_pid())
    identity.rename(renamed["name"])
    print(f"{old} is now {renamed['name']}")


def _leave(a: argparse.Namespace) -> None:
    client.leave(a.name)
    print(f"{a.name} left the bus")


def _bound_name() -> str:
    """The one name a hub's token for this machine allows, so the CLI works outside a session; '' for the bus token."""
    if not config.remote():
        return ""
    with contextlib.suppress(client.BusError, KeyError):
        me = client.whoami()
        if me["role"] != "admin" and not str(me["name"]).endswith("*"):
            return str(me["name"])
    return ""


def _send(a: argparse.Namespace) -> None:
    named = a.sender or os.environ.get("PEERBUS_NAME", "")
    sender = named or _bound_name() or identity.current(identity.session_pid())
    if not sender:
        raise client.BusError("say who you are: --as <your-name> (or set PEERBUS_NAME)")
    r = client.send(sender, a.to, " ".join(a.text))
    for s in [r, *r.get("cc", [])]:
        print(f"sent #{s['seq']} to {s['to']} ({'woken now' if s['listening'] else 'queued until they listen'})")


def _history(a: argparse.Namespace) -> None:
    for m in client.history(a.name, a.limit):
        print(envelope.line(m))


def _listen(a: argparse.Namespace) -> None:
    if a.hook:
        _hook_listen()
        return
    name = a.name or _bound_name() or identity.claim()
    batch = client.wait(name)
    print(envelope.render(name, batch), flush=True)
    client.ack(name, [m["seq"] for m in batch])


def _hook_listen() -> None:
    """Claude Code asyncRewake hook: block until mail, print it to stderr, exit 2 to wake the session.

    SessionStart and every Stop fire one; a lock keeps a single listener per session. It stands
    down when a peerbus channel is live (no double wakes), follows bus_rename, and exits when its
    session is gone, so an orphan never swallows mail meant for the next session.
    """
    if detect.any_channel():
        return
    pid, name = identity.session_pid(), identity.claim()
    config.STATE.mkdir(parents=True, exist_ok=True)
    lock = (config.STATE / f"hook-{pid or name}.lock").open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return
    try:
        name = identity.adopt(name, client.join(name, detect.harness(), pid)["name"])
        _hook_wait(name, pid)
    except client.BusError as exc:  # hub unreachable or token wrong: no error on every turn, a log line instead
        with (config.STATE / "hook.log").open("a") as log:
            log.write(f"{time.strftime('%F %T')} {name}: {exc}\n")


def _hook_wait(name: str, pid: int | None) -> None:
    while True:
        got = _wait_watching(name, pid)
        if got is None:  # the session ended: free its name now, not after the remote TTL
            with contextlib.suppress(client.BusError):
                client.leave(name, pid)
            return
        if isinstance(got, str):
            name = got
            continue
        print(envelope.render(name, got, rearm=False), file=sys.stderr, flush=True)
        client.ack(name, [m["seq"] for m in got])
        sys.exit(2)


def _wait_watching(name: str, pid: int | None) -> list[dict[str, Any]] | str | None:
    """Wait for mail; every 5 s check the session: None if it ended, the new name if it was renamed."""
    box: queue.Queue[Any] = queue.Queue()
    stop, conns = threading.Event(), []

    def wait() -> None:
        try:
            box.put(client.wait(name, "hook", stop, conns.append))
        except Exception as exc:  # noqa: BLE001  any failure goes back to the waiting thread
            box.put(exc)

    def drop_stream() -> None:  # no orphan stream left listening under the old name
        stop.set()
        for c in conns:
            c.close()

    threading.Thread(target=wait, daemon=True).start()
    while True:
        try:
            got = box.get(timeout=5)
        except queue.Empty:
            if pid is not None and not identity.alive(pid):
                return None
            if (now := identity.current(pid)) and now != name:
                drop_stream()
                return now
            continue
        if isinstance(got, Exception):
            raise got
        return got


def _prompt_hook() -> None:
    """Prompt hook (Claude Code UserPromptSubmit): send what the user typed to every live peer it
    @-mentions, then tell the session's agent it went out, so the agent knows and does not resend.

    It fails open: no @, no bus, an old daemon or any error, and the prompt goes on untouched.
    """
    try:
        text = str(json.loads(sys.stdin.read() or "{}").get("prompt") or "")
        if "@" not in text:
            return
        name = identity.current(identity.session_pid()) or _bound_name() or identity.claim()
        sent = client.prompt(name, text)
    except Exception as exc:  # noqa: BLE001  a hook must never stand between the user and their agent
        with contextlib.suppress(OSError), (config.STATE / "hook.log").open("a") as log:
            log.write(f"{time.strftime('%F %T')} prompt hook: {exc!r}\n")
        return
    if not sent:
        return
    done = ", ".join(f"{s['to']} (#{s['seq']}, {'woken now' if s['listening'] else 'queued'})" for s in sent)
    note = (
        f"[peerbus] The user's message above was already delivered to {done}. Do not send it again with "
        "bus_send; any reply arrives by itself. Carry on with the rest of the prompt, if there is any."
    )
    out = {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": note}}
    print(json.dumps({**out, "systemMessage": f"peerbus: sent to {done}"}))


def _tail(_: argparse.Namespace) -> None:
    for batch in client.batches("/api/v1/tail"):
        shown: set[str] = set()
        for m in batch:  # a message to several peers arrives as one copy each: print it once
            if group := m.get("group_id"):
                if group in shown:
                    continue
                shown.add(group)
                print(envelope.line(m, [c["recipient"] for c in batch if c.get("group_id") == group]), flush=True)
            else:
                print(envelope.line(m), flush=True)


def _version() -> str:
    from importlib.metadata import version

    return version("peerbus")


def main() -> None:
    p = argparse.ArgumentParser(prog="peerbus", description=__doc__)
    p.add_argument("--version", action="version", version=f"peerbus {_version()}")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve", help="run the bus daemon").set_defaults(fn=lambda _: daemon.serve())
    m = sub.add_parser("mcp", help="stdio MCP server for harnesses")
    m.add_argument("--name", default="", help="bus name (default: PEERBUS_NAME, tmux window, folder)")
    m.set_defaults(fn=lambda a: mcp_server.run(a.name))
    j = sub.add_parser("join", help="join the bus under a name")
    j.add_argument("name")
    j.add_argument("--harness", default="")
    j.set_defaults(fn=_join)
    sub.add_parser("peers", help="who is on the bus").set_defaults(fn=_peers)
    rn = sub.add_parser("rename", help="change this session's bus name (its unread mail and waking follow)")
    rn.add_argument("name")
    rn.set_defaults(fn=_rename)
    lv = sub.add_parser("leave", help="take a name off the bus (its messages stay in history)")
    lv.add_argument("name")
    lv.set_defaults(fn=_leave)
    s = sub.add_parser("send", help="text a peer")
    s.add_argument("--as", dest="sender", default="")
    s.add_argument("to")
    s.add_argument("text", nargs="+")
    s.set_defaults(fn=_send)
    h = sub.add_parser("history", help="recent messages to or from a name")
    h.add_argument("name")
    h.add_argument("-n", "--limit", type=int, default=20)
    h.set_defaults(fn=_history)
    li = sub.add_parser("listen", help="block until mail arrives, print it, exit (run as a background task)")
    li.add_argument("name", nargs="?", default="", help="default: this session's name (tmux window, else folder)")
    li.add_argument("--hook", action="store_true", help="run as a Claude Code asyncRewake hook (stderr, exit 2)")
    li.set_defaults(fn=_listen)
    sub.add_parser("tail", help="watch all bus traffic live").set_defaults(fn=_tail)
    pr = sub.add_parser("prompt", help="prompt hook: send a typed @name message to that peer")
    pr.add_argument("--hook", action="store_true", required=True, help="read the hook's JSON on stdin")
    pr.set_defaults(fn=lambda _: _prompt_hook())
    tk = sub.add_parser("token", help="on the hub: print the token other machines need (created on first use)")
    tk.add_argument("--new", action="store_true", help="replace it; every other machine must connect again")
    tk.set_defaults(fn=_token)
    cn = sub.add_parser("connect", help="use the bus on another machine (Tailscale, WireGuard, LAN)")
    cn.add_argument("url", nargs="?", default="", help="the hub, e.g. https://hub.your-tailnet.ts.net")
    cn.add_argument("--off", action="store_true", help="go back to this machine's own bus")
    cn.set_defaults(fn=_connect)
    sub.add_parser("restart", help="replace this machine's bus daemon with the installed version").set_defaults(fn=_restart)
    access_cli.register(sub)
    st = sub.add_parser("setup", help="wire peerbus into Claude Code, agy and Strix (asks before each change)")
    st.add_argument("--yes", action="store_true", help="accept every step; the optional root step stays off")
    st.add_argument("--allowlist", action="store_true", help="with --yes: also run the root channel-allowlist step")
    st.add_argument("--dry-run", action="store_true", help="only print what would change")
    st.set_defaults(fn=lambda a: setup.run(a.yes, a.dry_run, a.allowlist))
    a = p.parse_args()
    try:
        a.fn(a)
    except client.BusError as exc:
        print(f"peerbus: {exc}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        pass
