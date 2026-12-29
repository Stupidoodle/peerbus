"""Whose mail it is: names that move, sessions that end and come back, and tokens that may not find out."""

import json
import os
import subprocess
import time
from pathlib import Path

from conftest import Bus
from test_sessions import (  # noqa: F401
    PY,
    Agent,
    join,
    listener,
    names,
    qbus,
    send,
    session_file,
    texts,
    until,
)

ME, OTHER = os.getpid(), os.getppid()


def rename(bus: Bus, old: str, new: str, pid: int, **more: object) -> dict[str, object]:
    r = bus.call("POST", "/api/v1/rename", json={"old": old, "new": new, "harness": "t", "pid": pid, "host": "hub", **more})
    return {"status": r.status_code, **r.json()}


def dead() -> int:
    p = subprocess.Popen(["true"])
    p.wait()
    return p.pid


def unread(bus: Bus, name: str) -> list[str]:
    return [m["text"] for m in bus.call("GET", f"/api/v1/history?name={name}").json() if m["delivered_at"] is None]


def test_old_names_lead_to_the_session_not_to_who_took_one_of_them(qbus: Bus) -> None:  # noqa: F811
    join(qbus, "alpha", pid=ME)
    rename(qbus, "alpha", "beta", ME)
    rename(qbus, "beta", "gamma", ME)
    join(qbus, "beta", pid=OTHER)
    assert send(qbus, "alpha", "for the first session")["to"] == "gamma"


def test_the_names_of_an_ended_session_do_not_lead_to_its_successor(qbus: Bus) -> None:  # noqa: F811
    gone = subprocess.Popen(["sleep", "60"])
    join(qbus, "one", pid=gone.pid, session="s1")
    send(qbus, "one", "secret of the first")
    rename(qbus, "one", "two", gone.pid, session="s1")
    gone.kill()
    gone.wait()
    join(qbus, "two", pid=ME, session="s3")
    assert send(qbus, "one", "x")["status"] == 404
    assert texts(qbus, "two", "&mine=1") == []


def test_mail_waits_for_its_session_whatever_took_the_name_since(qbus: Bus) -> None:  # noqa: F811
    first, second = subprocess.Popen(["sleep", "60"]), subprocess.Popen(["sleep", "60"])
    join(qbus, "search", pid=first.pid, session="a")
    send(qbus, "search", "for a")
    first.kill()
    first.wait()
    join(qbus, "search", pid=second.pid, session="b")
    assert unread(qbus, "search") == []
    join(qbus, "search-again", pid=ME, session="a")  # resumed, and called something else by now
    assert unread(qbus, "search-again") == ["for a"]
    second.kill()
    second.wait()


def test_a_resumed_session_that_learns_its_id_late_gets_its_mail(qbus: Bus) -> None:  # noqa: F811
    old = subprocess.Popen(["sleep", "60"])
    join(qbus, "infra", pid=old.pid, session="conv")
    send(qbus, "infra", "while you were out")
    old.kill()
    old.wait()
    join(qbus, "infra", pid=ME)  # agy's MCP server: it cannot tell which conversation this is
    join(qbus, "infra", pid=ME, session="conv")  # its listener can
    assert unread(qbus, "infra") == ["while you were out"]
    assert texts(qbus, "infra", "&mine=1") == ["while you were out"]


def test_released_clients_keep_their_mail_without_session_ids(qbus: Bus) -> None:  # noqa: F811
    old = subprocess.Popen(["sleep", "60"])
    join(qbus, "remote", pid=old.pid)
    send(qbus, "remote", "queued")
    old.kill()
    old.wait()
    join(qbus, "remote", pid=ME)
    assert unread(qbus, "remote") == ["queued"]


