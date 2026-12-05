"""Transactional reference implementation for preventing late replies from restoring deleted sessions."""

from __future__ import annotations

import sqlite3
from contextlib import AbstractContextManager
from pathlib import Path
from threading import RLock
from types import TracebackType
from typing import overload
from uuid import uuid4

_MISSING = object()


def _require_session_id(session_id: str) -> None:
    if not isinstance(session_id, str):
        raise TypeError("session_id must be a string")


class ReplyStore(AbstractContextManager["ReplyStore"]):
    """A SQLite-backed store that rejects replies for deleted sessions using BEGIN IMMEDIATE."""

    def __init__(self, path: str | Path, *, timeout: float = 5.0) -> None:
        """Open a database file. The SQLite lock timeout is measured in seconds."""
        if str(path) == ":memory:":
            raise ValueError(
                "In-memory databases are not supported for this reference implementation."
            )

        self.path = Path(path).expanduser().resolve()
        self._lock = RLock()
        self._conn = sqlite3.connect(self.path, timeout=timeout, check_same_thread=False)
        try:
            self._conn.execute("PRAGMA foreign_keys = ON")
            if self._conn.execute("PRAGMA foreign_keys").fetchone() != (1,):
                raise sqlite3.NotSupportedError("SQLite foreign key enforcement is required")
            self._init_schema()
        except BaseException:
            self._conn.close()
            raise

    def _init_schema(self) -> None:
        # A new reader of an existing database only needs a read transaction.
        with self._conn:
            self._conn.execute("BEGIN")
            if not self._schema_updates():
                return

        # Release the read lock before competing for the write lock. Another
        # opener may finish the migration in between, so inspect the schema again.
        with self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            for statement in self._schema_updates():
                self._conn.execute(statement)

    def _schema_updates(self) -> list[str]:
        """Return the DDL needed for a fresh database or a v0.1.0 upgrade."""
        updates: list[str] = []
        sessions = self._conn.execute("PRAGMA table_info(sessions)").fetchall()
        if not sessions:
            updates.append("""
                CREATE TABLE sessions (
                    id TEXT PRIMARY KEY,
                    deleted INTEGER NOT NULL DEFAULT 0
                )
            """)
        else:
            primary_key = {row[1].lower(): row[2] for row in sessions if row[5]}
            if primary_key.keys() != {"id"}:
                raise sqlite3.DatabaseError("Expected sessions.id as the primary key")
            if not self._session_key_accepts_text(primary_key["id"]):
                raise sqlite3.DatabaseError("Expected sessions.id to accept text session IDs")
            if "deleted" not in {row[1].lower() for row in sessions}:
                updates.append("ALTER TABLE sessions ADD COLUMN deleted INTEGER NOT NULL DEFAULT 0")

        replies = {row[1].lower() for row in self._conn.execute("PRAGMA table_info(replies)")}
        if not replies:
            updates.append("""
                CREATE TABLE replies (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    body TEXT NOT NULL,
                    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
                )
            """)
        else:
            if not {"id", "session_id"}.issubset(replies) or replies.isdisjoint(
                {"content", "body"}
            ):
                raise sqlite3.DatabaseError("Expected replies.id, session_id and body or content")
            if not self._has_reply_cascade():
                raise sqlite3.DatabaseError("Expected replies.session_id to use ON DELETE CASCADE")
            if "body" not in replies:
                updates.append("ALTER TABLE replies RENAME COLUMN content TO body")

        indexes = {row[1].lower() for row in self._conn.execute("PRAGMA index_list(replies)")}
        if "replies_session_id" not in indexes:
            updates.append("CREATE INDEX replies_session_id ON replies(session_id, id)")
        return updates

    def _session_key_accepts_text(self, declared_type: str) -> bool:
        kind = declared_type.upper()
        if kind in {"TEXT", "ANY"}:
            return True
        if kind == "INTEGER":
            # A rowid alias has no separate primary-key index and can only store integers.
            indexes = self._conn.execute("PRAGMA index_list(sessions)")
            if not any(index[3] == "pk" for index in indexes):
                return False
        # table_list and STRICT arrived together. Older engines return no rows.
        table = self._conn.execute("PRAGMA main.table_list('sessions')").fetchone()
        return table is None or not table[5]

    def _has_reply_cascade(self) -> bool:
        keys = self._conn.execute("PRAGMA foreign_key_list(replies)").fetchall()
        composite = {key_id for key_id, position, *_ in keys if position > 0}
        for key_id, _, table, source, target, _, on_delete, _ in keys:
            if (
                key_id not in composite
                and table.lower() == "sessions"
                and source.lower() == "session_id"
                and (target or "id").lower() == "id"
                and on_delete == "CASCADE"
            ):
                return True
        return False

    def open_session(self) -> str:
        """Create a new session and return its identifier."""
        session_id = f"sess-{uuid4().hex}"
        with self._lock, self._conn:
            self._conn.execute("INSERT INTO sessions (id, deleted) VALUES (?, 0)", (session_id,))
        return session_id

    @overload
    def save_reply(self, session_id: str, body: str) -> bool: ...

    @overload
    def save_reply(self, session_id: str, *, content: str) -> bool: ...

    def save_reply(
        self, session_id: str, body: object = _MISSING, *, content: object = _MISSING
    ) -> bool:
        """Store nonblank text for an active session. Accept the v0.1.0 keyword content."""
        _require_session_id(session_id)
        if content is not _MISSING:
            if body is not _MISSING:
                raise TypeError("Pass only one of body and content")
            body = content
        if body is _MISSING:
            raise TypeError("Reply text is required")
        if not isinstance(body, str) or not body.strip():
            raise ValueError("Reply must be nonempty text")

        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            active = self._conn.execute(
                "SELECT 1 FROM sessions WHERE id = ? AND deleted = 0", (session_id,)
            ).fetchone()
            if active is None:
                return False
            self._conn.execute(
                "INSERT INTO replies (session_id, body) VALUES (?, ?)",
                (session_id, body),
            )
        return True

    def delete_session(self, session_id: str) -> bool:
        """Delete an active session and its replies. Return True only on the first deletion."""
        _require_session_id(session_id)
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            removed = self._conn.execute(
                "DELETE FROM sessions WHERE id = ? AND deleted = 0", (session_id,)
            )
            if removed.rowcount == 0:
                return False
            # The foreign key removed the replies. Keep only the deletion marker.
            self._conn.execute("INSERT INTO sessions(id, deleted) VALUES (?, 1)", (session_id,))
        return True

    def replies(self, session_id: str) -> list[str]:
        """Return stored replies for a session (empty if deleted)."""
        _require_session_id(session_id)
        with self._lock:
            cursor = self._conn.execute(
                "SELECT body FROM replies WHERE session_id = ? ORDER BY id", (session_id,)
            )
            return [row[0] for row in cursor.fetchall()]

    def close(self) -> None:
        """Close the underlying connection."""
        with self._lock:
            self._conn.close()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()
