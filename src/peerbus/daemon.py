"""Bus daemon: JSON API, one SSE wake stream per listening peer, and a tail stream of all traffic."""

import asyncio
import contextlib
import difflib
import hashlib
import hmac
import json
import os
import re
import time
import uuid
from collections import defaultdict
from collections.abc import AsyncIterator, Callable
from urllib.parse import urlsplit

import uvicorn
from sse_starlette import EventSourceResponse
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from peerbus import access, config, detect
from peerbus.access import Auth
from peerbus.mentions import mentions
from peerbus.store import Row, Store

ALL = "*"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,39}$")
HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
LOCAL_HOSTS = {config.HOST, "[::1]", *config.LOOPBACK}
REMOTE_TTL_S = 3600  # a peer whose pid we cannot check (another machine, a script) counts as gone after an hour unheard
ALIAS_TTL_S = 7 * 86400  # how long a renamed session still gets mail sent to its old name
TAKEOVER_S = config.TAKEOVER_S  # how long a listener that was replaced waits before it takes over again
MAX_MENTIONS = 50  # @names looked at in one message
LEASE_S = 10  # mail handed to one listener is offered to another only if it stays unacknowledged this long

store: Store  # opened by serve(), so importing this module touches no files
waiters: defaultdict[str, set[asyncio.Event]] = defaultdict(set)
modes: dict[asyncio.Event, str] = {}  # how each stream wakes its agent: channel, hook or listen
MODES = ("channel", "hook", "listen")
PROMPT_REPEAT_S = 5  # a harness that fires its prompt hook twice for one prompt still sends once
recent_prompts: dict[tuple[str, str], tuple[float, list[dict[str, object]]]] = {}
ADMIN_LOCAL = Auth("admin")  # no token and no grants on this bus: local clients act as anyone, as before
RECHECK_S = 5  # an open stream re-checks its token this often, so a revoked or rotated one stops within seconds
by_grant: defaultdict[str, set[asyncio.Event]] = defaultdict(set)  # open streams per grant, to end them on revoke
line_up: defaultdict[str, list[asyncio.Event]] = defaultdict(list)  # listeners per name, oldest first: the last gets the mail
ending: set[asyncio.Event] = set()  # streams on a name that moved: their clients reconnect under the new one
leased: dict[int, tuple[asyncio.Event, float]] = {}  # message -> the listener it was handed to, until it is acknowledged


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


def text_of(body: dict[str, object], key: str, limit: int = 80) -> str:
    return " ".join(str(body.get(key) or "").split())[:limit]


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
    host = p["host"] or config.HOSTNAME
    if host.startswith("grant:") and not grant_live(host.removeprefix("grant:")):
        return False
    if listening(p["name"]):
        return True
    if host == config.HOSTNAME and p["pid"]:
        return alive(p["pid"])
    return p["last_seen"] > time.time() - REMOTE_TTL_S


def ended(p: Row) -> bool:
    """Gone from this machine, so mail for it would never be read: its session is over, or no session ever had the
    name (some process once sent under it), it has been silent for an hour and has never read a message. A mailbox
    that a script reads now and then stays open, and a session on another machine may be asleep."""
    if (p["host"] or config.HOSTNAME) != config.HOSTNAME or active(p):
        return False
    return bool(p["pid"]) or not store.ever_read(p["name"])


class Directory:
    """Who a name means, for one request."""

    def __init__(self) -> None:
        self.rows = {p["name"]: p for p in store.peers()}
        self.aliases = store.aliases(time.time() - ALIAS_TTL_S)
        self.windows: defaultdict[str, list[str]] = defaultdict(list)
        for name, h in store.holders().items():
            if h["window"] and not h["helper"] and (p := self.rows.get(name)) and active(p):
                self.windows[h["window"]].append(name)

    def find(self, asked: str, auth: Auth = ADMIN_LOCAL) -> list[str]:
        """The sessions `asked` can mean: the one with that name, else those it leads to as a tmux window's name or
        as a name a session had before. More than one: nobody can tell which. A scoped token gets exact names only,
        or it would learn what else its peers, and those it may not see, are called."""
        row = self.rows.get(asked)
        if row and (active(row) or not auth.admin):
            return [] if ended(row) else [asked]
        if not auth.admin:
            return []
        if found := {*self.windows.get(asked, ()), *self.renamed(asked)}:
            return sorted(found)
        return [asked] if row and not ended(row) else []

    def renamed(self, old: str) -> list[str]:
        """The live session that was once called `old`, if there is one."""
        row = self.rows.get(self.aliases.get(old, ""))
        return [row["name"]] if row and active(row) else []


