"""Which session a name means: one listener per name, renames, ended sessions, agy's /clear, helpers.

Sessions here are real processes that `ps` shows as `agy` or `claude`, because that is how peerbus finds them.
"""

import contextlib
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import Bus

from peerbus import client, detect, identity

PY = sys.executable


@pytest.fixture
def qbus(bus: Bus) -> Bus:
    bus.stop()
    bus.env |= {"PEERBUS_WATCH_S": "0.3", "PEERBUS_TAKEOVER_S": "3"}
    bus.start()
    return bus


DETACH = """
import os, sys, time
me = os.getpid()
if child := os.fork():
    print(child)
    sys.exit()
while os.getppid() == me:
    time.sleep(0.01)
os.setsid()
out = os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT, 0o600)
os.dup2(out, 1); os.dup2(out, 2)
os.execv("/bin/bash", [sys.argv[2], "-c", *sys.argv[3:]])
"""


class Agent:
    """A session: a shell that `ps` shows as `exe`, detached, so that it is no helper of an agent running the tests."""

    def __init__(self, bus: Bus, script: str, cwd: Path, exe: str = "agy", *args: str, **env: str) -> None:
        cwd.mkdir(parents=True, exist_ok=True)
        self.log = cwd.with_name(f"{cwd.name}.out")
        run = [PY, "-c", DETACH, str(self.log), exe, f"{script}\n:", *args]  # `:` so that bash never execs the last command
        self.pid = int(subprocess.run(run, cwd=cwd, env=bus.env | env, capture_output=True, text=True, check=True).stdout)

    def output(self) -> str:
        assert until(lambda: not identity.alive(self.pid), 40), "the session did not finish"
        return self.log.read_text()

    def kill(self) -> None:
        os.kill(self.pid, signal.SIGKILL)

    def close(self) -> None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(self.pid, signal.SIGKILL)


def join(bus: Bus, name: str, **more: object) -> str:
    return str(bus.call("POST", "/api/v1/join", json={"name": name, "harness": "t", "host": "hub", **more}).json()["name"])


def send(bus: Bus, to: str, text: str, sender: str = "boss") -> dict[str, object]:
    r = bus.call("POST", "/api/v1/send", json={"sender": sender, "to": to, "text": text})
    return {"status": r.status_code, **r.json()}


def names(bus: Bus) -> set[str]:
    return {p["name"] for p in bus.call("GET", "/api/v1/peers").json()}


def texts(bus: Bus, name: str, mine: str = "") -> list[str]:
    return [m["text"] for m in bus.call("GET", f"/api/v1/history?name={name}{mine}").json()]


def until(check: object, seconds: float = 12) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():  # type: ignore[operator]
            return True
        time.sleep(0.1)
    return False


def listener(bus: Bus, name: str) -> subprocess.Popen[str]:
    return subprocess.Popen([PY, "-m", "peerbus", "listen", name], env=bus.env, stdout=subprocess.PIPE, text=True)


def test_one_message_goes_to_one_listener(qbus: Bus) -> None:
    first = listener(qbus, "homelab")
    assert until(lambda: "homelab" in names(qbus))
    time.sleep(1)
    second = listener(qbus, "homelab")
    time.sleep(1.5)
    assert send(qbus, "homelab", "DO ONCE")["status"] == 200
    assert "DO ONCE" in second.communicate(timeout=10)[0]
    time.sleep(1.5)
    assert first.poll() is None, "the older listener got the same message"
    send(qbus, "homelab", "NEXT")  # the newer one is back once its agent is done, so the older one still waits
    time.sleep(1)
    assert first.poll() is None, "the older listener took the next job while the newer one's agent was at work"
    out = first.communicate(timeout=15)[0]  # nobody came back: better late than never
    assert "NEXT" in out and "DO ONCE" not in out


def test_a_listener_ends_with_its_session_and_its_name_takes_no_mail(qbus: Bus, tmp_path: Path) -> None:
    session = Agent(qbus, f"'{PY}' -m peerbus listen > '{tmp_path}/out' & sleep 60", tmp_path / "ghost")
    assert until(lambda: any(p["listening"] for p in qbus.call("GET", "/api/v1/peers").json()))
    session.kill()
    assert until(lambda: "ghost" not in names(qbus))
    r = send(qbus, "ghost", "lost")
    assert r["status"] == 404 and "nothing was sent" in str(r["error"])
    assert texts(qbus, "ghost") == []


