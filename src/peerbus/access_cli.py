"""`peerbus access`: on the hub, give another machine a token that can reach only the peers you name."""

import argparse
import re
import secrets
import sys
import time

from peerbus import access, client, config
from peerbus.store import Store

TTL_RE = re.compile(r"^(\d+)([mhd])$")
TTL_UNIT = {"m": 60, "h": 3600, "d": 86400}
LABEL_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,39}$")


def _store() -> Store:
    if config.remote():
        raise client.BusError("grants live on the hub: run `peerbus access` on the machine that runs the bus")
    return Store(config.DB_PATH)


def _ttl(raw: str) -> float | None:
    if not raw:
        return None
    if not (m := TTL_RE.match(raw)):
        raise client.BusError(f"bad --ttl {raw!r}: use e.g. 90m, 12h or 30d")
    return time.time() + int(m[1]) * TTL_UNIT[m[2]]


def _lists(a: argparse.Namespace) -> tuple[tuple[str, ...], tuple[str, ...]]:
    try:
        allow = access.patterns(a.allow) if a.allow is not None else ()
        allow_to = access.patterns(a.allow_to) if a.allow_to is not None else allow
        allow_from = access.patterns(a.allow_from) if a.allow_from is not None else allow_to
    except ValueError as exc:
        raise client.BusError(str(exc)) from exc
    return allow_to, allow_from


def _ensure_admin_token() -> None:
    """A grant means nothing while the bus answers without a token, so the first one creates it."""
    if config.TOKEN_FILE.exists():  # not serve_token(): a PEERBUS_TOKEN in this shell says nothing about the daemon
        return
    from peerbus.cli import _write_private  # one writer for secret files

    _write_private(config.TOKEN_FILE, secrets.token_urlsafe(32))
    print(f"created the bus token ({config.TOKEN_FILE}); sessions on this machine use it by themselves", file=sys.stderr)


def _check_enforced() -> None:
    if client.open_without_token():
        print(
            f"warning: the running bus ({config.url()}) answers without a token, so it runs a peerbus older than "
            f"token auth and enforces no grant. Restart it: {config.CLI} restart",
            file=sys.stderr,
        )


def _changed(grant_id: str) -> None:
    client.grant_changed(grant_id)
    _check_enforced()


def _label(raw: str) -> str:
    label = raw.strip().lower()
    if not LABEL_RE.match(label):
        raise client.BusError(f"bad label {raw!r}: 1-40 chars of a-z 0-9 . _ -")
    return label


def _show(g: dict[str, object]) -> str:
    expires = time.strftime("%Y-%m-%d %H:%M", time.localtime(g["expires_at"])) if g["expires_at"] else "never"  # type: ignore[arg-type]
    state = "revoked" if g["revoked_at"] else ("live" if access.live(g) else "expired")  # type: ignore[arg-type]
    return (
        f"{g['label']:<16} {state:<8} {g['role']:<9} {g['name_pattern']:<16} "
        f"to {','.join(g['allow_to']) or '-':<22} from {','.join(g['allow_from']) or '-':<22} expires {expires}"  # type: ignore[arg-type]
    )


def grant(a: argparse.Namespace) -> None:
    store, label = _store(), _label(a.label)
    if store.grant(label=label):
        raise client.BusError(f"a grant named {label!r} exists: `peerbus access rotate {label}` gives it a new token")
    try:
        pattern = access.valid_pattern(a.name or label)
    except ValueError as exc:
        raise client.BusError(str(exc)) from exc
    allow_to, allow_from = _lists(a)
    if a.role in access.OWNING_ROLES and not allow_to:
        raise client.BusError("name who it may reach: --allow NAME[,NAME...]")
    if a.role in access.OWNING_ROLES and pattern == "*":
        raise client.BusError("a grant that owns every name is the bus token: use `peerbus token` for that")
    _ensure_admin_token()
    from peerbus.cli import require_enforcing

    require_enforcing(grants=True)
    token, grant_id = access.new_token(), f"g_{secrets.token_hex(4)}"
    store.add_grant({
        "grant_id": grant_id, "label": label, "token_sha256": access.digest(token), "role": a.role,
        "name_pattern": pattern, "allow_to": allow_to, "allow_from": allow_from,
        "can_rename": int(a.can_rename), "expires_at": _ttl(a.ttl), "revoked_at": None, "last_used_at": None,
    })
    print(token)
    print(_show(store.grant(label=label) or {}), file=sys.stderr)
    print(f"on the other machine: {config.CLI} connect <this bus's URL>, then paste the token above", file=sys.stderr)
    _check_enforced()