def called_now(name: str, pid: int | None = None, host: str | None = None) -> str:
    """The name of the session that calls itself `name`: a process started before a rename still uses the old one."""
    row = store.get(name)
    if pid and not (row and row["pid"] == pid) and (own := [p for p in store.peers() if (p["pid"], p["host"]) == (pid, host)]):
        return str(own[0]["name"])
    if row and (row["pid"] or listening(name)):
        return name
    return next(iter(Directory().renamed(name)), name)


def grant_loses(old: str, new: str) -> bool:
    """Whether a grant lists `old` but not `new`: a session that slips out of it would no longer be reached."""
    lists = [g.allow_to + g.allow_from for g in grants()]
    return any(access.matches(old, names) and not access.matches(new, names) for names in lists)


def nobody(asked: str) -> str:
    """Why `asked` cannot get mail and who was probably meant, for a sender that may see everyone."""
    live = [p for p in peers() if not p["helper"]]
    told = {p["name"]: p["name"] + (f" ({', '.join(x for x in (p['window'], p['folder']) if x)})" if p["folder"] else "") for p in live}
    labels = {word: p["name"] for p in live for word in (p["folder"], p["window"], p["name"]) if word}
    near = [labels[w] for w in difflib.get_close_matches(asked, labels, 5, 0.6)]
    near += [n for w, n in labels.items() if len(asked) > 2 and asked in w]
    why = f"the session {asked!r} has ended" if store.has(asked) else f"no peer named {asked!r}"
    meant = f" Close matches: {', '.join(dict.fromkeys(told[n] for n in near))}." if near else ""
    return f"{why}, nothing was sent.{meant} Do not pick another peer yourself: ask the user. peers: {', '.join(told.values()) or 'none'}"


def grants() -> list[Auth]:
    return [access.from_grant(r) for r in store.live_grants(time.time())]


def grant_live(grant_id: str) -> bool:
    row = store.grant(grant_id=grant_id)
    return bool(row) and access.live(row)


def held_by_other(name: str, host: str | None, pid: int | None, grant_id: str | None = None) -> bool:
    """Another live session owns `name`: one on another machine, another session on this one, or a grant
    that reserves it."""
    if (g := access.reserved_by(grants(), name)) and g.grant_id != grant_id:
        return True
    row = store.get(name)
    if not row or not row["host"] or not active(row):
        return False  # free, ended, or a sender-only row nobody owns
    if host and row["host"] != host:
        return True
    return row["pid"] != pid  # same machine: a session (or a shell join, pid None) owns its name


def free_name(name: str, host: str | None, pid: int | None, grant_id: str | None = None) -> str:
    """`name`, or the first `name-N` no other live session holds; the caller adopts what it gets."""
    base, n = name, 2
    while held_by_other(name, host, pid, grant_id):
        name, n = detect.suffixed(base, n), n + 1
    return name


def need(auth: Auth, *roles: str) -> None:
    if not auth.admin and auth.role not in roles:
        raise Rejected(403, f"a {auth.role} token cannot do this")


def bound(auth: Auth, name: str, verb: str) -> None:
    if not access.owns(auth, name):
        raise Rejected(403, f"this token is bound to {auth.name_pattern!r}: it cannot {verb} {name!r}")


def visible_peers(auth: Auth) -> list[Row]:
    """The peers this token may know about; a scoped caller learns no other machine's name."""
    if auth.admin:
        return peers()
    hidden = {"host": None, "window": "", "folder": ""}
    return [p if p["host"] == auth.host else {**p, **hidden} for p in peers() if access.can_see(auth, p["name"])]


