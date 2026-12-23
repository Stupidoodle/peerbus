"""One bus name per agent session, shared by its MCP server and its hooks, released when the session ends.

The session is the nearest harness process above us (claude, agy, ...). Its name lives in
STATE/sessions/<pid>.name, the only place it is read from, so a rename reaches every process of the
session at once. <pid>.json next to it says where the name came from, so it can follow the session's
own name (`moved`) without undoing one that was set by hand.
"""

import contextlib
import fcntl
import json
import os
import re
import time
from collections.abc import Iterator
from typing import Any

from peerbus import config, detect
lazy from peerbus import client

DIR = config.STATE / "sessions"
KEPT = config.STATE / "names"  # names set by hand, by the harness's session id: a resumed session gets its own back


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def session_pid() -> int | None:
    found = detect.harness_process()
    return found[0] if found else None


def current(pid: int | None) -> str:
    if pid is None:
        return ""
    with contextlib.suppress(OSError):
        return (DIR / f"{pid}.name").read_text().strip()
    return ""


def _taken(skip: int) -> set[str]:
    """Names held by other live sessions; files of dead sessions are cleared on the way."""
    names: set[str] = set()
    for f in DIR.glob("*.name"):
        pid = int(f.stem) if f.stem.isdigit() else 0
        if pid == skip:
            continue
        if pid and alive(pid):
            with contextlib.suppress(OSError):
                names.add(f.read_text().strip())
        else:
            for stale in (*(f.with_suffix(x) for x in (".name", ".json", ".told", ".lock")), config.STATE / f"hook-{pid}.lock"):
                stale.unlink(missing_ok=True)
    return names


def _write(path: str, text: str) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    tmp = DIR / f"{path}.{os.getpid()}.tmp"
    tmp.write_text(text)
    os.replace(tmp, DIR / path)


def _meta(pid: int) -> dict[str, Any]:
    try:
        found = json.loads((DIR / f"{pid}.json").read_text())
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _set_meta(pid: int, **fields: object) -> None:
    _write(f"{pid}.json", json.dumps({**_meta(pid), **fields}))


def wanted() -> tuple[str, str]:
    """(the name this session should have, where it comes from); a helper sits under its parent's name."""
    if not (helper := detect.parent()):
        return detect.default_name()
    pid, own = helper
    return detect.under(current(pid) or detect.window() or detect.default_name()[0], own), "helper"


def _kept(pid: int) -> str:
    """The name set by hand for this session before it was resumed."""
    sid = re.sub(r"[^A-Za-z0-9-]", "", detect.session_id(pid))
    with contextlib.suppress(OSError):
        return (KEPT / sid).read_text().strip() if sid else ""
    return ""


def claim(preferred: str = "") -> str:
    """This session's name: the one it already has, else a free one built from `preferred` or its own name."""
    pid = session_pid()
    if pid is None:
        return preferred or detect.default_name()[0]
    if name := current(pid):
        return name
    DIR.mkdir(parents=True, exist_ok=True)
    with (DIR / ".lock").open("w") as lock:  # two sessions starting together must not both take `repo`
        fcntl.flock(lock, fcntl.LOCK_EX)
        if name := current(pid):
            return name
        base, source = wanted()
        by_hand = preferred or (_kept(pid) if source not in ("env", "user") else "")
        _set_meta(pid, base=base, source=source, pinned=bool(by_hand))
        taken, first, n = _taken(pid), by_hand or base, 2
        name = first
        while name in taken:
            name, n = detect.suffixed(first, n), n + 1
        _write(f"{pid}.name", name)
        return name


@contextlib.contextmanager
def _changing(pid: int, wait_s: float = 0.0) -> Iterator[bool]:
    """Hold this session's name while changing it here and on the bus: its hooks, its MCP server and the CLI may all
    try at once. False: another process is at it."""
    DIR.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + wait_s
    with (DIR / f"{pid}.lock").open("w") as lock:
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    yield False
                    return
                time.sleep(0.05)
        yield True


def _record(pid: int, name: str) -> None:
    if (old := current(pid)) and old != name:
        _set_meta(pid, former=[*_meta(pid).get("former", []), old][-20:])
    _write(f"{pid}.name", name)