def list_grants(_: argparse.Namespace) -> None:
    for g in _store().grants():
        last = time.strftime("%m-%d %H:%M", time.localtime(g["last_used_at"])) if g["last_used_at"] else "never"
        print(f"{_show(g)}  used {last}")


def update(a: argparse.Namespace) -> None:
    store, label = _store(), _label(a.label)
    if not (g := store.grant(label=label)):
        raise client.BusError(f"no grant named {label!r}")
    try:  # only what is given changes; --allow sets both lists
        both = access.patterns(a.allow) if a.allow is not None else None
        keep_to = both if both is not None else tuple(g["allow_to"])  # --allow '' empties the lists
        keep_from = both if both is not None else tuple(g["allow_from"])
        allow_to = access.patterns(a.allow_to) if a.allow_to is not None else keep_to
        allow_from = access.patterns(a.allow_from) if a.allow_from is not None else keep_from
    except ValueError as exc:
        raise client.BusError(str(exc)) from exc
    fields: dict[str, object] = {"allow_to": allow_to, "allow_from": allow_from}
    if a.ttl:
        fields["expires_at"] = _ttl(a.ttl)
    if a.can_rename is not None:
        fields["can_rename"] = int(a.can_rename)
    store.update_grant(label, **fields)
    print(_show(store.grant(label=label) or {}))
    _changed(g["grant_id"])


def rotate(a: argparse.Namespace) -> None:
    store, label = _store(), _label(a.label)
    if not (g := store.grant(label=label)):
        raise client.BusError(f"no grant named {label!r}")
    token = access.new_token()
    store.update_grant(label, token_sha256=access.digest(token), revoked_at=None)
    print(token)
    print("the old token stopped working; streams opened with it end now", file=sys.stderr)
    _changed(g["grant_id"])


def revoke(a: argparse.Namespace) -> None:
    store, label = _store(), _label(a.label)
    if not (g := store.grant(label=label)):
        raise client.BusError(f"no grant named {label!r}")
    store.update_grant(label, revoked_at=time.time())
    print(f"revoked {label}: its token stopped working and its sessions left the bus")
    _changed(g["grant_id"])


def register(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    ac = sub.add_parser("access", help="on the hub: tokens that reach only the peers you name")
    acs = ac.add_subparsers(dest="access_cmd", required=True)

    def lists(p: argparse.ArgumentParser) -> None:
        p.add_argument("--allow", help="peers it may see and text, and that may text it (comma-separated, prefix* ok)")
        p.add_argument("--allow-to", help="only these may be seen and texted (default: --allow)")
        p.add_argument("--allow-from", help="only these may text it (default: --allow-to); holds for admin sessions too")
        p.add_argument("--ttl", default="", help="expire after e.g. 12h or 30d (default: never)")

    g = acs.add_parser("grant", help="create a grant and print its token once")
    g.add_argument("label", help="the grant's name; also the bus name its session gets, unless --name")
    g.add_argument("--name", default="", help="bus name or prefix (worker, or worker-* for several sessions)")
    g.add_argument("--role", choices=access.ROLES, default="peer", help="peer (default), sender, observer or admin")
    g.add_argument("--can-rename", action="store_true", help="let its sessions rename within --name")
    lists(g)
    g.set_defaults(fn=grant)
    acs.add_parser("list", help="every grant, live or not").set_defaults(fn=list_grants)
    u = acs.add_parser("update", help="change who a grant may reach; its open streams restart")
    u.add_argument("label")
    u.add_argument("--can-rename", action=argparse.BooleanOptionalAction, default=None)
    lists(u)
    u.set_defaults(fn=update)
    for verb, fn, text in (("rotate", rotate, "print a new token; the old one stops working"),
                           ("revoke", revoke, "stop the token for good; its sessions leave the bus")):
        p = acs.add_parser(verb, help=text)
        p.add_argument("label")
        p.set_defaults(fn=fn)