def scrub(auth: Auth, m: Row) -> Row:
    """A message as a scoped caller may read it: cc trimmed to peers it can see, no group to count."""
    others = [o for o in json.loads(m["cc"] or "[]") if access.can_see(auth, o)]
    return {**m, "cc": json.dumps(others) if others else None, "group_id": None}


def may_reach(auth: Auth, gs: list[Auth], sender: str, to: str) -> bool:
    return access.can_send_to(auth, to) and access.accepts(gs, to, sender)


def wake(p: Row) -> str:
    """When this peer reads a message sent now, in words an agent can pass on."""
    if listening(p["name"]):
        return "now"
    return {
        "claude-code": "when its current turn ends",
        "strix": "only if it checks: Strix is never woken",
    }.get(p["harness"], "once it listens again")


def peers() -> list[Row]:
    """Peers whose session is still running (or who are listening); ended sessions drop off."""
    rows, holders = [], store.holders()
    for p in store.peers():
        if active(p):
            h = holders.get(p["name"]) or {"window": "", "folder": "", "helper": 0}
            more = {"window": h["window"], "folder": h["folder"], "helper": bool(h["helper"]), "wake": wake(p)}
            p.pop("pid")
            rows.append({**p, "listening": listening(p["name"]), "mode": mode(p["name"]), **more})
    return rows


def still_valid(auth: Auth) -> bool:
    """The token a stream was opened with still opens it: not revoked, expired or rotated."""
    if auth.grant_id:
        row = store.grant(grant_id=auth.grant_id)
        return bool(row) and access.live(row) and access.from_grant(row) == auth  # any change ends the stream
    token = config.serve_token()
    if auth.token_digest:
        return bool(token) and hmac.compare_digest(access.digest(token), auth.token_digest)
    return not token and not store.live_grants(time.time())


def not_leased(batch: list[Row], event: asyncio.Event) -> list[Row]:
    """`batch` up to the first message another listener was just handed and has not acknowledged yet."""
    now = time.time()
    for seq in [s for s, (_, at) in leased.items() if at < now - LEASE_S]:
        del leased[seq]
    for i, m in enumerate(batch):
        if m["seq"] in leased and leased[m["seq"]][0] is not event:
            return batch[:i]
    return batch


async def stream(
    key: str,
    fetch: Callable[[int], list[Row]],
    how: str = "",
    auth: Auth = ADMIN_LOCAL,
    view: Callable[[list[Row]], list[Row]] | None = None,
) -> AsyncIterator[dict[str, str]]:
    """Batches for `key`. Of several listeners on one name only the newest gets mail: they are one session
    listening twice, and work handed to both would be done twice. An older one steps in only when no newer one
    has been there for a while: the newest leaves with each message and comes back when its agent is done."""
    event, free_at = asyncio.Event(), 0.0
    waiters[key].add(event)
    named = key != ALL
    if named:
        line_up[key].append(event)
    if auth.grant_id:
        by_grant[auth.grant_id].add(event)
    if how:
        modes[event] = how
    after = 0
    try:
        while still_valid(auth) and event not in ending:
            event.clear()
            if named and line_up[key][-1] is not event:
                free_at = float("inf")
            elif free_at == float("inf"):
                free_at = time.time() + TAKEOVER_S
            batch = fetch(after) if free_at <= time.time() else []
            if named:
                batch = not_leased(batch, event)
            if batch:
                after = batch[-1]["seq"]
                if named:
                    leased.update({m["seq"]: (event, time.time()) for m in batch})
                if shown := (view(batch) if view else batch):
                    yield {"event": "messages", "id": str(after), "data": json.dumps(shown)}
                continue
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(event.wait(), min(RECHECK_S, max(free_at - time.time(), 0) or RECHECK_S))
    finally:
        waiters[key].discard(event)
        by_grant[auth.grant_id or ""].discard(event)
        modes.pop(event, None)
        ending.discard(event)
        if named:
            line_up[key].remove(event)
            notify(key)  # the next in line takes over
            store.touch(key)  # the TTL for peers on other machines counts from here, not from when they connected


