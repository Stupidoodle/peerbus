"""A real daemon on its own port and state folder, for every test that needs a bus."""

import contextlib
import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import httpx2 as httpx
import pytest

# What the shell running the tests says about itself must not reach the sessions they start.
OUTSIDE = ("PEERBUS_", "ANTIGRAVITY_", "TMUX", "CLAUDE")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class Bus:
    def __init__(self, home: Path) -> None:
        self.home, self.port = home, _free_port()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(OUTSIDE)}
        self.env |= {"PEERBUS_HOME": str(home), "PEERBUS_PORT": str(self.port), "PEERBUS_HOSTNAME": "hub"}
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

    def close(self) -> None:
        """Also stop a daemon that a listener started by itself while ours was down."""
        self.stop()
        token = self.home / "token"
        with contextlib.suppress(httpx.TransportError, ValueError, KeyError):
            me = self.call("GET", "/api/v1/whoami", token.read_text().strip() if token.exists() else None).json()
            os.kill(int(me["pid"]), 15)

    def cli(self, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "peerbus", *args], env=self.env | env, capture_output=True, text=True, timeout=30, check=False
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
    b.close()