def test_every_session_of_a_granted_name_reads_the_same_mail(qbus: Bus) -> None:  # noqa: F811
    join(qbus, "lead", pid=ME)
    worker = qbus.grant("worker", "--allow", "lead")
    admin = qbus.admin()

    def grant_join(pid: int, **more: object) -> None:
        body = {"name": "worker", "harness": "t", "pid": pid, **more}
        assert qbus.call("POST", "/api/v1/join", worker, json=body).status_code == 200

    grant_join(4001, session="x")
    r = qbus.call("POST", "/api/v1/send", admin, json={"sender": "lead", "to": "worker", "text": "job"})
    assert r.status_code == 200
    grant_join(4002, session="y", helper=True)
    rows = qbus.call("GET", "/api/v1/history?name=worker", admin).json()
    assert [m["delivered_at"] for m in rows if m["text"] == "job"] == [None]
    assert not next(p for p in qbus.call("GET", "/api/v1/peers", admin).json() if p["name"] == "worker")["helper"]


def test_a_grant_cannot_claim_another_sessions_shelved_mail(qbus: Bus) -> None:  # noqa: F811
    team = qbus.grant("team", "--name", "team-*", "--allow", "lead")
    admin = qbus.admin()

    def admin_join(name: str, pid: int, session: str) -> None:
        body = {"name": name, "harness": "t", "host": "hub", "pid": pid, "session": session}
        qbus.call("POST", "/api/v1/join", admin, json=body)

    gone = subprocess.Popen(["sleep", "60"])
    admin_join("private", gone.pid, "victim")
    qbus.call("POST", "/api/v1/send", admin, json={"sender": "boss", "to": "private", "text": "SECRET"})
    gone.kill()
    gone.wait()
    admin_join("private", ME, "next")  # SECRET is shelved for `victim`
    qbus.call("POST", "/api/v1/join", team, json={"name": "team-1", "harness": "t", "pid": 7, "session": "victim"})
    assert "SECRET" not in qbus.call("GET", "/api/v1/history?name=team-1", team).text


def test_a_rename_moves_the_session_whatever_name_the_caller_remembers(qbus: Bus) -> None:  # noqa: F811
    join(qbus, "repo", pid=ME)
    rename(qbus, "repo", "title", ME)
    join(qbus, "repo", pid=OTHER)
    assert rename(qbus, "repo", "api", ME)["name"] == "api"  # a process that still thinks it is `repo`
    assert names(qbus) == {"api", "repo"}
    assert rename(qbus, "title", "api", ME)["name"] == "api"  # the same again changes nothing
    assert send(qbus, "title", "x")["to"] == "api"


def test_a_title_does_not_take_a_session_out_of_a_grant(qbus: Bus) -> None:  # noqa: F811
    join(qbus, "lead", pid=ME)
    worker = qbus.grant("worker", "--allow", "lead")
    admin = qbus.admin()

    def post(path: str, **body: object) -> tuple[int, dict[str, object]]:
        r = qbus.call("POST", f"/api/v1/{path}", admin, json={"harness": "t", "host": "hub", "pid": ME, **body})
        return r.status_code, r.json()

    assert post("rename", old="lead", new="fix-login", auto=True)[0] == 403
    assert qbus.call("POST", "/api/v1/send", worker, json={"sender": "worker", "to": "lead", "text": "x"}).status_code == 200
    assert post("rename", old="lead", new="by-hand")[1]["name"] == "by-hand"
    assert post("leave", name="by-hand")[0] == 200
    assert post("join", name="fix-login", window="lead", auto=True)[1]["name"] == "lead"


def test_a_session_that_was_just_killed_does_not_swallow_mail(qbus: Bus, tmp_path: Path) -> None:  # noqa: F811
    qbus.env["PEERBUS_WATCH_S"] = "3"
    session = Agent(qbus, f"'{PY}' -m peerbus listen > '{tmp_path}/out' & sleep 60", tmp_path / "gone")
    assert until(lambda: any(p["listening"] for p in qbus.call("GET", "/api/v1/peers").json()))
    session.kill()
    time.sleep(0.3)
    send(qbus, "gone", "too late")
    time.sleep(4)
    assert unread(qbus, "gone") == ["too late"]


