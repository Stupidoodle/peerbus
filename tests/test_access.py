"""Scoped access against a real daemon: a grant for `worker` that may reach only `lead`.

`personal` stands for every other session on the hub; it holds the admin token, like all of them.
Run with `uv run pytest`.
"""

import json
import os
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import httpx2 as httpx
import pytest


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class Bus:
    def __init__(self, home: Path) -> None:
        self.home, self.port = home, _free_port()
        self.env = {**os.environ, "PEERBUS_HOME": str(home), "PEERBUS_PORT": str(self.port), "PEERBUS_HOSTNAME": "hub"}
        for var in ("PEERBUS_URL", "PEERBUS_TOKEN", "PEERBUS_NAME"):
            self.env.pop(var, None)
        self.url = f"http://127.0.0.1:{self.port}"
        self.proc: subprocess.Popen[bytes] | None = None

    def start(self) -> None:
        log = (self.home / "daemon.log").open("ab")
        self.proc = subprocess.Popen([sys.executable, "-m", "peerbus", "serve"], env=self.env, stdout=log, stderr=log)
        for _ in range(100):
            try:
                httpx.get(self.url + "/api/v1/whoami", timeout=1)
                return
            except httpx.TransportError:
                time.sleep(0.1)
        raise RuntimeError("daemon did not start")

    def stop(self) -> None:
        if self.proc:
            self.proc.terminate()
            self.proc.wait(10)

    def cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "peerbus", *args], env=self.env, capture_output=True, text=True, timeout=30, check=False
        )

    def call(self, method: str, path: str, token: str | None = None, **kw: object) -> httpx.Response:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return httpx.request(method, self.url + path, headers=headers, timeout=10, **kw)  # type: ignore[arg-type]

    def admin(self) -> str:
        return (self.home / "token").read_text().strip()

    def grant(self, *args: str) -> str:
        r = self.cli("access", "grant", *args)
        assert r.returncode == 0, r.stderr
        return r.stdout.strip()


@pytest.fixture
def bus(tmp_path: Path) -> Iterator[Bus]:
    b = Bus(tmp_path)
    b.start()
    yield b
    b.stop()


@pytest.fixture
def scoped(bus: Bus) -> tuple[Bus, str, str]:
    """lead and personal are on the bus; worker holds a grant that reaches lead only."""
    for name in ("lead", "personal"):
        assert bus.call("POST", "/api/v1/join", json={"name": name, "harness": "test"}).status_code == 200
    worker = bus.grant("worker", "--allow", "lead")
    admin = bus.admin()
    r = bus.call("POST", "/api/v1/join", worker, json={"name": "some-repo", "harness": "test", "host": "hub", "pid": 1})
    assert r.json()["name"] == "worker"
    return bus, admin, worker


def names(rows: list[dict[str, object]]) -> set[object]:
    return {r["name"] for r in rows}


def test_plain_bus_needs_no_token(bus: Bus) -> None:
    assert bus.call("POST", "/api/v1/join", json={"name": "a", "harness": "t"}).status_code == 200
    assert bus.call("POST", "/api/v1/send", json={"sender": "b", "to": "a", "text": "hi"}).status_code == 200
    assert bus.call("GET", "/api/v1/peers").headers["x-peerbus-version"]


def test_first_grant_creates_the_admin_token_and_locks_the_bus(scoped: tuple[Bus, str, str]) -> None:
    bus, admin, _ = scoped
    assert admin
    assert bus.call("GET", "/api/v1/peers").status_code == 401
    assert bus.call("GET", "/api/v1/peers", "pb_wrong").status_code == 401
    assert bus.call("GET", "/api/v1/peers", admin).status_code == 200


