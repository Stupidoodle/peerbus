"""SQLite persistence for peers and messages."""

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
"""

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

    def ensure(self, name: str) -> None:
        now = time.time()
        self._db.execute("INSERT OR IGNORE INTO peers VALUES (?, 'unknown', ?, ?, NULL, NULL)", (name, now, now))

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

    def ack(self, recipient: str, seqs: list[int]) -> None:
        self._db.executemany(
            "UPDATE messages SET delivered_at = ? WHERE recipient = ? AND seq = ? AND delivered_at IS NULL",
            [(time.time(), recipient, s) for s in seqs],
        )

    def history(self, name: str, limit: int) -> list[Row]:
        rows = self._rows(  # what `name` sent to several peers shows once, as its first copy
            "SELECT * FROM messages m WHERE recipient = ? OR (sender = ? AND (group_id IS NULL OR seq = "
            "(SELECT MIN(seq) FROM messages WHERE group_id = m.group_id))) ORDER BY seq DESC LIMIT ?",
            name,
            name,
            limit,
        )
        return rows[::-1]

    def pair_count(self, a: str, b: str, since: float) -> int:
        return int(
            self._db.execute(
                "SELECT COUNT(*) FROM messages WHERE created_at > ? AND "
                "((sender = ? AND recipient = ?) OR (sender = ? AND recipient = ?))",
                (since, a, b, b, a),
            ).fetchone()[0]
        )
