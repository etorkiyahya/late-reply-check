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

import test_store_contract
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

    def test_nontext_session_ids_cannot_read_or_change_history(self) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO sessions(id) VALUES ('123')")
        self.assertTrue(self.store.save_reply("123", "keep"))
        for invalid in (123, b"123", None):
            with self.subTest(invalid=invalid):
                self.assertRaises(TypeError, self.store.replies, invalid)
                self.assertRaises(TypeError, self.store.delete_session, invalid)
                self.assertRaises(TypeError, self.store.save_reply, invalid, "new")
        self.assertEqual(self.store.replies("123"), ["keep"])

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

    def test_new_reader_can_open_during_a_write(self) -> None:
        for mode in ("DELETE", "WAL"):
            with self.subTest(mode=mode):
                path = self.path.with_name(f"reader-{mode}.sqlite3")
                with ReplyStore(path) as setup:
                    session = setup.open_session()
                    setup.save_reply(session, "committed")
                with closing(sqlite3.connect(path)) as writer:
                    journal = writer.execute(f"PRAGMA journal_mode = {mode}").fetchone()
                    self.assertEqual(journal, (mode.lower(),))
                    writer.execute("BEGIN IMMEDIATE")
                    writer.execute(
                        "INSERT INTO replies(session_id, body) VALUES (?, ?)", (session, "pending")
                    )
                    with ReplyStore(path, timeout=0) as reader:
                        self.assertEqual(reader.replies(session), ["committed"])
                        writer.commit()
                        self.assertEqual(reader.replies(session), ["committed", "pending"])

    def test_busy_writes_can_be_retried_on_the_same_store(self) -> None:
        with ReplyStore(self.path, timeout=0) as worker, closing(sqlite3.connect(self.path)) as db:
            db.execute("BEGIN IMMEDIATE")
            with self.assertRaises(sqlite3.OperationalError):
                worker.save_reply(self.session, "try once")
            with self.assertRaises(sqlite3.OperationalError):
                worker.delete_session(self.session)
            db.rollback()
            self.assertEqual(worker.replies(self.session), [])
            self.assertTrue(worker.save_reply(self.session, "retry"))
            self.assertEqual(worker.replies(self.session), ["retry"])
            self.assertTrue(worker.delete_session(self.session))
            self.assertFalse(worker.save_reply(self.session, "late"))

    def test_busy_commit_rolls_back_deletion_and_history_together(self) -> None:
        self.assertTrue(self.store.save_reply(self.session, "keep"))
        with ReplyStore(self.path, timeout=0) as worker, closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode = DELETE").fetchone(), ("delete",))
            db.execute("BEGIN")
            self.assertEqual(db.execute("SELECT count(*) FROM replies").fetchone(), (1,))
            # In rollback-journal mode this reader lets a writer start, but blocks its commit.
            with self.assertRaises(sqlite3.OperationalError):
                worker.delete_session(self.session)
            db.rollback()
            self.assertEqual(worker.replies(self.session), ["keep"])
            self.assertTrue(worker.save_reply(self.session, "still active"))
            self.assertTrue(worker.delete_session(self.session))
        self.assertEqual(self.store.replies(self.session), [])
        self.assertFalse(self.store.save_reply(self.session, "late"))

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

    def _make_legacy_database(self) -> Path:
        path = self.path.with_name("legacy.sqlite3")
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE sessions(id TEXT PRIMARY KEY);
                CREATE TABLE replies(id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                    content TEXT NOT NULL);
                CREATE INDEX replies_session_id ON replies(session_id, id);
                INSERT INTO sessions VALUES ('legacy');
                INSERT INTO replies(session_id, content) VALUES ('legacy', 'original');
            """)
        return path

    def test_upgrade_preserves_legacy_history(self) -> None:
        path = self._make_legacy_database()
        with ReplyStore(path) as upgraded:
            self.assertEqual(upgraded.replies("legacy"), ["original"])
            self.assertTrue(upgraded.save_reply("legacy", "next"))
            upgraded.delete_session("legacy")
        with ReplyStore(path) as reopened:
            self.assertFalse(reopened.save_reply("legacy", "late"))
            self.assertEqual(reopened.replies("legacy"), [])

    def test_two_openers_can_upgrade_one_legacy_database(self) -> None:
        path = self._make_legacy_database()
        start = threading.Barrier(2, timeout=5)

        def append_after_upgrade(body: str) -> bool:
            start.wait()
            with ReplyStore(path) as worker:
                return worker.save_reply("legacy", body)

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(append_after_upgrade, "one")
            second = pool.submit(append_after_upgrade, "two")
            self.assertTrue(first.result(timeout=10))
            self.assertTrue(second.result(timeout=10))
        with ReplyStore(path) as reopened:
            original, *added = reopened.replies("legacy")
            self.assertEqual(original, "original")
            self.assertCountEqual(added, ["one", "two"])

    def test_schema_without_cascading_deletion_is_left_untouched(self) -> None:
        path = self.path.with_name("incompatible.sqlite3")
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                CREATE TABLE sessions(id TEXT PRIMARY KEY);
                CREATE TABLE replies(id INTEGER PRIMARY KEY, session_id TEXT, content TEXT);
                INSERT INTO sessions VALUES ('existing');
                INSERT INTO replies VALUES (1, 'existing', 'keep');
            """)
            original = list(db.iterdump())
            with (
                self.assertRaisesRegex(sqlite3.DatabaseError, "ON DELETE CASCADE"),
                ReplyStore(path),
            ):
                pass
            self.assertEqual(list(db.iterdump()), original)

    def test_incompatible_session_key_is_rejected_before_upgrade(self) -> None:
        cases: list[tuple[str, int | bytes]] = [
            ("(id INTEGER PRIMARY KEY)", 9),
            ("(id INTEGER PRIMARY KEY AUTOINCREMENT, UNIQUE(id))", 9),
        ]
        if sqlite3.sqlite_version_info >= (3, 37, 0):
            cases.extend(
                [
                    ("(id INT PRIMARY KEY) STRICT", 9),
                    ("(id BLOB PRIMARY KEY) STRICT", b"stored key"),
                    ("(id INTEGER PRIMARY KEY) WITHOUT ROWID, STRICT", 9),
                ]
            )
        for index, (schema, original_id) in enumerate(cases):
            path = self.path.with_name(f"numeric-key-{index}.sqlite3")
            with self.subTest(schema=schema), closing(sqlite3.connect(path)) as db:
                with db:
                    db.execute(f"CREATE TABLE sessions {schema}")
                    db.execute("INSERT INTO sessions(id) VALUES (?)", (original_id,))
                original = list(db.iterdump())
                with (
                    self.assertRaisesRegex(sqlite3.DatabaseError, r"sessions\.id.*text"),
                    ReplyStore(path),
                ):
                    pass
                self.assertEqual(list(db.iterdump()), original)

    def test_compatible_session_keys_still_accept_generated_ids(self) -> None:
        schemas = [
            "(id INT PRIMARY KEY)",
            "(id INTEGER PRIMARY KEY DESC)",
            "(id INTEGER PRIMARY KEY) WITHOUT ROWID",
        ]
        if sqlite3.sqlite_version_info >= (3, 37, 0):
            schemas.extend(["(id TEXT PRIMARY KEY) STRICT", "(id ANY PRIMARY KEY) STRICT"])
        for index, schema in enumerate(schemas):
            path = self.path.with_name(f"compatible-key-{index}.sqlite3")
            with self.subTest(schema=schema), closing(sqlite3.connect(path)) as db:
                with db:
                    db.execute(f"CREATE TABLE sessions {schema}")
                    db.execute("INSERT INTO sessions(id) VALUES ('older-chat')")
                with ReplyStore(path) as store:
                    session = store.open_session()
                    self.assertTrue(store.save_reply("older-chat", "keep"))
                    self.assertTrue(store.save_reply(session, "new"))
                    self.assertTrue(store.delete_session(session))
                    self.assertFalse(store.save_reply(session, "late"))
                    self.assertEqual(store.replies("older-chat"), ["keep"])

    def test_failed_upgrade_rolls_back_and_can_be_retried(self) -> None:
        path = self._make_legacy_database()
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                DROP INDEX replies_session_id;
                CREATE TABLE other(id INTEGER);
                CREATE INDEX replies_session_id ON other(id);
            """)
            original = list(db.iterdump())
            with self.assertRaises(sqlite3.OperationalError), ReplyStore(path):
                pass
            self.assertEqual(list(db.iterdump()), original)
            db.execute("DROP INDEX replies_session_id")
        with ReplyStore(path) as upgraded:
            self.assertEqual(upgraded.replies("legacy"), ["original"])
            self.assertTrue(upgraded.delete_session("legacy"))
            self.assertEqual(upgraded.replies("legacy"), [])


class TestCustomAdapter(unittest.TestCase):
    def test_contract_uses_supplied_factory_through_reopen(self) -> None:
        opened: list[Path] = []

        def open_app_store(path: Path) -> ReplyStore:
            opened.append(path)
            return ReplyStore(path)

        class AppContract(test_store_contract.TestStoreContract):
            open_store = staticmethod(open_app_store)

        AppContract("test_worker_finishing_after_deletion").debug()
        self.assertEqual(len(opened), 3)
        self.assertEqual(len(set(opened)), 1)
        self.assertFalse(opened[0].exists())


class TestReadmeDemo(unittest.TestCase):
    def test_demo_reproduces_the_documented_results(self) -> None:
        root = Path(__file__).resolve().parent
        readme = (root / "README.md").read_text(encoding="utf-8")
        table = next(block for block in readme.split("\n\n") if block.startswith("| Observation |"))
        with tempfile.TemporaryDirectory() as directory:
            run = subprocess.run(
                [sys.executable, "-E", "-S", "-B", str(root / "deletion_demo.py")],
                cwd=directory,
                capture_output=True,
                check=True,
                text=True,
                timeout=30,
            )
        self.assertMultiLineEqual(run.stdout.rstrip("\n"), table)


if __name__ == "__main__":
    unittest.main()
