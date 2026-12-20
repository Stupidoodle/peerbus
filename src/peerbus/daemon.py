"""Bus daemon: JSON API, one SSE wake stream per listening peer, and a tail stream of all traffic."""

import asyncio
import hashlib
import hmac
import json
import os
import re
import time
import uuid
from collections import defaultdict
from collections.abc import AsyncIterator, Callable

import uvicorn
from sse_starlette import EventSourceResponse
from starlette.applications import Starlette
from urllib.parse import urlsplit

from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from peerbus import config, detect
from peerbus.mentions import mentions
from peerbus.store import Row, Store

ALL = "*"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,39}$")
HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
LOCAL_HOSTS = {config.HOST, "[::1]", *config.LOOPBACK}
REMOTE_TTL_S = 3600  # a peer on another machine whose pid we cannot check counts as gone after an hour unheard

store: Store  # opened by serve(), so importing this module touches no files
waiters: defaultdict[str, set[asyncio.Event]] = defaultdict(set)
modes: dict[asyncio.Event, str] = {}  # how each stream wakes its agent: channel, hook or listen
MODES = ("channel", "hook", "listen")
PROMPT_REPEAT_S = 5  # a harness that fires its prompt hook twice for one prompt still sends once
recent_prompts: dict[tuple[str, str], tuple[float, list[dict[str, object]]]] = {}


class Rejected(Exception):
    def __init__(self, status: int, detail: str) -> None:
        self.status, self.detail = status, detail


def listening(name: str) -> bool:
    return bool(waiters.get(name))


def mode(name: str) -> str | None:
    return next((modes[e] for e in waiters.get(name, ()) if e in modes), None)


def alive(pid: int | None) -> bool:
    if not pid:
        return True  # joined from a plain shell: no session to watch
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def pid_of(body: dict[str, object]) -> int | None:
    raw = body.get("pid")
    return int(raw) if isinstance(raw, int) and raw > 1 else None


def notify(name: str) -> None:
    for key in (name, ALL):
        for event in waiters.get(key, ()):
            event.set()


def valid_name(raw: object) -> str:
    name = str(raw or "").strip().lower()
    if not NAME_RE.match(name):
        raise Rejected(400, f"bad name {raw!r}: use 1-40 chars of a-z 0-9 . _ -")
    return name


def host_of(body: dict[str, object]) -> str | None:
    raw = str(body.get("host") or "")
    return raw if HOST_RE.match(raw) else None


def active(p: Row) -> bool:
    """Listening, or its session still runs: checked by pid on this machine, by last contact on others."""
    if listening(p["name"]):
        return True
    if (p["host"] or config.HOSTNAME) == config.HOSTNAME:
        return alive(p["pid"])
    return p["last_seen"] > time.time() - REMOTE_TTL_S


def held_by_other(name: str, host: str | None, pid: int | None) -> bool:
    """Another live session owns `name`: one on another machine, or another session on this one."""
    row = store.get(name)
    if not row or not row["host"] or not active(row):
        return False  # free, ended, or a sender-only row nobody owns
    if host and row["host"] != host:
        return True
    return row["pid"] != pid  # same machine: a session (or a shell join, pid None) owns its name


def free_name(name: str, host: str | None, pid: int | None) -> str:
    """`name`, or the first `name-N` no other live session holds; the caller adopts what it gets."""
    base, n = name, 2
    while held_by_other(name, host, pid):
        name, n = detect.suffixed(base, n), n + 1
    return name


def peers() -> list[Row]:
    """Peers whose session is still running (or who are listening); ended sessions drop off."""
    rows = []
    for p in store.peers():
        if active(p):
            p.pop("pid")
            rows.append({**p, "listening": listening(p["name"]), "mode": mode(p["name"])})
    return rows


async def stream(key: str, fetch: Callable[[int], list[Row]], how: str = "") -> AsyncIterator[dict[str, str]]:
    event = asyncio.Event()
    waiters[key].add(event)
    if how:
        modes[event] = how
    after = 0
    try:
        while True:
            event.clear()
            batch = fetch(after)
            if batch:
                after = batch[-1]["seq"]
                yield {"event": "messages", "id": str(after), "data": json.dumps(batch)}
                continue
            await event.wait()
    finally:
        waiters[key].discard(event)
        modes.pop(event, None)
        if key != ALL:
            store.touch(key)  # the TTL for peers on other machines counts from here, not from when they connected