def test_worker_sees_only_what_it_may_reach_and_cannot_pose_as_this_machine(scoped: tuple[Bus, str, str]) -> None:
    bus, admin, worker = scoped
    assert names(bus.call("GET", "/api/v1/peers", worker).json()) == {"worker", "lead"}
    row = next(p for p in bus.call("GET", "/api/v1/peers", admin).json() if p["name"] == "worker")
    assert row["host"].startswith("grant:")
    assert all(p["host"] in (None, row["host"]) for p in bus.call("GET", "/api/v1/peers", worker).json())


def test_worker_and_lead_talk_both_ways(scoped: tuple[Bus, str, str]) -> None:
    bus, admin, worker = scoped
    assert bus.call("POST", "/api/v1/send", worker, json={"sender": "worker", "to": "lead", "text": "hi"}).status_code == 200
    assert bus.call("POST", "/api/v1/send", admin, json={"sender": "lead", "to": "worker", "text": "yo"}).status_code == 200


def test_the_wall_holds_against_admin_sessions(scoped: tuple[Bus, str, str]) -> None:
    bus, admin, worker = scoped
    r = bus.call("POST", "/api/v1/send", admin, json={"sender": "personal", "to": "worker", "text": "secret"})
    assert r.status_code == 403
    r = bus.call("POST", "/api/v1/prompt", admin, json={"sender": "personal", "text": "hey @worker secret"})
    assert r.json()["sent"] == []
    r = bus.call("POST", "/api/v1/send", admin, json={"sender": "personal", "to": "lead", "text": "fyi @worker secret"})
    assert r.json()["cc"] == []
    assert bus.call("GET", "/api/v1/history?name=worker", worker).json() == []


def test_hidden_peers_look_like_missing_ones(scoped: tuple[Bus, str, str]) -> None:
    bus, _, worker = scoped
    hidden = bus.call("POST", "/api/v1/send", worker, json={"sender": "worker", "to": "personal", "text": "x"})
    missing = bus.call("POST", "/api/v1/send", worker, json={"sender": "worker", "to": "nobody", "text": "x"})
    assert hidden.status_code == missing.status_code == 404
    assert hidden.json()["error"].replace("personal", "N") == missing.json()["error"].replace("nobody", "N")


def test_mentions_and_cc_never_cross_the_scope(scoped: tuple[Bus, str, str]) -> None:
    bus, admin, worker = scoped
    r = bus.call("POST", "/api/v1/send", worker, json={"sender": "worker", "to": "lead", "text": "hi @personal"})
    assert r.json()["cc"] == []
    r = bus.call("POST", "/api/v1/prompt", worker, json={"sender": "worker", "text": "@personal @lead hi"})
    assert [s["to"] for s in r.json()["sent"]] == ["lead"]
    bus.call("POST", "/api/v1/send", admin, json={"sender": "lead", "to": "worker", "text": "see @personal"})
    mine = bus.call("GET", "/api/v1/history?name=worker", worker).json()
    copy = next(m for m in mine if m["text"] == "see @personal")
    assert copy["cc"] is None and copy["group_id"] is None
    assert any(m["text"] == "see @personal" for m in bus.call("GET", "/api/v1/history?name=personal", admin).json())


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/api/v1/send", {"sender": "lead", "to": "worker", "text": "x"}),
        ("POST", "/api/v1/prompt", {"sender": "lead", "text": "@worker x"}),
        ("GET", "/api/v1/events?name=lead", None),
        ("GET", "/api/v1/history?name=lead", None),
        ("POST", "/api/v1/ack", {"name": "lead", "seqs": [1]}),
        ("POST", "/api/v1/leave", {"name": "lead"}),
        ("POST", "/api/v1/rename", {"old": "worker", "new": "lead", "harness": "t"}),
        ("GET", "/api/v1/tail", None),
        ("POST", "/api/v1/grants/kick", {"grant_id": "x"}),
    ],
)
def test_worker_cannot_act_as_anyone_else(scoped: tuple[Bus, str, str], method: str, path: str, body: object) -> None:
    bus, _, worker = scoped
    assert bus.call(method, path, worker, json=body).status_code == 403


