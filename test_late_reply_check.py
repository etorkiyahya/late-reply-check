import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from late_reply_check import ReplyStore


class TestLateReplyCheck(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "test.sqlite3"
        self.store = ReplyStore(self.path)
        self.session = self.store.open_session()

    def tearDown(self) -> None:
        self.store.close()
        self.tmp.cleanup()

    def test_memory_database_rejected(self) -> None:
        with self.assertRaises(ValueError):
            ReplyStore(":memory:")

    def test_save_and_retrieve(self) -> None:
        self.assertTrue(self.store.save_reply(self.session, "hello"))
        self.assertEqual(self.store.replies(self.session), ["hello"])

    def test_reject_reply_after_deletion(self) -> None:
        self.assertTrue(self.store.delete_session(self.session))
        self.assertFalse(self.store.save_reply(self.session, "late"))
        self.assertEqual(self.store.replies(self.session), [])

    def test_repeated_and_unknown_deletion_leave_other_sessions_alone(self) -> None:
        other = self.store.open_session()
        self.assertTrue(self.store.save_reply(other, "keep"))
        self.assertTrue(self.store.delete_session(self.session))
        self.assertFalse(self.store.delete_session(self.session))
        self.assertFalse(self.store.delete_session("missing"))
        self.assertFalse(self.store.save_reply("missing", "late"))
        self.assertEqual(self.store.replies(other), ["keep"])

    def test_both_published_reply_keywords(self) -> None:
        self.assertTrue(self.store.save_reply(self.session, content="first"))
        self.assertTrue(self.store.save_reply(self.session, body="second"))
        self.assertRaises(TypeError, self.store.save_reply, self.session, "one", content="two")
        self.assertEqual(self.store.replies(self.session), ["first", "second"])

    def test_invalid_reply_leaves_history_empty(self) -> None:
        for value in ("", "  ", None, 123):
            with self.subTest(value=value):
                self.assertRaises(ValueError, self.store.save_reply, self.session, value)
        self.assertEqual(self.store.replies(self.session), [])

    def test_literal_content(self) -> None:
        content = "مرحبا \U0001f680 'quoted'; --\""
        self.assertTrue(self.store.save_reply(self.session, content))
        self.assertEqual(self.store.replies(self.session), [content])

    def test_integrity(self) -> None:
        self.store.save_reply(self.session, "old")
        self.store.delete_session(self.session)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM replies").fetchone()[0], 0)

    def test_relative_path_stays_bound(self) -> None:
        old = Path.cwd()
        try:
            os.chdir(self.path.parent)
            with ReplyStore("test.sqlite3") as store:
                os.chdir(old)
                self.assertTrue(store.save_reply(self.session, "same file"))
                self.assertEqual(self.store.replies(self.session), ["same file"])
        finally:
            os.chdir(old)

    def test_transaction_rolls_back(self) -> None:
        self.store.save_reply(self.session, "keep")
        # Fail after the cascade, while recording the deletion marker.
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""
                CREATE TRIGGER stop_marker BEFORE INSERT ON sessions WHEN NEW.deleted = 1
                BEGIN SELECT RAISE(ABORT, 'test rollback'); END
            """)
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.delete_session(self.session)
        self.assertEqual(self.store.replies(self.session), ["keep"])
        self.assertTrue(self.store.save_reply(self.session, "still active"))

    def test_stress_concurrent_writes_and_deletes(self) -> None:
        start = threading.Barrier(3, timeout=5)

        def writer() -> None:
            start.wait()
            for _ in range(50):
                self.store.save_reply(self.session, "late")

        with ThreadPoolExecutor(max_workers=2) as pool:
            writers = [pool.submit(writer) for _ in range(2)]
            start.wait()
            self.store.delete_session(self.session)
            for done in writers:
                done.result(timeout=10)
        self.assertEqual(self.store.replies(self.session), [])

    def test_persistence_after_reopen(self) -> None:
        self.store.save_reply(self.session, "hello")
        self.store.delete_session(self.session)
        self.store.close()

        with ReplyStore(self.path) as reopened:
            self.assertFalse(reopened.save_reply(self.session, "late"))
            self.assertEqual(reopened.replies(self.session), [])
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                "SELECT deleted FROM sessions WHERE id = ?", (self.session,)
            ).fetchone()
            self.assertEqual(row, (1,))

    def test_sqlite_busy_timeout(self) -> None:
        with (
            closing(sqlite3.connect(self.path)) as blocker,
            ThreadPoolExecutor(max_workers=1) as pool,
        ):
            blocker.execute("BEGIN IMMEDIATE")
            blocker.execute(
                "INSERT INTO replies(session_id, body) VALUES (?, ?)", (self.session, "slow")
            )
            attempting_write = threading.Event()

            def trace(statement: str) -> None:
                if statement == "BEGIN IMMEDIATE":
                    attempting_write.set()

            self.store._conn.set_trace_callback(trace)
            future = pool.submit(self.store.save_reply, self.session, "fast")
            try:
                self.assertTrue(attempting_write.wait(5))
                self.assertFalse(future.done())
            finally:
                blocker.commit()
            self.assertTrue(future.result(timeout=5))
        self.assertEqual(self.store.replies(self.session), ["slow", "fast"])

    def test_session_ids_are_distinct(self) -> None:
        self.assertEqual(len({self.store.open_session() for _ in range(32)}), 32)

    def test_independent_process_rejects_deleted_session(self) -> None:
        self.store.delete_session(self.session)
        worker = (
            "import sys; from late_reply_check import ReplyStore; "
            "store = ReplyStore(sys.argv[1]); "
            "print(store.save_reply(sys.argv[2], 'late')); store.close()"
        )
        result = subprocess.run(
            [sys.executable, "-c", worker, str(self.path), self.session],
            cwd=Path(__file__).resolve().parent,
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
        self.assertEqual(result.stdout.strip(), "False")
        self.assertEqual(self.store.replies(self.session), [])

    def test_two_connections_racing_leave_no_replies(self) -> None:
        with ReplyStore(self.path) as second, ThreadPoolExecutor(max_workers=1) as pool:
            barrier = threading.Barrier(2, timeout=5)

            def write() -> bool:
                barrier.wait()
                return second.save_reply(self.session, "racing")

            completed = pool.submit(write)
            barrier.wait()
            self.store.delete_session(self.session)
            completed.result(timeout=10)
            self.assertFalse(second.save_reply(self.session, "late"))
            self.assertEqual(second.replies(self.session), [])

    def test_upgrade_preserves_legacy_history(self) -> None:
        path = self.path.with_name("legacy.sqlite3")
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE sessions(id TEXT PRIMARY KEY);
                CREATE TABLE replies(id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                    content TEXT NOT NULL);
                INSERT INTO sessions VALUES ('legacy');
                INSERT INTO replies(session_id, content) VALUES ('legacy', 'original');
            """)
        with ReplyStore(path) as upgraded:
            self.assertEqual(upgraded.replies("legacy"), ["original"])
            self.assertTrue(upgraded.save_reply("legacy", "next"))
            upgraded.delete_session("legacy")
        with ReplyStore(path) as reopened:
            self.assertFalse(reopened.save_reply("legacy", "late"))
            self.assertEqual(reopened.replies("legacy"), [])


if __name__ == "__main__":
    unittest.main()