async def join(request: Request) -> JSONResponse:
    body = await request.json()
    pid, host = pid_of(body), host_of(body)
    name = free_name(valid_name(body.get("name")), host, pid)
    store.join(name, str(body.get("harness") or "unknown")[:40], pid, host)
    return JSONResponse({"name": name, "peers": peers()})


async def rename(request: Request) -> JSONResponse:
    body = await request.json()
    pid, host = pid_of(body), host_of(body)
    old, harness = valid_name(body.get("old")), str(body.get("harness") or "unknown")[:40]
    if held_by_other(old, host, pid):  # not ours to move: join under the new name, leave `old` and its mail alone
        new = free_name(valid_name(body.get("new")), host, pid)
        store.join(new, harness, pid, host)
    else:
        new = old if valid_name(body.get("new")) == old else free_name(valid_name(body.get("new")), host, pid)
        store.rename(old, new, harness, pid, host)
    notify(new)
    return JSONResponse({"name": new, "peers": peers()})


async def leave(request: Request) -> JSONResponse:
    body = await request.json()
    name, pid = valid_name(body.get("name")), pid_of(body)
    if not (pid and held_by_other(name, host_of(body), pid)):  # a session leaving only takes its own name off
        store.leave(name)
    return JSONResponse({"ok": True})


async def list_peers(_: Request) -> JSONResponse:
    return JSONResponse(peers())


def live_mentions(text: str, exclude: set[str]) -> list[str]:
    """The @names in `text` that are live peers, minus `exclude`: a typo or a file path stays text."""
    return [n for n in mentions(text) if n not in exclude and (row := store.get(n)) and active(row)]


def over_limit(sender: str, to: str) -> bool:
    window_start = time.time() - config.PAIR_WINDOW_S
    return config.PAIR_LIMIT > 0 and store.pair_count(sender, to, window_start) >= config.PAIR_LIMIT


def deliver(sender: str, recipients: list[str], text: str, via: str | None = None) -> list[dict[str, object]]:
    """Store one copy per recipient and wake each; copies share a group id and name the others in cc."""
    group = uuid.uuid4().hex if len(recipients) > 1 else None
    store.ensure(sender)
    store.touch(sender)
    sent = []
    for to in recipients:
        others = [r for r in recipients if r != to]
        seq = store.add(sender, to, text, group, json.dumps(others) if others else None, via)
        notify(to)
        sent.append({"seq": seq, "to": to, "listening": listening(to)})
    return sent


async def send(request: Request) -> JSONResponse:
    """Text `to`; every live peer @-mentioned in the text gets a copy too (each counts toward the loop guard)."""
    body = await request.json()
    sender, to, text = valid_name(body.get("sender")), valid_name(body.get("to")), str(body.get("text") or "")
    if not text.strip() or len(text) > config.MAX_TEXT:
        raise Rejected(400, f"text must be 1-{config.MAX_TEXT} chars")
    if not store.has(to):
        raise Rejected(404, f"no peer named {to!r}; peers: {[p['name'] for p in peers()]}")
    if over_limit(sender, to):
        raise Rejected(429, f"loop guard: {config.PAIR_LIMIT} messages between {sender} and {to} in 10 min")
    cc = [n for n in live_mentions(text, {sender, to}) if not over_limit(sender, n)]
    first, *copies = deliver(sender, [to, *cc], text)
    return JSONResponse({**first, "cc": copies})


async def prompt(request: Request) -> JSONResponse:
    """A person typed `text` in `sender`'s session: send it to every live peer it @-mentions.

    For prompt hooks in any harness. Nothing mentioned, nothing sent: the hook then stays silent.
    """
    body = await request.json()
    sender, text = valid_name(body.get("sender")), str(body.get("text") or "")
    if not text.strip() or len(text) > config.MAX_TEXT:
        return JSONResponse({"sent": []})
    now, key = time.time(), (sender, hashlib.sha256(text.encode()).hexdigest())
    for k, (at, _) in list(recent_prompts.items()):
        if at < now - PROMPT_REPEAT_S:
            del recent_prompts[k]
    if key in recent_prompts:
        return JSONResponse({"sent": recent_prompts[key][1]})
    recipients = [n for n in live_mentions(text, {sender}) if not over_limit(sender, n)]
    sent = deliver(sender, recipients, text, via="user") if recipients else []
    recent_prompts[key] = (now, sent)
    return JSONResponse({"sent": sent})