def test_no_one_else_takes_the_reserved_name(scoped: tuple[Bus, str, str]) -> None:
    bus, admin, _ = scoped
    assert bus.call("POST", "/api/v1/join", admin, json={"name": "worker", "harness": "t"}).json()["name"] == "worker-2"


def test_a_session_swaps_from_the_bus_token_to_its_grant(bus: Bus) -> None:
    """The usual migration: a remote session joined with the shared token, then gets a grant for its name."""
    bus.call("POST", "/api/v1/join", json={"name": "lead", "harness": "t"})
    r = bus.call("POST", "/api/v1/join", json={"name": "worker", "harness": "t", "host": "vm", "pid": 7})
    assert r.json()["name"] == "worker"
    worker = bus.grant("worker", "--allow", "lead")
    admin = bus.admin()
    retry = bus.call("POST", "/api/v1/join", admin, json={"name": "worker", "harness": "t", "host": "vm", "pid": 7})
    assert retry.json()["name"] == "worker-2"  # the shared token no longer gets the reserved name
    r = bus.call("POST", "/api/v1/join", worker, json={"name": "repo", "harness": "t", "host": "vm", "pid": 8})
    assert r.status_code == 200 and r.json()["name"] == "worker"
    row = next(p for p in bus.call("GET", "/api/v1/peers", admin).json() if p["name"] == "worker")
    assert row["host"].startswith("grant:")


def test_mail_from_before_the_grant_stays_hidden(bus: Bus) -> None:
    bus.call("POST", "/api/v1/join", json={"name": "lead", "harness": "t"})
    bus.call("POST", "/api/v1/send", json={"sender": "personal", "to": "worker", "text": "old secret"})
    worker = bus.grant("worker", "--allow", "lead")
    bus.call("POST", "/api/v1/join", worker, json={"name": "worker", "harness": "t"})
    assert bus.call("GET", "/api/v1/history?name=worker", worker).json() == []
    lines = _stream(bus, "/api/v1/events?name=worker&mode=listen", worker, seconds=1.5)
    assert not any("old secret" in line for line in lines)


def _stream(bus: Bus, path: str, token: str, seconds: float) -> list[str]:
    lines: list[str] = []
    try:
        with httpx.stream("GET", bus.url + path, headers={"Authorization": f"Bearer {token}"}, timeout=seconds) as r:
            lines.extend(r.iter_lines())
    except httpx.TimeoutException:
        pass
    return lines


def _open_stream(bus: Bus, path: str, token: str) -> threading.Event:
    """Hold a stream in a thread; the returned event is set when the server ends it."""
    ended = threading.Event()

    def run() -> None:
        try:
            with httpx.stream("GET", bus.url + path, headers={"Authorization": f"Bearer {token}"}, timeout=None) as r:
                for _ in r.iter_lines():
                    pass
        except httpx.TransportError:
            pass
        ended.set()

    threading.Thread(target=run, daemon=True).start()
    time.sleep(0.5)
    return ended


def test_revoke_ends_open_streams_and_removes_the_session(scoped: tuple[Bus, str, str]) -> None:
    bus, admin, worker = scoped
    ended = _open_stream(bus, "/api/v1/events?name=worker&mode=listen", worker)
    assert not ended.is_set()
    assert bus.cli("access", "revoke", "worker").returncode == 0
    assert ended.wait(2)
    assert bus.call("GET", "/api/v1/peers", worker).status_code == 401
    assert "worker" not in names(bus.call("GET", "/api/v1/peers", admin).json())


def test_rotate_swaps_the_token_at_once(scoped: tuple[Bus, str, str]) -> None:
    bus, _, worker = scoped
    ended = _open_stream(bus, "/api/v1/events?name=worker&mode=listen", worker)
    r = bus.cli("access", "rotate", "worker")
    assert ended.wait(2)
    assert bus.call("GET", "/api/v1/peers", worker).status_code == 401
    assert bus.call("GET", "/api/v1/peers", r.stdout.strip()).status_code == 200


