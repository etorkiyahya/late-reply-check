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


class ReplyStore(AbstractContextManager["ReplyStore"]):
    """A SQLite-backed store that rejects replies for deleted sessions using BEGIN IMMEDIATE."""

    def __init__(self, path: str | Path) -> None:
        if str(path) == ":memory:":
            raise ValueError(
                "In-memory databases are not supported for this reference implementation."
            )

        self.path = Path(path).expanduser().resolve()
        self._lock = RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        try:
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._init_schema()
        except Exception:
            self._conn.close()
            raise

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY,
                    deleted INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS replies (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    body TEXT NOT NULL,
                    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
                )
                """
            )

            # Upgrade file-backed databases created by v0.1.0 in this transaction.
            sessions = {row[1] for row in self._conn.execute("PRAGMA table_info(sessions)")}
            replies = {row[1] for row in self._conn.execute("PRAGMA table_info(replies)")}
            if "deleted" not in sessions:
                self._conn.execute(
                    "ALTER TABLE sessions ADD COLUMN deleted INTEGER NOT NULL DEFAULT 0"
                )
            if "content" in replies and "body" not in replies:
                self._conn.execute("ALTER TABLE replies RENAME COLUMN content TO body")
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS replies_session_id ON replies(session_id, id)"
            )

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
        if not isinstance(session_id, str):
            raise TypeError("session_id must be a string")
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
            cursor = self._conn.execute("SELECT deleted FROM sessions WHERE id = ?", (session_id,))
            row = cursor.fetchone()
            if row is None or row[0] == 1:
                return False  # Session deleted or never existed
            self._conn.execute(
                "INSERT INTO replies (session_id, body) VALUES (?, ?)",
                (session_id, body),
            )
        return True

    def delete_session(self, session_id: str) -> bool:
        """Delete an active session and its replies. Return True only on the first deletion."""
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