async def join(request: Request) -> JSONResponse:
    auth: Auth = request.state.auth
    body = await request.json()
    harness = str(body.get("harness") or "unknown")[:40]
    if auth.admin:
        pid, host = pid_of(body), host_of(body)
        name, window = valid_name(body.get("name")), text_of(body, "window", 40).lower()
        if body.get("auto") and NAME_RE.match(window) and grant_loses(window, name) and not held_by_other(window, host, pid):
            name = window  # a title would hide this session from a grant that lists its window's name
        name = free_name(name, host, pid)
    else:  # the grant decides the name and the host; the body's pid only tells the grant's own sessions apart
        need(auth, "peer")
        pid, host, gid = pid_of(body), auth.host, auth.grant_id
        asked = valid_name(body.get("name"))
        if auth.exact:  # the grant reserves this name: it takes it over from whoever held it before the grant
            name = auth.name_pattern
        elif access.owns(auth, asked) and not held_by_other(asked, host, pid, gid):
            name = asked
        else:
            prefix, n = auth.name_pattern[:-1], 1
            while held_by_other(name := f"{prefix}{n}", host, pid, gid):
                n += 1
    hold(name, pid, host, body, auth)
    store.join(name, harness, pid, host)
    return JSONResponse({"name": name, "peers": visible_peers(auth)})


def hold(name: str, pid: int | None, host: str | None, body: dict[str, object], auth: Auth) -> None:
    """Record which session has `name`. A grant's session gets no window: it could claim a name it was not given."""
    window = text_of(body, "window", 40).lower() if auth.admin else ""
    folder = text_of(body, "folder") if auth.admin else ""
    session = text_of(body, "session")
    if not auth.admin:  # its own ids only: another session's would hand it that one's shelved mail
        session = f"{auth.grant_id}:{session}" if session and not auth.exact else ""
    store.hold(name, pid, host, session, window, folder, bool(body.get("helper")) and not auth.exact, shared=auth.exact)


async def rename(request: Request) -> JSONResponse:
    auth: Auth = request.state.auth
    body = await request.json()
    old, harness = valid_name(body.get("old")), str(body.get("harness") or "unknown")[:40]
    if auth.admin:
        pid, host, gid = pid_of(body), host_of(body), None
        old = called_now(old, pid, host)
        if body.get("auto") and grant_loses(old, valid_name(body.get("new"))):
            raise Rejected(403, f"an access grant lists {old!r}: only a rename by hand changes that name")
    else:
        need(auth, "peer")
        if not auth.can_rename:
            raise Rejected(403, "this token cannot rename")
        bound(auth, old, "rename")
        bound(auth, valid_name(body.get("new")), "take the name")
        pid, host, gid = pid_of(body), auth.host, auth.grant_id
    if held_by_other(old, host, pid, gid):  # not ours to move: join under the new name, leave `old` and its mail alone
        new = free_name(valid_name(body.get("new")), host, pid, gid)
        hold(new, pid, host, body, auth)
        store.join(new, harness, pid, host)
    else:
        new = old if valid_name(body.get("new")) == old else free_name(valid_name(body.get("new")), host, pid, gid)
        if new != old:
            hold(new, pid, host, body, auth)
        store.rename(old, new, harness, pid, host)
        if new != old:
            store.alias(old, new)
            ending.update(line_up.get(old, ()))
            notify(old)
    notify(new)
    return JSONResponse({"name": new, "peers": visible_peers(auth)})


async def leave(request: Request) -> JSONResponse:
    auth: Auth = request.state.auth
    body = await request.json()
    name, pid = valid_name(body.get("name")), pid_of(body)
    if not auth.admin:
        need(auth, "peer")
        bound(auth, name, "remove")
        if not (pid and held_by_other(name, auth.host, pid, auth.grant_id)):  # a session takes only its own name off
            store.leave(name)
    elif not (pid and held_by_other(name, host_of(body), pid)):  # a session leaving only takes its own name off
        store.leave(name)
    return JSONResponse({"ok": True})