def test_a_new_admin_token_ends_streams_opened_with_the_old_one(scoped: tuple[Bus, str, str]) -> None:
    bus, admin, _ = scoped
    ended = _open_stream(bus, "/api/v1/events?name=lead&mode=listen", admin)
    assert bus.cli("token", "--new").returncode == 0
    assert ended.wait(7)


def test_expired_grant_stops_working(scoped: tuple[Bus, str, str]) -> None:
    bus, _, worker = scoped
    with sqlite3.connect(bus.home / "bus.db") as db:
        db.execute("UPDATE grants SET expires_at = 1")
    assert bus.call("GET", "/api/v1/peers", worker).status_code == 401


def test_sender_and_observer_roles(scoped: tuple[Bus, str, str]) -> None:
    bus, _, _ = scoped
    sender = bus.grant("ci", "--role", "sender", "--allow", "lead")
    assert bus.call("GET", "/api/v1/whoami", sender).json()["role"] == "sender"
    assert bus.call("GET", "/api/v1/peers", sender).status_code == 403
    assert bus.call("GET", "/api/v1/events?name=ci", sender).status_code == 403
    assert bus.call("POST", "/api/v1/send", sender, json={"sender": "ci", "to": "lead", "text": "green"}).status_code == 200
    observer = bus.grant("auditor", "--role", "observer", "--allow", "lead")
    assert names(bus.call("GET", "/api/v1/peers", observer).json()) == {"lead"}
    assert bus.call("POST", "/api/v1/send", observer, json={"sender": "auditor", "to": "lead", "text": "x"}).status_code == 403
    assert bus.call("GET", "/api/v1/history?name=personal", observer).json() == []


def test_prefix_grant_names_several_sessions(bus: Bus) -> None:
    bus.call("POST", "/api/v1/join", json={"name": "lead", "harness": "t"})
    pool = bus.grant("pool", "--name", "worker-*", "--allow", "lead", "--can-rename")

    def join(pid: int, name: str = "repo") -> str:
        return str(bus.call("POST", "/api/v1/join", pool, json={"name": name, "harness": "t", "pid": pid}).json()["name"])

    assert (join(101), join(102), join(101)) == ("worker-1", "worker-2", "worker-1")  # two sessions, then the first again
    assert join(103, "worker-api") == "worker-api"
    r = bus.call("POST", "/api/v1/rename", pool, json={"old": "worker-1", "new": "worker-9", "harness": "t", "pid": 101})
    assert r.json()["name"] == "worker-9"
    r = bus.call("POST", "/api/v1/rename", pool, json={"old": "worker-9", "new": "other", "harness": "t", "pid": 101})
    assert r.status_code == 403
    bus.call("POST", "/api/v1/leave", pool, json={"name": "worker-2", "pid": 101})  # not its own: stays
    assert "worker-2" in names(bus.call("GET", "/api/v1/peers", bus.admin()).json())


def test_a_tunnel_on_this_port_counts_as_remote(tmp_path: Path) -> None:
    (tmp_path / "hub.json").write_text(json.dumps({"url": "http://127.0.0.1:7787", "token": "pb_x"}))
    env = {**os.environ, "PEERBUS_HOME": str(tmp_path), "PEERBUS_PORT": "7787"}
    env.pop("PEERBUS_URL", None)
    out = subprocess.run(
        [sys.executable, "-c", "from peerbus import config; print(config.remote())"],
        env=env, capture_output=True, text=True, check=True,
    )
    assert out.stdout.strip() == "True"


def test_a_listener_rides_through_a_daemon_restart(bus: Bus) -> None:
    listener = subprocess.Popen(
        [sys.executable, "-m", "peerbus", "listen", "solo"], env=bus.env, stdout=subprocess.PIPE, text=True
    )
    time.sleep(1.5)
    bus.stop()
    time.sleep(0.5)
    bus.start()
    time.sleep(3)  # the listener reconnects on its own
    assert bus.call("POST", "/api/v1/send", json={"sender": "a", "to": "solo", "text": "after restart"}).status_code == 200
    out, _ = listener.communicate(timeout=15)
    assert "after restart" in out


