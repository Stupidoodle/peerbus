"""Who may do what on the bus: the admin token, scoped grants, and the rules both obey.

The daemon trusts only what a request's token proves. The admin token (`peerbus token`) may act as
any name. A grant (`peerbus access grant`) is a token bound to one name or name prefix, with a list
of peers it may see and text (`allow_to`) and a list of peers that may text it (`allow_from`). The
second list is a wall: it holds against every sender, admin-token sessions included, so a personal
session cannot leak into a session that was let in for one conversation.
"""

import hashlib
import re
import secrets
import time
from dataclasses import dataclass
from fnmatch import fnmatchcase
from typing import Any

ROLES = ("admin", "peer", "sender", "observer")
TOKEN_PREFIX = "pb_"
PATTERN_RE = re.compile(r"^(\*|[a-z0-9][a-z0-9._-]{0,38}\*?)$")  # an exact name, a name prefix ending in *, or *
OWNING_ROLES = ("peer", "sender")  # roles whose name_pattern claims names on the bus


def new_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def valid_pattern(raw: str) -> str:
    pattern = raw.strip().lower()
    if not PATTERN_RE.match(pattern):
        raise ValueError(f"bad name or pattern {raw!r}: a name, a prefix ending in *, or *")
    return pattern


def patterns(raw: str) -> tuple[str, ...]:
    """'lead, qa-*' -> ('lead', 'qa-*'); '' -> ()."""
    return tuple(valid_pattern(p) for p in raw.split(",") if p.strip())


@dataclass(frozen=True, slots=True)
class Auth:
    """What one request's token proves. `token_digest` lets an open stream notice a rotated token."""

    role: str
    label: str = "admin"
    grant_id: str | None = None
    name_pattern: str = "*"
    allow_to: tuple[str, ...] = ("*",)
    allow_from: tuple[str, ...] = ("*",)
    can_rename: bool = True
    token_digest: str = ""

    @property
    def admin(self) -> bool:
        return self.role == "admin"

    @property
    def exact(self) -> bool:
        return "*" not in self.name_pattern

    @property
    def host(self) -> str:
        """The host column a scoped session gets: never the body's, so it cannot pose as this machine."""
        return f"grant:{self.grant_id}"


def live(row: dict[str, Any], now: float | None = None) -> bool:
    now = time.time() if now is None else now
    return row["revoked_at"] is None and (row["expires_at"] is None or row["expires_at"] > now)


def from_grant(row: dict[str, Any]) -> Auth:
    return Auth(
        role=row["role"],
        label=row["label"],
        grant_id=row["grant_id"],
        name_pattern=row["name_pattern"],
        allow_to=tuple(row["allow_to"]),
        allow_from=tuple(row["allow_from"]),
        can_rename=bool(row["can_rename"]),
        token_digest=row["token_sha256"],
    )


def matches(name: str, pats: tuple[str, ...]) -> bool:
    return any(fnmatchcase(name, p) for p in pats)


def owns(auth: Auth, name: str) -> bool:
    """Acts as `name`. Observers own no name: they see only their allow lists."""
    return auth.admin or (auth.role in OWNING_ROLES and fnmatchcase(name, auth.name_pattern))


def can_see(auth: Auth, name: str) -> bool:
    return auth.admin or owns(auth, name) or matches(name, auth.allow_to + auth.allow_from)


def can_send_to(auth: Auth, name: str) -> bool:
    return auth.admin or (auth.role in OWNING_ROLES and matches(name, auth.allow_to))


def owners(grants: list[Auth], name: str) -> list[Auth]:
    """The scoped grants whose name pattern claims `name`."""
    return [g for g in grants if g.role in OWNING_ROLES and fnmatchcase(name, g.name_pattern)]


def accepts(grants: list[Auth], target: str, sender: str) -> bool:
    """The wall: a name claimed by a grant takes mail only from that grant's own names and its allow_from."""
    return all(fnmatchcase(sender, g.name_pattern) or matches(sender, g.allow_from) for g in owners(grants, target))


def reserved_by(grants: list[Auth], name: str) -> Auth | None:
    """The grant that reserves exactly `name`, so no other session can take it."""
    return next((g for g in grants if g.role in OWNING_ROLES and g.exact and g.name_pattern == name), None)


def viewer(grants: list[Auth], name: str) -> Auth | None:
    """Whose eyes a copy for `name` is read with: the grant that claims it, if any."""
    found = owners(grants, name)
    return found[0] if found else None