async def list_peers(request: Request) -> JSONResponse:
    auth: Auth = request.state.auth
    need(auth, "peer", "observer")
    return JSONResponse(visible_peers(auth))


async def whoami(request: Request) -> JSONResponse:
    """What this request's token may do; how `peerbus connect` checks a token of any role."""
    a: Auth = request.state.auth
    me = {"role": a.role, "label": a.label, "name": a.name_pattern, "allow_to": list(a.allow_to),
          "allow_from": list(a.allow_from), "version": config.VERSION}
    return JSONResponse(me | ({"pid": os.getpid()} if a.admin else {}))


async def kick(request: Request) -> JSONResponse:
    """`peerbus access` changed a grant: end its open streams now; a revoked grant's sessions leave."""
    auth: Auth = request.state.auth
    if not auth.admin:
        raise Rejected(403, "managing grants needs the admin token")
    gid = str((await request.json()).get("grant_id") or "")
    for event in list(by_grant.get(gid, ())):
        event.set()
    if not grant_live(gid):
        for name in store.peers_on(f"grant:{gid}"):
            store.leave(name)
    return JSONResponse({"ok": True})


def live_mentions(text: str, exclude: set[str], who: Directory, auth: Auth) -> list[str]:
    """The @names in `text` that are live peers, minus `exclude`: a typo or a file path stays text."""
    found = [n for asked in mentions(text) if len(to := who.find(asked, auth)) == 1 for n in to]
    return [n for n in dict.fromkeys(found) if n not in exclude and active(who.rows[n])][:MAX_MENTIONS]


def missed(text: str, sender: str, who: Directory) -> list[dict[str, object]]:
    """@names a person typed that reached nobody but were probably meant to: at the start of the prompt, in one
    about peerbus, or close to a peer's name. Other @words (decorators, packages, handles) stay quiet."""
    live = [p for p in peers() if not p["helper"] and p["name"] != sender]
    words = {w for p in live for w in (p["name"], p["window"]) if w}
    out: list[dict[str, object]] = []
    for asked in mentions(text)[:MAX_MENTIONS]:
        to = who.find(asked)
        if len(to) == 1:
            continue
        near = to or difflib.get_close_matches(asked, words, 3, 0.75)
        if near or text.lstrip().lower().startswith(f"@{asked}") or "peerbus" in text.lower():
            out.append({"name": asked, "near": near})
    return out


def over_limit(sender: str, to: str) -> bool:
    window_start = time.time() - config.PAIR_WINDOW_S
    return config.PAIR_LIMIT > 0 and store.pair_count(sender, to, window_start) >= config.PAIR_LIMIT


def deliver(
    sender: str, recipients: list[str], text: str, via: str | None = None, sender_host: str | None = None
) -> list[dict[str, object]]:
    """Store one copy per recipient and wake each; copies share a group id and name the others in cc,
    trimmed for a scoped recipient to the peers it may know about."""
    group = uuid.uuid4().hex if len(recipients) > 1 else None
    gs = grants()
    store.ensure(sender, sender_host)
    store.touch(sender)
    sent = []
    for to in recipients:
        others = [r for r in recipients if r != to]
        readers = access.owners(gs, to)  # every grant that claims `to` must be allowed to know each name
        others = [o for o in others if all(access.can_see(g, o) for g in readers)]
        seq = store.add(sender, to, text, group, json.dumps(others) if others else None, via)
        notify(to)
        sent.append({"seq": seq, "to": to, "listening": listening(to), "wake": wake(store.get(to) or {"name": to, "harness": ""})})
    return sent