def test_a_listener_survives_a_new_bus_token(bus: Bus) -> None:
    """Rotating the bus token ends old streams; local clients reopen them with the new token by themselves."""
    assert bus.cli("token").returncode == 0
    listener = subprocess.Popen(
        [sys.executable, "-m", "peerbus", "listen", "solo"], env=bus.env, stdout=subprocess.PIPE, text=True
    )
    time.sleep(1.5)
    assert bus.cli("token", "--new").returncode == 0
    time.sleep(7)  # past the 5 s re-check, so the old stream has ended and the listener reconnected
    assert listener.poll() is None, "the listener exited instead of reconnecting"
    r = bus.call("POST", "/api/v1/send", bus.admin(), json={"sender": "a", "to": "solo", "text": "new token"})
    assert r.status_code == 200
    out, _ = listener.communicate(timeout=15)
    assert "new token" in out


def test_the_cli_on_a_scoped_machine_defaults_to_its_name(bus: Bus, tmp_path: Path) -> None:
    """On the other machine, outside any agent session: send and listen pick the grant's name by themselves."""
    bus.call("POST", "/api/v1/join", json={"name": "lead", "harness": "t"})
    token = bus.grant("worker", "--allow", "lead")
    vm = tmp_path / "vm"
    vm.mkdir()
    (vm / "hub.json").write_text(json.dumps({"url": bus.url, "token": token}))
    env = {**bus.env, "PEERBUS_HOME": str(vm), "PEERBUS_HOSTNAME": "vm"}
    sent = subprocess.run([sys.executable, "-m", "peerbus", "send", "lead", "hi"], env=env, capture_output=True, text=True, check=False)
    assert sent.returncode == 0, sent.stderr
    assert bus.call("GET", "/api/v1/history?name=lead", bus.admin()).json()[-1]["sender"] == "worker"
    listener = subprocess.Popen([sys.executable, "-m", "peerbus", "listen"], env=env, stdout=subprocess.PIPE, text=True)
    time.sleep(2)
    bus.call("POST", "/api/v1/send", bus.admin(), json={"sender": "lead", "to": "worker", "text": "back to you"})
    out, _ = listener.communicate(timeout=15)
    assert "back to you" in out



def test_update_ends_streams_opened_under_the_old_lists(scoped: tuple[Bus, str, str]) -> None:
    bus, _, worker = scoped
    ended = _open_stream(bus, "/api/v1/events?name=worker&mode=listen", worker)
    assert bus.cli("access", "update", "worker", "--allow", "lead,personal").returncode == 0
    assert ended.wait(2)


def test_update_with_an_empty_allow_list_shuts_the_grant(scoped: tuple[Bus, str, str]) -> None:
    bus, _, worker = scoped
    assert bus.cli("access", "update", "worker", "--allow", "").returncode == 0
    me = bus.call("GET", "/api/v1/whoami", worker).json()
    assert me["allow_to"] == [] and me["allow_from"] == []
    assert names(bus.call("GET", "/api/v1/peers", worker).json()) == {"worker"}


def test_a_scoped_listener_that_never_joined_leaves_with_its_grant(bus: Bus) -> None:
    bus.call("POST", "/api/v1/join", json={"name": "lead", "harness": "t"})
    worker = bus.grant("worker", "--allow", "lead")
    _stream(bus, "/api/v1/events?name=worker&mode=listen", worker, seconds=1)
    admin = bus.admin()
    row = next(p for p in bus.call("GET", "/api/v1/peers", admin).json() if p["name"] == "worker")
    assert row["host"].startswith("grant:")
    assert bus.cli("access", "revoke", "worker").returncode == 0
    assert "worker" not in names(bus.call("GET", "/api/v1/peers", admin).json())


