"""peerbus command line: run the daemon, join, send, listen (the wake primitive), tail, or serve MCP."""

import argparse
import os
import queue
import sys
import threading
import time
from typing import Any

lazy import fcntl
lazy from peerbus import client, config, detect, envelope, identity
lazy from peerbus import daemon
lazy from peerbus import mcp_server
lazy from peerbus import setup


def _join(a: argparse.Namespace) -> None:
    joined = client.join(a.name, a.harness or detect.harness())
    print(f"joined as {joined['name']}. peers: {', '.join(p['name'] for p in joined['peers'])}")
    print(f"arm your wake listener as a BACKGROUND task: {config.CLI} listen {joined['name']}")


def _peers(_: argparse.Namespace) -> None:
    for p in client.peers():
        seen = time.strftime("%H:%M:%S", time.localtime(p["last_seen"]))
        print(f"{p['name']:<24} {p['harness']:<14} {p['mode'] or 'asleep':<10} seen {seen}")


def _rename(a: argparse.Namespace) -> None:
    old = identity.claim()
    renamed = client.rename(old, detect.slug(a.name), detect.harness(), identity.session_pid())
    identity.rename(renamed["name"])
    print(f"{old} is now {renamed['name']}")


def _leave(a: argparse.Namespace) -> None:
    client.leave(a.name)
    print(f"{a.name} left the bus")


def _send(a: argparse.Namespace) -> None:
    sender = a.sender or os.environ.get("PEERBUS_NAME", "") or identity.current(identity.session_pid())
    if not sender:
        raise client.BusError("say who you are: --as <your-name> (or set PEERBUS_NAME)")
    r = client.send(sender, a.to, " ".join(a.text))
    state = "woken now" if r["listening"] else "queued until they listen"
    print(f"sent #{r['seq']} to {r['to']} ({state})")


def _history(a: argparse.Namespace) -> None:
    for m in client.history(a.name, a.limit):
        at = time.strftime("%H:%M:%S", time.localtime(m["created_at"]))
        print(f"{at} #{m['seq']} {m['sender']} -> {m['recipient']}: {m['text']}")


def _listen(a: argparse.Namespace) -> None:
    if a.hook:
        _hook_listen()
        return
    name = a.name or identity.claim()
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
    client.join(name, detect.harness(), pid)
    while True:
        got = _wait_watching(name, pid)
        if got is None:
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
        except Exception as exc:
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


def _tail(_: argparse.Namespace) -> None:
    for batch in client.batches("/api/v1/tail"):
        for m in batch:
            at = time.strftime("%H:%M:%S", time.localtime(m["created_at"]))
            print(f"{at} #{m['seq']} {m['sender']} -> {m['recipient']}: {m['text']}", flush=True)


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
