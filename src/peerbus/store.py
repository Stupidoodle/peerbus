"""SQLite persistence for peers, messages and access grants."""

import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS peers (
    name      TEXT PRIMARY KEY,
    harness   TEXT NOT NULL,
    joined_at REAL NOT NULL,
    last_seen REAL NOT NULL,
    pid       INTEGER,
    host      TEXT
);
CREATE TABLE IF NOT EXISTS messages (
    seq          INTEGER PRIMARY KEY AUTOINCREMENT,
    sender       TEXT NOT NULL,
    recipient    TEXT NOT NULL,
    text         TEXT NOT NULL,
    created_at   REAL NOT NULL,
    delivered_at REAL,
    group_id     TEXT,
    cc           TEXT,
    via          TEXT
);
CREATE INDEX IF NOT EXISTS messages_pending ON messages (recipient, delivered_at, seq);
CREATE TABLE IF NOT EXISTS grants (
    grant_id     TEXT PRIMARY KEY,
    label        TEXT NOT NULL UNIQUE,
    token_sha256 TEXT NOT NULL UNIQUE,
    role         TEXT NOT NULL,
    name_pattern TEXT NOT NULL,
    allow_to     TEXT NOT NULL,
    allow_from   TEXT NOT NULL,
    can_rename   INTEGER NOT NULL DEFAULT 0,
    created_at   REAL NOT NULL,
    expires_at   REAL,
    revoked_at   REAL,
    last_used_at REAL
);
CREATE TABLE IF NOT EXISTS holders (
    name    TEXT PRIMARY KEY,
    pid     INTEGER,
    host    TEXT,
    session TEXT NOT NULL,
    since   REAL NOT NULL,
    prior   TEXT NOT NULL,
    prior_since REAL NOT NULL,
    window  TEXT NOT NULL,
    folder  TEXT NOT NULL,
    helper  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS shelf (
    seq     INTEGER PRIMARY KEY,
    session TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS aliases (
    old   TEXT PRIMARY KEY,
    new   TEXT NOT NULL,
    since REAL NOT NULL,
    at    REAL NOT NULL
);
"""
GRANT_JSON = ("allow_to", "allow_from")

type Row = dict[str, Any]


class Store:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(SCHEMA)
        if "host" not in self._columns("peers"):  # bus.db from 0.1
            self._db.execute("ALTER TABLE peers ADD COLUMN host TEXT")
        for column in ("group_id", "cc", "via"):  # bus.db from before @ mentions
            if column not in self._columns("messages"):
                self._db.execute(f"ALTER TABLE messages ADD COLUMN {column} TEXT")
        os.chmod(path, 0o600)

    def _columns(self, table: str) -> set[str]:
        return {r["name"] for r in self._db.execute(f"PRAGMA table_info({table})")}

    def _rows(self, sql: str, *args: object) -> list[Row]:
        return [dict(r) for r in self._db.execute(sql, args)]

    def join(self, name: str, harness: str, pid: int | None = None, host: str | None = None) -> None:
        now = time.time()
        self._db.execute(
            "INSERT INTO peers VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (name) DO UPDATE SET harness = excluded.harness, "
            "last_seen = excluded.last_seen, pid = CASE WHEN excluded.host IS NOT NULL AND excluded.host IS NOT peers.host "
            "THEN excluded.pid ELSE coalesce(excluded.pid, peers.pid) END, "
            "host = coalesce(excluded.host, peers.host)",
            (name, harness, now, now, pid, host),
        )

    def ensure(self, name: str, host: str | None = None) -> None:
        """A row for `name`; a scoped caller's row carries its grant's host, so revoking the grant removes it."""
        now = time.time()
        self._db.execute("INSERT OR IGNORE INTO peers VALUES (?, 'unknown', ?, ?, NULL, ?)", (name, now, now, host))
        if host:
            self._db.execute("UPDATE peers SET host = ? WHERE name = ? AND host IS NULL", (host, name))

    def get(self, name: str) -> Row | None:
        rows = self._rows("SELECT name, harness, last_seen, pid, host FROM peers WHERE name = ?", name)
        return rows[0] if rows else None

    def leave(self, name: str) -> None:
        self._db.execute("DELETE FROM peers WHERE name = ?", (name,))

    def rename(self, old: str, new: str, harness: str, pid: int | None = None, host: str | None = None) -> None:
        """Move a peer to a new name; its unread mail moves with it."""
        if pid is None and (row := self.get(old)):
            pid = row["pid"]
        self.join(new, harness, pid, host)
        if old != new:
            self._db.execute(
                "UPDATE messages SET recipient = ? WHERE recipient = ? AND delivered_at IS NULL", (new, old)
            )
            self.leave(old)

    # Holders: which session has a name, so its mail stays its own. A table of its own, so that an older
    # daemon still opens this file.
    def hold(
        self, name: str, pid: int | None, host: str | None, session: str = "", window: str = "", folder: str = "",
        helper: bool = False, shared: bool = False,
    ) -> None:
        """`name` now belongs to this session (`session`: the harness's id for it, '' if unknown). Call it before `join`.

        Another session's unread mail was not written to the newcomer: it is shelved until the session it was for
        comes back, under whatever name. A client that knows no ids (an older one) keeps the mail with the name, and
        so does a `shared` name, which a grant gives to every session of a machine.
        """
        if pid is None:
            return  # a script or a plain shell: no session to keep mail apart for
        now, before = time.time(), self.holder(name)
        same, since, prior, prior_since = False, now, "", 0.0
        if before:
            process = before["pid"] == pid and (before["host"] == host or None in (before["host"], host))
            same = process or shared or not before["session"] or before["session"] == session
            if same:
                since, prior, prior_since = before["since"], before["prior"], before["prior_since"]
            else:
                prior, prior_since = before["session"], before["since"]
            if process and session and session == prior:  # it did not know its id at first, or was resumed from inside
                since, prior, prior_since = prior_since, "", 0.0
            if same:
                session = session or before["session"]
        elif (row := self.get(name)) and row["pid"] in (None, pid):  # a peer from before this table
            same, since = True, 0.0
        if not same:
            if before:
                self._db.execute(
                    "INSERT OR REPLACE INTO shelf SELECT seq, ? FROM messages WHERE recipient = ? AND delivered_at IS NULL",
                    (before["session"], name),
                )
            self._db.execute("UPDATE messages SET delivered_at = 0 WHERE recipient = ? AND delivered_at IS NULL", (name,))
            self._db.execute("DELETE FROM aliases WHERE new = ?", (name,))  # those led to the session that had it before
        if session:
            self._db.execute(
                "UPDATE messages SET delivered_at = NULL, recipient = ? WHERE delivered_at = 0 AND seq IN "
                "(SELECT seq FROM shelf WHERE session = ?)",
                (name, session),
            )
            self._db.execute("DELETE FROM shelf WHERE session = ?", (session,))
        self._db.execute(
            "INSERT OR REPLACE INTO holders (name, pid, host, session, since, prior, prior_since, window, folder, helper) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (name, pid, host, session, since, prior, prior_since, window, folder, int(helper)),
        )
        self._db.execute("DELETE FROM aliases WHERE old = ?", (name,))

    def holder(self, name: str) -> Row | None:
        rows = self._rows("SELECT * FROM holders WHERE name = ?", name)
        return rows[0] if rows else None

    def holders(self) -> dict[str, Row]:
        return {r["name"]: r for r in self._rows("SELECT * FROM holders")}

    def alias(self, old: str, new: str) -> None:
        """Mail for `old` goes to `new` from now on, until a session takes the name `old`."""
        since = held["since"] if (held := self.holder(old)) else 0.0
        self._db.execute("UPDATE aliases SET new = ? WHERE new = ?", (new, old))  # names from before `old` lead on too
        self._db.execute("DELETE FROM aliases WHERE old = ?", (new,))
        self._db.execute(
            "INSERT OR REPLACE INTO aliases (old, new, since, at) VALUES (?, ?, ?, ?)", (old, new, since, time.time())
        )
        self._db.execute("DELETE FROM holders WHERE name = ?", (old,))

    def aliases(self, after: float) -> dict[str, str]:
        return {r["old"]: r["new"] for r in self._rows("SELECT old, new FROM aliases WHERE at > ?", after)}

    def touch(self, name: str) -> None:
        self._db.execute("UPDATE peers SET last_seen = ? WHERE name = ?", (time.time(), name))

    def has(self, name: str) -> bool:
        return self._db.execute("SELECT 1 FROM peers WHERE name = ?", (name,)).fetchone() is not None

    def peers(self) -> list[Row]:
        return self._rows("SELECT name, harness, last_seen, pid, host FROM peers ORDER BY last_seen DESC")

    def add(
        self, sender: str, recipient: str, text: str, group_id: str | None = None, cc: str | None = None,
        via: str | None = None,
    ) -> int:
        """Store one copy; a message to several peers is one row each, sharing `group_id`, with the
        others listed in `cc`. `via` is "user" when a person typed it rather than an agent."""
        cur = self._db.execute(
            "INSERT INTO messages (sender, recipient, text, created_at, group_id, cc, via) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (sender, recipient, text, time.time(), group_id, cc, via),
        )
        return int(cur.lastrowid or 0)

    def pending(self, recipient: str, after: int) -> list[Row]:
        return self._rows(
            "SELECT * FROM messages WHERE recipient = ? AND delivered_at IS NULL AND seq > ? ORDER BY seq",
            recipient,
            after,
        )

    def since(self, after: int) -> list[Row]:
        return self._rows("SELECT * FROM messages WHERE seq > ? ORDER BY seq", after)

    def last_seq(self) -> int:
        return int(self._db.execute("SELECT COALESCE(MAX(seq), 0) FROM messages").fetchone()[0])

    def ack(self, recipient: str, seqs: list[int]) -> list[int]:
        """Mark messages delivered; the ones that were this recipient's to acknowledge."""
        sql = "UPDATE messages SET delivered_at = ? WHERE recipient = ? AND seq = ? AND delivered_at IS NULL"
        return [s for s in seqs if self._db.execute(sql, (time.time(), recipient, s)).rowcount]

    def ever_read(self, recipient: str) -> bool:
        sql = "SELECT 1 FROM messages WHERE recipient = ? AND delivered_at > 0 LIMIT 1"
        return self._db.execute(sql, (recipient,)).fetchone() is not None

    def own_history(self, name: str, limit: int) -> list[Row]:
        """What the session called `name` sent and received, under its earlier names too, without the mail of
        sessions that had one of these names before it."""
        held = self.holder(name)
        rows = {m["seq"]: m for m in self.history(name, limit, held["since"] if held else 0.0)}
        for a in self._rows("SELECT * FROM aliases WHERE new = ?", name):
            rows |= {m["seq"]: m for m in self.history(a["old"], limit, a["since"], a["at"])}
        return [rows[seq] for seq in sorted(rows)[-limit:]]

    def history(self, name: str, limit: int, since: float = 0.0, until: float = 1e12) -> list[Row]:
        """What `name` sent and received, oldest first. With `since`/`until`, what it read or still has unread from
        that time: mail that a rename brought along was written before the name existed."""
        rows = self._rows(  # what `name` sent to several peers shows once, as its first copy
            "SELECT * FROM messages m WHERE (recipient = ? AND (? = 0 OR delivered_at IS NULL OR delivered_at BETWEEN "
            "? AND ?)) OR (sender = ? AND created_at BETWEEN ? AND ? AND (group_id IS NULL OR seq = "
            "(SELECT MIN(seq) FROM messages WHERE group_id = m.group_id))) ORDER BY seq DESC LIMIT ?",
            name,
            since,
            since,
            until,
            name,
            since,
            until,
            limit,
        )
        return rows[::-1]

    def peers_on(self, host: str) -> list[str]:
        return [r["name"] for r in self._rows("SELECT name FROM peers WHERE host = ?", host)]

    # Grants: only a token's sha256 is stored; the token itself is printed once and never kept.
    @staticmethod
    def _grant(row: Row) -> Row:
        return {**row, **{k: json.loads(row[k]) for k in GRANT_JSON}}

    def add_grant(self, grant: Row) -> None:
        row = {**grant, **{k: json.dumps(list(grant[k])) for k in GRANT_JSON}, "created_at": time.time()}
        cols = ", ".join(row)
        self._db.execute(f"INSERT INTO grants ({cols}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))

    def update_grant(self, label: str, **fields: object) -> None:
        row = {k: json.dumps(list(v)) if k in GRANT_JSON else v for k, v in fields.items()}  # type: ignore[arg-type]
        sets = ", ".join(f"{k} = ?" for k in row)
        self._db.execute(f"UPDATE grants SET {sets} WHERE label = ?", (*row.values(), label))

    def grant(self, *, label: str | None = None, grant_id: str | None = None, token_sha256: str | None = None) -> Row | None:
        key, value = next((k, v) for k, v in (("label", label), ("grant_id", grant_id), ("token_sha256", token_sha256)) if v)
        rows = self._rows(f"SELECT * FROM grants WHERE {key} = ?", value)
        return self._grant(rows[0]) if rows else None

    def grants(self) -> list[Row]:
        return [self._grant(r) for r in self._rows("SELECT * FROM grants ORDER BY created_at")]

    def live_grants(self, now: float) -> list[Row]:
        return [
            self._grant(r)
            for r in self._rows(
                "SELECT * FROM grants WHERE revoked_at IS NULL AND (expires_at IS NULL OR expires_at > ?)", now
            )
        ]

    def used_grant(self, grant_id: str, now: float) -> None:
        self._db.execute(
            "UPDATE grants SET last_used_at = ? WHERE grant_id = ? AND coalesce(last_used_at, 0) < ?", (now, grant_id, now - 60)
        )

    def pair_count(self, a: str, b: str, since: float) -> int:
        return int(
            self._db.execute(
                "SELECT COUNT(*) FROM messages WHERE created_at > ? AND "
                "((sender = ? AND recipient = ?) OR (sender = ? AND recipient = ?))",
                (since, a, b, b, a),
            ).fetchone()[0]
        )