def join(name: str) -> str:
    """Put this session on the bus and return the name it got: suffixed if another machine holds `name`."""
    pid, meta = session_pid(), {}
    if pid is not None:
        meta = _meta(pid)
    auto = pid is not None and not meta.get("pinned") and meta.get("source") != "env"
    about = client.about()
    got = str(client.join(name, detect.harness(), pid, auto, about)["name"])
    if pid is not None:
        with _changing(pid, 5):
            if current(pid) in ("", name):
                _record(pid, got)
            _set_meta(pid, window=about["window"])
            return current(pid)  # another process may have renamed it meanwhile
    return got


def rename(new: str, name: str = "") -> tuple[str, str]:
    """A rename somebody asked for: (old, new name). It stays until the session itself is renamed, resumes included.
    `name`: what a process outside any session goes by."""
    if (pid := session_pid()) is None:
        old = name or claim()
        return old, str(client.rename(old, new, detect.harness())["name"])
    claim()
    with _changing(pid, 5):
        old = current(pid)
        got = str(client.rename(old, new, detect.harness(), pid)["name"])
        _record(pid, got)
        base, source = wanted()
        _set_meta(pid, base=base, source=source, pinned=True)
    if sid := re.sub(r"[^A-Za-z0-9-]", "", detect.session_id(pid)):
        KEPT.mkdir(parents=True, exist_ok=True)
        (KEPT / sid).write_text(got + "\n")
    return old, got


def follow(name: str, pid: int | None, quick: bool = False) -> str:
    """This session's name now, after moving it on the bus if the session goes by another one (/rename, a new title,
    the tmux window). `quick`: a prompt is waiting, so do not wait for a slow bus."""
    if pid is None or not (now := current(pid)):
        return name
    if not (first := not _meta(pid)) and not moved(pid) and not _window_moved(pid):
        return now
    with _changing(pid) as ours:
        if not ours:
            return now
        now = current(pid)
        if first:
            _baseline(pid, now)
        elif base := moved(pid):
            try:
                now = str(client.rename(now, base, detect.harness(), pid, auto=True, quick=quick)["name"])
                _record(pid, now)
            except client.Refused as exc:  # a grant knows it by this name, or does not let it rename: keep it
                note(f"{now}: stays, {exc}")
            except client.BusError:
                return now  # the bus is down: the next look tries again
            base, source = wanted()
            _set_meta(pid, base=base, source=source, pinned=False, window=detect.window())
        elif _window_moved(pid):  # same name, but it is reached by its window's name too
            with contextlib.suppress(client.BusError):
                about = client.about()
                client.join(now, detect.harness(), pid, False, about, quick)
                _set_meta(pid, window=about["window"])
    return now


def _window_moved(pid: int) -> bool:
    known = _meta(pid).get("window")
    return known is not None and not detect.parent() and (now := detect.window()) != "" and now != known


def _baseline(pid: int, name: str) -> None:
    """A session from before names followed: keep its name, and if nothing it is called explains that, for good."""
    base, source = wanted()
    known = {base, detect.window(), detect.slug(detect.folder())} - {""}
    by_hand = not any(re.fullmatch(rf"{re.escape(k)}(-\d+)*", name) for k in known)
    _set_meta(pid, base=base, source=source, pinned=by_hand)


def note(line: str) -> None:
    with contextlib.suppress(OSError), (config.STATE / "hook.log").open("a") as log:
        log.write(f"{time.strftime('%F %T')} {line}\n")


def mine(pid: int | None, name: str) -> bool:
    """Whether `name` is this session's, now or before a rename; '' counts, as no name asked for."""
    return pid is not None and (name in ("", current(pid)) or name in _meta(pid).get("former", []))


def moved(pid: int | None) -> str:
    """The name the session goes by now, if the bus does not know it yet; '' if there is nothing to do.

    A session that has had a name or title keeps it while the next one is still missing (after /clear), and
    a name set on the bus by hand gives way only to a later /rename of the session itself.
    """
    if pid is None or not (meta := _meta(pid)):
        return ""
    base, source = wanted()
    if base == meta.get("base") and source == meta.get("source"):
        return ""
    if meta.get("pinned") and source != "user":
        return ""
    if meta.get("source") in ("user", "title") and source in ("window", "folder"):
        return ""
    return "" if re.fullmatch(rf"{re.escape(base)}(-\d+)?", current(pid)) else base


def told(pid: int | None, name: str) -> bool:
    """Whether the person was already told that this session is called `name`; from now on they were."""
    if pid is None:
        return True
    with contextlib.suppress(OSError):
        if (DIR / f"{pid}.told").read_text() == name:
            return True
    _write(f"{pid}.told", name)
    return False