async def ack(request: Request) -> JSONResponse:
    body = await request.json()
    name = valid_name(body.get("name"))
    store.ack(name, [int(s) for s in body.get("seqs", [])])
    store.touch(name)
    return JSONResponse({"ok": True})


async def history(request: Request) -> JSONResponse:
    name = valid_name(request.query_params.get("name"))
    return JSONResponse(store.history(name, int(request.query_params.get("limit", "20"))))


async def events(request: Request) -> EventSourceResponse:
    name = valid_name(request.query_params.get("name"))
    how = request.query_params.get("mode", "listen")
    if how not in MODES:
        raise Rejected(400, f"mode must be one of {MODES}")
    store.ensure(name)
    store.touch(name)
    return EventSourceResponse(stream(name, lambda after: store.pending(name, after), how), ping=15)


async def tail(_: Request) -> EventSourceResponse:
    start = store.last_seq()
    return EventSourceResponse(stream(ALL, lambda after: store.since(max(after, start))), ping=15)


def _hostname(netloc: str) -> str:
    """Host without its port: '[::1]:7878' -> '[::1]', '127.0.0.1:7878' -> '127.0.0.1'."""
    if netloc.startswith("["):
        return netloc[: netloc.find("]") + 1]
    return netloc.rsplit(":", 1)[0] if netloc.count(":") == 1 else netloc


class Guard:
    """Raw ASGI guard (no buffering, safe for SSE).

    With a token (`peerbus token`), every request must carry it, local ones too: `tailscale serve`
    proxies from 127.0.0.1, so the peer address proves nothing. Without one, only a local Host is
    served, which stops DNS rebinding. Either way, writes from other websites are refused, so a web
    page cannot type into agents; browser GETs pass, so the API can be opened in a tab.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            h = {k.decode().lower(): v.decode() for k, v in scope["headers"]}
            if token := config.serve_token():
                given = h.get("authorization", "").removeprefix("Bearer ").strip()
                if not hmac.compare_digest(given.encode(), token.encode()):
                    await self._refuse(scope, receive, send, 401, "this bus needs its token: peerbus connect URL TOKEN")
                    return
            elif _hostname(h.get("host", "")) not in LOCAL_HOSTS:
                await self._refuse(scope, receive, send, 403, "local clients only (set a token to serve others)")
                return
            origin = h.get("origin")
            foreign = h.get("sec-fetch-site") in ("cross-site", "same-site") or bool(
                origin and _hostname(urlsplit(origin).netloc) not in LOCAL_HOSTS
            )
            if scope["method"] != "GET" and foreign:
                await self._refuse(scope, receive, send, 403, "no writes from websites")
                return
        await self.app(scope, receive, send)

    @staticmethod
    async def _refuse(scope: Scope, receive: Receive, send: Send, status: int, error: str) -> None:
        await JSONResponse({"error": error}, status_code=status)(scope, receive, send)


async def on_rejected(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, Rejected)
    return JSONResponse({"error": exc.detail}, status_code=exc.status)


app = Starlette(
    routes=[
        Route("/api/v1/join", join, methods=["POST"]),
        Route("/api/v1/leave", leave, methods=["POST"]),
        Route("/api/v1/rename", rename, methods=["POST"]),
        Route("/api/v1/peers", list_peers),
        Route("/api/v1/send", send, methods=["POST"]),
        Route("/api/v1/prompt", prompt, methods=["POST"]),
        Route("/api/v1/ack", ack, methods=["POST"]),
        Route("/api/v1/history", history),
        Route("/api/v1/events", events),
        Route("/api/v1/tail", tail),
    ],
    middleware=[Middleware(Guard)],
    exception_handlers={Rejected: on_rejected},
)


def serve() -> None:
    global store
    if config.HOST not in config.LOOPBACK and not config.serve_token():
        raise SystemExit(f"peerbus: refusing to listen on {config.HOST} without a token; run `peerbus token` first")
    if config.HOST in config.LOOPBACK:
        config.SERVED_FILE.unlink(missing_ok=True)
    else:  # sessions on this machine look for the bus here instead of starting a second one on localhost
        host = f"[{config.HOST}]" if ":" in config.HOST else config.HOST
        config.STATE.mkdir(parents=True, exist_ok=True)
        config.SERVED_FILE.write_text(json.dumps({"url": f"http://{host}:{config.PORT}"}) + "\n")
    store = Store(config.DB_PATH)
    uvicorn.run(app, host=config.HOST, port=config.PORT, log_level="info")