async def send(request: Request) -> JSONResponse:
    """Text `to`; every live peer @-mentioned in the text gets a copy too (each counts toward the loop guard)."""
    auth: Auth = request.state.auth
    body = await request.json()
    sender, to, text = valid_name(body.get("sender")), valid_name(body.get("to")), str(body.get("text") or "")
    if not text.strip() or len(text) > config.MAX_TEXT:
        raise Rejected(400, f"text must be 1-{config.MAX_TEXT} chars")
    gs, asked, who = grants(), to, Directory()
    if auth.admin:
        sender = called_now(sender)
    if not auth.admin:  # a peer it may not reach looks exactly like one that does not exist
        need(auth, *access.OWNING_ROLES)
        bound(auth, sender, "send as")
        if not (may_reach(auth, gs, sender, to) and who.find(to, auth)):
            raise Rejected(404, f"no peer named {to!r}; peers: {[p['name'] for p in visible_peers(auth)]}")
    elif len(found := who.find(to)) != 1:
        if found:
            raise Rejected(409, f"{to!r} could be {' or '.join(found)}; nothing was sent. Use the full name, or ask the user which one.")
        raise Rejected(404, nobody(to))
    else:
        to = found[0]
    if to == sender != asked:
        raise Rejected(400, f"{asked!r} is you, now called {to!r}; nothing was sent")
    if auth.admin and not access.accepts(gs, to, sender):
        allowed = sorted({p for g in access.owners(gs, to) for p in (g.name_pattern, *g.allow_from)})
        raise Rejected(403, f"{to!r} only takes messages from: {', '.join(allowed)}")
    if over_limit(sender, to):
        raise Rejected(429, f"loop guard: {config.PAIR_LIMIT} messages between {sender} and {to} in 10 min")
    cc = [n for n in live_mentions(text, {sender, to}, who, auth) if may_reach(auth, gs, sender, n) and not over_limit(sender, n)]
    first, *copies = deliver(sender, [to, *cc], text, sender_host=None if auth.admin else auth.host)
    return JSONResponse({**first, "cc": copies})


async def prompt(request: Request) -> JSONResponse:
    """A person typed `text` in `sender`'s session: send it to every live peer it @-mentions.

    For prompt hooks in any harness. Nothing mentioned, nothing sent: the hook then stays silent.
    """
    auth: Auth = request.state.auth
    body = await request.json()
    sender, text = valid_name(body.get("sender")), str(body.get("text") or "")
    if auth.admin:
        sender = called_now(sender)
    else:
        need(auth, *access.OWNING_ROLES)
        bound(auth, sender, "send as")
    if not text.strip() or len(text) > config.MAX_TEXT:
        return JSONResponse({"sent": [], "missed": []})
    now, key = time.time(), (sender, hashlib.sha256(text.encode()).hexdigest())
    for k, (at, _) in list(recent_prompts.items()):
        if at < now - PROMPT_REPEAT_S:
            del recent_prompts[k]
    if key in recent_prompts:
        return JSONResponse({"sent": recent_prompts[key][1], "missed": []})
    gs, who = grants(), Directory()
    named = live_mentions(text, {sender}, who, auth)
    recipients = [n for n in named if may_reach(auth, gs, sender, n) and not over_limit(sender, n)]
    sent = deliver(sender, recipients, text, "user", None if auth.admin else auth.host) if recipients else []
    recent_prompts[key] = (now, sent)
    return JSONResponse({"sent": sent, "missed": missed(text, sender, who) if auth.admin else []})


async def ack(request: Request) -> JSONResponse:
    auth: Auth = request.state.auth
    body = await request.json()
    name = valid_name(body.get("name"))
    if auth.admin:
        name = called_now(name)
    else:
        need(auth, "peer")
        bound(auth, name, "read the mail of")
    for seq in store.ack(name, [int(s) for s in body.get("seqs", [])]):
        leased.pop(seq, None)
    store.touch(name)
    return JSONResponse({"ok": True})


def seen_by(auth: Auth) -> Callable[[list[Row]], list[Row]] | None:
    """What a scoped caller may read of a batch: messages between peers it can see, scrubbed."""
    if auth.admin:
        return None
    ok = access.can_see
    return lambda rows: [
        scrub(auth, m) for m in rows if m["created_at"] >= auth.since and ok(auth, m["sender"]) and ok(auth, m["recipient"])
    ]