def test_an_observer_owns_no_name(scoped: tuple[Bus, str, str]) -> None:
    bus, admin, _ = scoped
    bus.call("POST", "/api/v1/join", admin, json={"name": "auditor", "harness": "t"})
    observer = bus.grant("auditor", "--role", "observer", "--allow", "lead")
    assert names(bus.call("GET", "/api/v1/peers", observer).json()) == {"lead"}
    assert bus.cli("access", "grant", "everyone", "--name", "*", "--allow", "lead").returncode != 0


def test_the_first_grant_writes_the_token_file_even_with_a_token_in_the_shell(bus: Bus) -> None:
    env = {**bus.env, "PEERBUS_TOKEN": "from-the-shell"}
    cmd = [sys.executable, "-m", "peerbus", "access", "grant", "worker", "--allow", "lead"]
    r = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=30, check=False)
    assert r.returncode == 0, r.stderr
    assert bus.call("GET", "/api/v1/peers", bus.admin()).status_code == 200


def test_cc_is_trimmed_for_every_grant_that_claims_the_reader(bus: Bus) -> None:
    for n in ("lead", "qa"):
        bus.call("POST", "/api/v1/join", json={"name": n, "harness": "t"})
    bus.grant("pool", "--name", "worker-*", "--allow", "lead,qa")
    one = bus.grant("worker-1", "--allow", "lead")
    assert bus.call("POST", "/api/v1/join", one, json={"name": "x", "harness": "t", "pid": 101}).json()["name"] == "worker-1"
    admin = bus.admin()
    bus.call("POST", "/api/v1/send", admin, json={"sender": "lead", "to": "worker-1", "text": "hi @qa"})
    copy = next(m for m in bus.call("GET", "/api/v1/history?name=worker-1", admin).json() if m["text"] == "hi @qa")
    assert copy["cc"] is None


def test_a_grant_reads_nothing_from_before_it_existed(bus: Bus) -> None:
    for n in ("lead", "worker"):
        bus.call("POST", "/api/v1/join", json={"name": n, "harness": "t"})
    bus.call("POST", "/api/v1/send", json={"sender": "lead", "to": "worker", "text": "before"})
    worker = bus.grant("worker", "--allow", "lead")
    bus.call("POST", "/api/v1/send", bus.admin(), json={"sender": "lead", "to": "worker", "text": "after"})
    assert [m["text"] for m in bus.call("GET", "/api/v1/history?name=worker", worker).json()] == ["after"]


def test_history_limit_is_checked(scoped: tuple[Bus, str, str]) -> None:
    bus, admin, _ = scoped
    assert bus.call("GET", "/api/v1/history?name=lead&limit=abc", admin).status_code == 400
    for text in ("one", "two"):
        bus.call("POST", "/api/v1/send", admin, json={"sender": "personal", "to": "lead", "text": text})
    assert len(bus.call("GET", "/api/v1/history?name=lead&limit=0", admin).json()) == 1  # clamped to 1..500


def test_no_secret_for_a_daemon_that_would_ignore_it(tmp_path: Path) -> None:
    """An old daemon answers without a token: token and grant refuse instead of printing a secret."""
    import http.server

    class Old(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = b"[]"
            self.send_response(200)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_: object) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Old)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    env = {**os.environ, "PEERBUS_HOME": str(tmp_path), "PEERBUS_PORT": str(server.server_address[1])}
    env.pop("PEERBUS_URL", None)
    try:
        for args in (["token"], ["access", "grant", "worker", "--allow", "lead"]):
            r = subprocess.run(
                [sys.executable, "-m", "peerbus", *args], env=env, stdin=subprocess.DEVNULL,
                capture_output=True, text=True, timeout=30, check=False,
            )
            assert r.returncode != 0 and not r.stdout.strip(), (args, r.stdout, r.stderr)
            assert "restart" in r.stderr
    finally:
        server.shutdown()