def test_an_ended_session_is_refused_with_a_hint_not_a_guess(qbus: Bus) -> None:
    dead = subprocess.Popen(["true"])
    dead.wait()
    join(qbus, "mirroir", pid=dead.pid)
    join(qbus, "github-runner-setup", pid=os.getpid(), window="friend-2", folder="vitomed-mcp")
    r = send(qbus, "mirroir", "x")
    assert r["status"] == 404 and "has ended" in str(r["error"]) and "ask the user" in str(r["error"])
    r = send(qbus, "friend", "x")
    assert r["status"] == 404 and "github-runner-setup (friend-2, vitomed-mcp)" in str(r["error"])
    assert texts(qbus, "github-runner-setup") == []


def test_mail_follows_a_rename_and_so_does_a_process_that_missed_it(qbus: Bus) -> None:
    me = os.getpid()
    join(qbus, "idle", pid=me)
    join(qbus, "friend", pid=os.getppid())
    qbus.call("POST", "/api/v1/rename", json={"old": "idle", "new": "offsec", "harness": "t", "pid": me, "host": "hub"})
    r = send(qbus, "idle", "to the old name", "friend")
    assert r["status"] == 200 and r["to"] == "offsec"
    r = send(qbus, "friend", "sent under the old name", "idle")
    assert r["status"] == 200
    assert names(qbus) == {"offsec", "friend"}, "the old name came back as a peer nobody reads"
    last = qbus.call("GET", "/api/v1/history?name=friend").json()[-1]
    assert last["sender"] == "offsec"
    assert texts(qbus, "idle", "&mine=1") == ["to the old name", "sent under the old name"]
    sent = qbus.call("POST", "/api/v1/prompt", json={"sender": "friend", "text": "@idle hey"}).json()["sent"]
    assert [s["to"] for s in sent] == ["offsec"]


def test_own_history_spans_a_rename(qbus: Bus) -> None:
    me = os.getpid()
    join(qbus, "peerbus", pid=me)
    send(qbus, "peerbus", "before")
    qbus.call("POST", "/api/v1/rename", json={"old": "peerbus", "new": "onboarding", "harness": "t", "pid": me, "host": "hub"})
    send(qbus, "onboarding", "after")
    assert texts(qbus, "onboarding", "&mine=1") == ["before", "after"]


def test_the_window_name_is_an_address_unless_two_sessions_share_it(qbus: Bus) -> None:
    join(qbus, "hinge-crm-empty-candidate-deck", pid=os.getpid(), window="crm")
    join(qbus, "offsec.reviewer", pid=os.getpid(), window="crm", helper=True)
    assert send(qbus, "crm", "hi")["to"] == "hinge-crm-empty-candidate-deck"
    join(qbus, "second", pid=os.getppid(), window="crm")
    r = send(qbus, "crm", "which one")
    assert r["status"] == 409 and "hinge-crm-empty-candidate-deck or second" in str(r["error"])
    assert "which one" not in texts(qbus, "second")


def test_a_new_session_does_not_get_an_earlier_namesakes_mail(qbus: Bus) -> None:
    old = subprocess.Popen(["sleep", "60"])
    join(qbus, "strix", pid=old.pid, session="s1")
    send(qbus, "strix", "FOR THE OLD SCAN")
    old.kill()
    old.wait()
    join(qbus, "strix", pid=os.getpid(), session="s2")
    send(qbus, "strix", "for the new one")
    assert texts(qbus, "strix", "&mine=1") == ["for the new one"]
    assert texts(qbus, "strix") == ["FOR THE OLD SCAN", "for the new one"]  # the user still sees all of it
    out = listener(qbus, "strix").communicate(timeout=15)[0]
    assert "for the new one" in out and "OLD SCAN" not in out


def test_a_resumed_session_gets_the_mail_it_missed(qbus: Bus) -> None:
    old = subprocess.Popen(["sleep", "60"])
    join(qbus, "crm", pid=old.pid, session="same")
    send(qbus, "crm", "while you were out")
    old.kill()
    old.wait()
    join(qbus, "crm", pid=os.getpid(), session="same")
    assert "while you were out" in listener(qbus, "crm").communicate(timeout=15)[0]