def test_a_listener_left_on_an_old_name_does_not_get_the_newcomers_mail(qbus: Bus) -> None:  # noqa: F811
    join(qbus, "repo", pid=ME)
    left = listener(qbus, "repo")
    assert until(lambda: any(p["listening"] for p in qbus.call("GET", "/api/v1/peers").json()))
    rename(qbus, "repo", "title", ME)
    assert until(lambda: any(p["name"] == "title" and p["listening"] for p in qbus.call("GET", "/api/v1/peers").json()))
    join(qbus, "repo", pid=OTHER)
    send(qbus, "repo", "for the newcomer")
    send(qbus, "title", "for the first")
    out = left.communicate(timeout=15)[0]
    assert "for the first" in out and "newcomer" not in out
    assert unread(qbus, "repo") == ["for the newcomer"]


def test_a_mailbox_that_a_script_reads_now_and_then_stays_open(qbus: Bus) -> None:  # noqa: F811
    import sqlite3

    out = listener(qbus, "nightly")
    assert until(lambda: "nightly" in names(qbus))
    send(qbus, "nightly", "first")
    out.communicate(timeout=15)
    send(qbus, "someone", "x", sender="never-read")
    with sqlite3.connect(qbus.home / "bus.db") as db:
        db.execute("UPDATE peers SET last_seen = last_seen - 90000")
    assert send(qbus, "nightly", "tomorrow")["status"] == 200
    assert send(qbus, "never-read", "x")["status"] == 404


def test_a_scoped_answer_does_not_depend_on_hidden_windows(qbus: Bus) -> None:  # noqa: F811
    join(qbus, "lead", pid=ME, window="ops")
    worker = qbus.grant("worker", "--allow", "lead")
    admin = qbus.admin()

    def ask() -> list[object]:
        out: list[object] = []
        for path, body in (("send", {"to": "ops"}), ("prompt", {}), ("send", {"to": "lead"})):
            r = qbus.call("POST", f"/api/v1/{path}", worker, json={"sender": "worker", "text": "hey @ops", **body})
            out.append((r.status_code, [s["to"] for s in [*r.json().get("sent", []), *r.json().get("cc", [])]]))
        return out

    before = ask()
    body = {"name": "hidden", "harness": "t", "host": "hub", "pid": OTHER, "window": "ops"}
    qbus.call("POST", "/api/v1/join", admin, json=body)
    assert ask() == before


def test_a_message_full_of_names_does_not_hold_up_the_bus(qbus: Bus) -> None:  # noqa: F811
    join(qbus, "to", pid=ME)
    text = " ".join(f"@w{i}" for i in range(8000))
    for path, body in (("send", {"to": "to"}), ("prompt", {})):
        start = time.monotonic()
        assert qbus.call("POST", f"/api/v1/{path}", json={"sender": "me", "text": text, **body}).status_code == 200
        assert time.monotonic() - start < 2


def test_the_window_name_follows_too(qbus: Bus, tmp_path: Path) -> None:  # noqa: F811
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "tmux").write_text(f"#!/bin/sh\nprintf '0\\t%s\\n' \"$(cat '{tmp_path}/window')\"\n")
    (fake / "tmux").chmod(0o755)
    (tmp_path / "window").write_text("search")

    def windows() -> dict[str, str]:
        return {p["name"]: p["window"] for p in qbus.call("GET", "/api/v1/peers").json()}

    env = {"TMUX_PANE": "%1", "PATH": f"{fake}:{os.environ['PATH']}", "CLAUDE_CONFIG_DIR": str(tmp_path)}
    session = Agent(qbus, f"sleep 0.5; '{PY}' -m peerbus listen --hook & sleep 60", tmp_path / "repo", "claude", **env)
    session_file(tmp_path, session.pid, name="Some title", nameSource="auto", sessionId="s")
    try:
        assert until(lambda: windows() == {"some-title": "search"})
        (tmp_path / "window").write_text("billing")
        assert until(lambda: windows() == {"some-title": "billing"})
        assert send(qbus, "search", "x")["status"] == 404
        assert send(qbus, "billing", "x")["to"] == "some-title"
    finally:
        session.close()