async def history(request: Request) -> JSONResponse:
    auth: Auth = request.state.auth
    name = valid_name(request.query_params.get("name"))
    need(auth, "peer", "observer")
    if auth.role == "peer":
        bound(auth, name, "read the history of")
    if not access.can_see(auth, name):
        return JSONResponse([])  # the same answer as for a name that never existed
    try:
        limit = min(max(int(request.query_params.get("limit", "20")), 1), 500)
    except ValueError:
        raise Rejected(400, "limit must be a number") from None
    mine = request.query_params.get("mine")  # only this session's, not an earlier namesake's
    rows = store.own_history(called_now(name) if auth.admin else name, limit) if mine else store.history(name, limit)
    view = seen_by(auth)
    return JSONResponse(view(rows) if view else rows)


async def events(request: Request) -> EventSourceResponse:
    auth: Auth = request.state.auth
    name = valid_name(request.query_params.get("name"))
    how = request.query_params.get("mode", "listen")
    if how not in MODES:
        raise Rejected(400, f"mode must be one of {MODES}")
    if auth.admin:
        name = called_now(name)
    else:
        need(auth, "peer")
        bound(auth, name, "listen as")
    store.ensure(name, None if auth.admin else auth.host)
    store.touch(name)
    fetch = lambda after: store.pending(name, after)
    return EventSourceResponse(stream(name, fetch, how, auth, seen_by(auth)), ping=15)


async def tail(request: Request) -> EventSourceResponse:
    auth: Auth = request.state.auth
    if not (auth.admin or auth.role == "observer"):
        raise Rejected(403, "tail needs the admin token or an observer grant")
    start = store.last_seq()
    return EventSourceResponse(stream(ALL, lambda after: store.since(max(after, start)), "", auth, seen_by(auth)), ping=15)


def _hostname(netloc: str) -> str:
    """Host without its port: '[::1]:7878' -> '[::1]', '127.0.0.1:7878' -> '127.0.0.1'."""
    if netloc.startswith("["):
        return netloc[: netloc.find("]") + 1]
    return netloc.rsplit(":", 1)[0] if netloc.count(":") == 1 else netloc


def _bearer(header: str) -> str:
    scheme, _, value = header.partition(" ")
    return value.strip() if scheme.lower() == "bearer" else ""


def authenticate(given: str, token: str) -> Auth | None:
    """The admin token, or a live grant's token; None for anything else."""
    if not given:
        return None
    if token and hmac.compare_digest(given.encode(), token.encode()):
        return Auth("admin", token_digest=access.digest(token))
    if given.startswith(access.TOKEN_PREFIX) and (row := store.grant(token_sha256=access.digest(given))) and access.live(row):
        store.used_grant(row["grant_id"], time.time())
        return access.from_grant(row)
    return None


def _versioned(send: Send) -> Send:
    """Every reply says which peerbus answers, so clients can tell a daemon older than themselves."""

    async def wrapped(message: dict) -> None:  # type: ignore[type-arg]
        if message["type"] == "http.response.start":
            message["headers"] = [*message.get("headers", []), (b"x-peerbus-version", config.VERSION.encode())]
        await send(message)

    return wrapped


class Guard:
    """Raw ASGI guard (no buffering, safe for SSE).

    With a token (`peerbus token`) or any grant (`peerbus access grant`), every request must carry a
    token, local ones too: `tailscale serve` and ssh tunnels arrive from 127.0.0.1, so the peer
    address proves nothing. What the token proves (admin or a grant) goes to the routes as
    request.state.auth. Without either, only a local Host is served, which stops DNS rebinding.
    Either way, writes from other websites are refused, so a web page cannot type into agents;
    browser GETs pass, so the API can be opened in a tab.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            send = _versioned(send)
            h = {k.decode().lower(): v.decode() for k, v in scope["headers"]}
            auth: Auth | None = ADMIN_LOCAL
            if (token := config.serve_token()) or store.live_grants(time.time()):
                if (auth := authenticate(_bearer(h.get("authorization", "")), token)) is None:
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
            scope.setdefault("state", {})["auth"] = auth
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
        Route("/api/v1/whoami", whoami),
        Route("/api/v1/grants/kick", kick, methods=["POST"]),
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