def test_a_typed_name_that_reaches_nobody_is_reported(qbus: Bus) -> None:
    join(qbus, "backend", pid=os.getpid())

    def missed(text: str) -> list[dict[str, object]]:
        return qbus.call("POST", "/api/v1/prompt", json={"sender": "me", "text": text}).json()["missed"]

    assert missed("@bakend ping") == [{"name": "bakend", "near": ["backend"]}]
    assert missed("send your findings via peerbus to the offsec session @offsec") == [{"name": "offsec", "near": []}]
    assert missed("add @dataclass here and bump @types/node") == []
    assert missed("tell @backend hi") == []


AGY = """
exec 9<>"$SHOWN/A.lock"
ANTIGRAVITY_CONVERSATION_ID=A "$PY" -m peerbus listen > "$OUT/A" 2>&1 &
until [ -e "$OUT/clear" ]; do sleep 0.1; done
exec 9>&-; exec 8<>"$SHOWN/B.lock"
ANTIGRAVITY_CONVERSATION_ID=B "$PY" -m peerbus listen > "$OUT/B" 2>&1 &
sleep 60
"""


def test_after_agys_clear_mail_goes_to_the_conversation_on_screen(qbus: Bus, tmp_path: Path) -> None:
    shown = tmp_path / "antigravity-cli" / "presence"
    shown.mkdir(parents=True)
    window = Agent(qbus, AGY, tmp_path / "homelab", SHOWN=str(shown), OUT=str(tmp_path), PY=PY)
    try:
        assert until(lambda: any(p["listening"] for p in qbus.call("GET", "/api/v1/peers").json()))
        (tmp_path / "clear").touch()
        time.sleep(4)
        assert names(qbus) == {"homelab"}
        assert send(qbus, "homelab", "CRM JOB")["status"] == 200
        assert until(lambda: "CRM JOB" in (tmp_path / "B").read_text())
        time.sleep(1)
        send(qbus, "homelab", "SECOND JOB")  # B has not listened again yet: it waits, it does not go to A
        time.sleep(2)
        assert (tmp_path / "A").read_text() == ""
        assert qbus.call("GET", "/api/v1/history?name=homelab").json()[-1]["delivered_at"] is None
    finally:
        window.close()


DRIVE = """
import json, subprocess, sys, time
p = subprocess.Popen([sys.executable, "-m", "peerbus", "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                     stderr=subprocess.DEVNULL, text=True)
def rpc(i, method, params):
    p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method, "params": params} | ({"id": i} if i else {})) + "\\n")
    p.stdin.flush()
    while i:
        r = json.loads(p.stdout.readline())
        if r.get("id") == i:
            return r["result"]
def tool(i, name, **a):
    r = rpc(i, "tools/call", {"name": name, "arguments": a})
    return r.get("structuredContent") or r["content"][0]["text"]
rpc(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}})
rpc(0, "notifications/initialized", {})
time.sleep(1.5)
before = tool(2, "bus_peers")["me"]
subprocess.run([sys.executable, "-m", "peerbus", "rename", "newname"], stdout=subprocess.DEVNULL)
after = tool(3, "bus_peers")["me"]
sent = tool(4, "bus_send", to="other", text="hi")
bad = tool(5, "bus_send", to="nobody-here", text="hi")
print(json.dumps([before, after, sent, bad]))
p.stdin.close(); p.wait(10)
"""


def test_a_rename_in_the_shell_reaches_the_mcp_server(qbus: Bus, tmp_path: Path) -> None:
    join(qbus, "other", pid=os.getpid())
    (tmp_path / "drive.py").write_text(DRIVE)
    out = Agent(qbus, f"'{PY}' '{tmp_path}/drive.py'", tmp_path / "myrepo").output()
    before, after, sent, bad = json.loads(out.strip().splitlines()[-1])
    assert (before, after) == ("myrepo", "newname")
    assert sent["to"] == "other" and sent["wake"]
    assert qbus.call("GET", "/api/v1/history?name=other").json()[-1]["sender"] == "newname"
    assert "ask the user" in bad


def session_file(folder: Path, pid: int, **fields: object) -> None:
    (folder / "sessions").mkdir(exist_ok=True)
    (folder / "sessions" / f"{pid}.json").write_text(json.dumps({"pid": pid, **fields}))