HOOK = """
"$PY" -m peerbus whoami > /dev/null
echo '{"prompt": "@README.md and @agent-code-reviewer via peerbus"}' | "$PY" -m peerbus prompt --hook
echo '{"prompt": "@README.md and @agent-code-reviewer via peerbus"}' | "$PY" -m peerbus prompt --hook
echo '{"prompt": "@nobody-here hi"}' | "$PY" -m peerbus prompt --hook
"""


def test_the_prompt_hook_warns_about_peers_not_about_files(qbus: Bus, tmp_path: Path) -> None:  # noqa: F811
    (tmp_path / "repo").mkdir()
    (tmp_path / "repo" / "README.md").touch()
    out = Agent(qbus, HOOK, tmp_path / "repo", "claude", CLAUDE_CONFIG_DIR=str(tmp_path), PY=PY).output().strip().splitlines()
    assert [json.loads(line)["systemMessage"] for line in out] == [
        "peerbus: this session is @repo",
        "peerbus: no session called @nobody-here, nothing sent to it",
    ]


AUTOMATIC = [
    "<task-notification>\n<summary>Stop hook feedback: ask @other</summary>\n</task-notification>",
    "[SYSTEM NOTIFICATION - NOT USER INPUT]\nThis came from @other.",
    '<channel source="peerbus" from="boss">@other please look</channel>',
    "<peerbus-batch>@other please look</peerbus-batch>",
    '<teammate-message teammate_id="lead">@other is done</teammate-message>',
]


def test_only_what_the_user_typed_goes_out(qbus: Bus, tmp_path: Path) -> None:  # noqa: F811
    """Bug: news of a background task that named a peer reached that peer as the user's own words."""
    typed = "@other why does it start with <task-notification>?"
    for i, prompt in enumerate([*AUTOMATIC, typed]):
        (tmp_path / f"{i}.json").write_text(json.dumps({"prompt": prompt}))
    script = f'"$PY" -m peerbus whoami > /dev/null; for f in "{tmp_path}"/?.json; do "$PY" -m peerbus prompt --hook < "$f"; done'
    other = listener(qbus, "other")
    try:
        assert until(lambda: "other" in names(qbus))
        Agent(qbus, script, tmp_path / "repo", "claude", CLAUDE_CONFIG_DIR=str(tmp_path), PY=PY).output()
        assert texts(qbus, "other") == [typed]
    finally:
        other.kill()


CHANNEL = r"""
import json, subprocess, sys, threading, time
p = subprocess.Popen([sys.executable, "-m", "peerbus", "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                     stderr=subprocess.DEVNULL, text=True)
replies, pushed = {}, []
def read():
    for line in p.stdout:
        r = json.loads(line)
        if r.get("method") == "notifications/claude/channel": pushed.append(r["params"]["content"])
        elif "id" in r: replies[r["id"]] = r
threading.Thread(target=read, daemon=True).start()
def rpc(i, method, params):
    p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method, "params": params} | ({"id": i} if i else {})) + "\n")
    p.stdin.flush()
    while i and i not in replies: time.sleep(0.02)
def cli(*a): subprocess.run([sys.executable, "-m", "peerbus", *a], stdout=subprocess.DEVNULL)
rpc(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}})
rpc(0, "notifications/initialized", {})
time.sleep(2)
cli("send", "--as", "boss", "repo", "M1")
time.sleep(1)
cli("rename", "newname")
rpc(2, "tools/call", {"name": "bus_peers", "arguments": {}})
time.sleep(4)
cli("send", "--as", "boss", "newname", "M2")
time.sleep(1.5)
print(json.dumps(pushed))
p.stdin.close()
"""


def test_a_channel_moves_with_a_rename_even_after_a_tool_call(qbus: Bus, tmp_path: Path) -> None:  # noqa: F811
    (tmp_path / "drive.py").write_text(CHANNEL)
    env = {"CLAUDE_CONFIG_DIR": str(tmp_path)}
    args = ("--channels", "server:peerbus")
    out = Agent(qbus, f"'{PY}' '{tmp_path}/drive.py'", tmp_path / "repo", "claude", *args, **env).output()
    assert json.loads(out.strip().splitlines()[-1]) == ["M1", "M2"]
