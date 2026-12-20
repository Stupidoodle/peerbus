"""One bus name per agent session, shared by its MCP server and its hooks, released when the session ends.

The session is the nearest harness process above us (claude, agy, ...). Its name lives in
STATE/sessions/<pid>.name, so a rename reaches the hook listener, and two sessions started in
the same folder get `repo` and `repo-2` instead of fighting over one name.
"""

import contextlib
import fcntl
import os

from peerbus import config, detect

DIR = config.STATE / "sessions"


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
            f.unlink(missing_ok=True)
    return names


def _write(pid: int, name: str, replace: bool) -> bool:
    tmp = DIR / f"{pid}.{os.getpid()}.tmp"
    tmp.write_text(name)
    try:
        if replace:
            os.replace(tmp, DIR / f"{pid}.name")
            return True
        os.link(tmp, DIR / f"{pid}.name")  # atomic: fails if another process of this session got there first
        return True
    except FileExistsError:
        return False
    finally:
        tmp.unlink(missing_ok=True)


def claim(preferred: str = "") -> str:
    """This session's name: the one it already has, else a free one built from `preferred` or the default."""
    base = preferred or detect.default_name()
    pid = session_pid()
    if pid is None:
        return base
    DIR.mkdir(parents=True, exist_ok=True)
    if name := current(pid):
        return name
    with (DIR / ".lock").open("w") as lock:  # two sessions starting together must not both take `repo`
        fcntl.flock(lock, fcntl.LOCK_EX)
        if name := current(pid):
            return name
        taken, name, n = _taken(pid), base, 2
        while name in taken:
            name, n = detect.suffixed(base, n), n + 1
        if not _write(pid, name, replace=False):
            return current(pid) or name
        return name


def adopt(name: str, assigned: str) -> str:
    """Keep the name the bus handed out (it suffixes a name another machine holds) and return it."""
    if assigned != name:
        rename(assigned)
    return assigned


def rename(name: str) -> None:
    if (pid := session_pid()) is not None:
        DIR.mkdir(parents=True, exist_ok=True)
        _write(pid, name, replace=True)