def test_a_claude_session_follows_its_own_name(qbus: Bus, tmp_path: Path) -> None:
    claude = tmp_path / "claude"
    claude.mkdir()
    listen = f"'{PY}' -m peerbus listen --hook & sleep 60"
    hook = Agent(qbus, listen, tmp_path / "bumble-api", "claude", CLAUDE_CONFIG_DIR=str(claude))
    try:
        assert until(lambda: names(qbus) == {"bumble-api"})
        session_file(claude, hook.pid, name="Hinge CRM empty deck", nameSource="auto", sessionId="s")
        assert until(lambda: names(qbus) == {"hinge-crm-empty-deck"})
        session_file(claude, hook.pid, name="mirroir", nameSource="user", sessionId="s")
        assert until(lambda: names(qbus) == {"mirroir"})
        session_file(claude, hook.pid, sessionId="s2")  # /clear: no title yet, so it keeps its name
        time.sleep(1)
        assert names(qbus) == {"mirroir"}
        assert send(qbus, "bumble-api", "old name")["to"] == "mirroir"
    finally:
        hook.close()


@pytest.fixture
def session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """This test process as a Claude Code session, with its files under tmp_path."""
    for var in ("PEERBUS_NAME", "TMUX_PANE", "CLAUDE_CODE_SESSION_ID"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(detect, "harness_process", lambda: (os.getpid(), "claude-code", "claude"))
    monkeypatch.setattr(detect, "parent", lambda: None)
    monkeypatch.setattr(identity, "DIR", tmp_path / "state")
    monkeypatch.setattr(identity, "KEPT", tmp_path / "names")
    monkeypatch.setattr(client, "rename", lambda old, new, *a, **k: {"name": new})
    monkeypatch.setattr(client, "join", lambda name, *a, **k: {"name": name})
    (tmp_path / "myrepo").mkdir()
    monkeypatch.chdir(tmp_path / "myrepo")
    return tmp_path


def test_where_a_name_comes_from(session: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert detect.default_name() == ("myrepo", "folder")
    monkeypatch.setattr(detect, "window", lambda: "crm")
    assert detect.default_name() == ("crm", "window")
    session_file(session, os.getpid(), name="s052-84", nameSource="derived")
    assert detect.default_name() == ("crm", "window")
    session_file(session, os.getpid(), name="Hinge CRM", nameSource="auto")
    assert detect.default_name() == ("hinge-crm", "title")
    session_file(session, os.getpid(), name="mirroir", nameSource="user")
    assert detect.default_name() == ("mirroir", "user")
    monkeypatch.setenv("PEERBUS_NAME", "ci")
    assert detect.default_name() == ("ci", "env")


def test_a_name_set_by_hand_stays_until_the_session_is_renamed(session: Path) -> None:
    pid = os.getpid()
    assert identity.claim() == "myrepo"
    assert identity.rename("api") == ("myrepo", "api")
    session_file(session, pid, name="Some title", nameSource="auto", sessionId="s1")
    assert identity.moved(pid) == ""
    session_file(session, pid, name="deck", nameSource="user", sessionId="s1")
    assert identity.moved(pid) == "deck"


def test_a_resumed_session_gets_the_name_set_by_hand_back(session: Path) -> None:
    pid = os.getpid()
    session_file(session, pid, sessionId="s1")
    identity.rename("api")
    for f in identity.DIR.glob("*"):
        f.unlink()  # the process ended; the next one resumes the same session
    assert identity.claim() == "api"


def test_a_suffix_is_not_a_move(session: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client, "join", lambda name, *a, **k: {"name": f"{name}-2"})  # the bus found `myrepo` taken
    assert identity.join(identity.claim()) == "myrepo-2"
    session_file(session, os.getpid(), name="myrepo", nameSource="auto")
    assert identity.moved(os.getpid()) == ""


def test_a_session_from_before_the_upgrade_keeps_its_name_until_it_is_called_something_else(session: Path) -> None:
    pid = os.getpid()
    identity.DIR.mkdir()
    (identity.DIR / f"{pid}.name").write_text("myrepo")
    session_file(session, pid, name="First title", nameSource="auto")
    assert identity.follow("myrepo", pid) == "myrepo"
    session_file(session, pid, name="Second title", nameSource="auto")
    assert identity.follow("myrepo", pid) == "second-title"


def test_a_name_set_by_hand_before_the_upgrade_stays(session: Path) -> None:
    pid = os.getpid()
    identity.DIR.mkdir()
    (identity.DIR / f"{pid}.name").write_text("my-hand-name")
    assert identity.follow("my-hand-name", pid) == "my-hand-name"
    session_file(session, pid, name="A title", nameSource="auto")
    assert identity.follow("my-hand-name", pid) == "my-hand-name"


def test_a_name_change_is_tried_again_when_the_bus_was_down(session: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def down(*_: object, **__: object) -> None:
        raise client.BusError("down")

    pid = os.getpid()
    identity.claim()
    session_file(session, pid, name="A title", nameSource="auto")
    with monkeypatch.context() as m:
        m.setattr(client, "rename", down)
        assert identity.follow("myrepo", pid) == "myrepo"
    assert identity.follow("myrepo", pid) == "a-title"


def test_titles_in_another_script_leave_the_folder_name(session: Path) -> None:
    for title in ("修复登录问题", "Исправить вход"):
        session_file(session, os.getpid(), name=title, nameSource="auto")
        assert detect.default_name() == ("myrepo", "folder")
    assert detect.slug("Prüfung für Zoë") == "prufung-fur-zoe"


def test_a_command_that_hangs_is_given_up(tmp_path: Path) -> None:
    start = time.monotonic()
    assert detect._run("sleep", "20", timeout=0.3) is None
    assert time.monotonic() - start < 3


def test_long_titles_are_cut_after_a_word_and_helpers_fit() -> None:
    assert detect.slug("Claude.ai chat search and memory settings and more") == "claude.ai-chat-search-and-memory-settings"[:40].rpartition("-")[0]
    name = detect.under("repo-onboarding-and-orientation", "simplelogin-audit")
    assert name.endswith(".simplelogin-audit") and len(name) <= 40


def test_helpers_sit_under_the_session_that_started_them(qbus: Bus, tmp_path: Path) -> None:
    (tmp_path / "tool.sh").write_text(f"(exec -a agy /bin/bash -c '\"{PY}\" -m peerbus whoami; :')\n:\n")
    outer = f"'{PY}' -m peerbus whoami; /bin/bash '{tmp_path}/tool.sh'"
    out = Agent(qbus, outer, tmp_path / "prosumer", "claude", CLAUDE_CONFIG_DIR=str(tmp_path)).output()
    assert out.split() == ["prosumer", "prosumer.agy"]


def test_a_teammate_is_named_after_its_lead_and_itself(session: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    session_file(session, os.getppid(), sessionId="lead-id")
    cmd = "claude --agent-id audit@x --agent-name simplelogin-audit --parent-session-id lead-id"
    monkeypatch.undo()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(session))
    monkeypatch.setattr(detect, "harness_process", lambda: (os.getpid(), "claude-code", cmd))
    detect.parent.cache_clear()
    assert detect.parent() == (os.getppid(), "simplelogin-audit")
    detect.parent.cache_clear()


def test_scoped_callers_learn_nothing_from_windows_or_old_names(qbus: Bus) -> None:
    for name in ("lead", "personal"):
        qbus.call("POST", "/api/v1/join", json={"name": name, "harness": "t", "host": "hub", "pid": os.getpid(), "window": f"w-{name}"})
    worker = qbus.grant("worker", "--allow", "lead")
    admin = qbus.admin()
    qbus.call("POST", "/api/v1/join", worker, json={"name": "worker", "harness": "t", "pid": 1, "window": "w-secret"})
    qbus.call("POST", "/api/v1/rename", admin, json={"old": "personal", "new": "private", "harness": "t", "host": "hub", "pid": os.getpid()})

    def error(to: str) -> str:
        r = qbus.call("POST", "/api/v1/send", worker, json={"sender": "worker", "to": to, "text": "x"})
        assert r.status_code == 404
        return str(r.json()["error"]).replace(to, "N")

    assert error("w-personal") == error("personal") == error("nobody")
    assert all(not p["window"] and not p["folder"] for p in qbus.call("GET", "/api/v1/peers", worker).json())
    r = qbus.call("POST", "/api/v1/send", admin, json={"sender": "lead", "to": "w-secret", "text": "x"})
    assert r.status_code == 404, "a grant's session took mail by naming a window"
