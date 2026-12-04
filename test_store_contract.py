"""A portable deletion check. Override TestStoreContract.open_store to test your backend."""

import unittest
from contextlib import AbstractContextManager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Protocol


class HistoryStore(Protocol):
    """Operations exercised by the deletion check."""

    def open_session(self) -> str: ...
    def save_reply(self, session_id: str, text: str, /) -> bool: ...
    def delete_session(self, session_id: str, /) -> object: ...
    def replies(self, session_id: str, /) -> list[str]: ...


def open_store(path: Path) -> AbstractContextManager[HistoryStore]:
    from late_reply_check import ReplyStore

    return ReplyStore(path)


class TestStoreContract(unittest.TestCase):
    open_store = staticmethod(open_store)

    def test_worker_finishing_after_deletion(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "conversations.sqlite3"
            with self.open_store(path) as app, self.open_store(path) as worker:
                session = app.open_session()
                other_session = app.open_session()
                self.assertIs(app.save_reply(session, "first reply"), True)
                self.assertIs(app.save_reply(other_session, "keep this"), True)

                # The worker reads the history before it starts generating a reply.
                self.assertEqual(worker.replies(session), ["first reply"])
                app.delete_session(session)
                self.assertEqual(app.replies(session), [])

                # Deliver the result on the same worker handle after deletion commits.
                self.assertIs(
                    worker.save_reply(session, "late completion"),
                    False,
                    "save_reply must reject a completion after deletion",
                )
                self.assertEqual(app.replies(session), [])
                self.assertIs(worker.save_reply(other_session, "still active"), True)

            with self.open_store(path) as restarted:
                self.assertEqual(restarted.replies(session), [])
                self.assertIs(restarted.save_reply(session, "retried completion"), False)
                self.assertEqual(restarted.replies(session), [])
                self.assertEqual(restarted.replies(other_session), ["keep this", "still active"])

    def test_new_conversation_after_deletion_keeps_its_own_history(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "conversations.sqlite3"
            with self.open_store(path) as app, self.open_store(path) as worker:
                old = app.open_session()
                self.assertIs(app.save_reply(old, "old conversation"), True)
                self.assertEqual(worker.replies(old), ["old conversation"])
                app.delete_session(old)

                # Creating the next chat after deleting the newest one can expose ID reuse.
                new = app.open_session()
                self.assertNotEqual(
                    new, old, "A new conversation reused the deleted conversation's handle"
                )
                self.assertEqual(app.replies(new), [])
                self.assertIs(app.save_reply(new, "new conversation"), True)
                self.assertIs(worker.save_reply(old, "late completion"), False)
                self.assertEqual(app.replies(new), ["new conversation"])

            with self.open_store(path) as restarted:
                self.assertIs(restarted.save_reply(old, "retried completion"), False)
                self.assertEqual(restarted.replies(old), [])
                self.assertEqual(restarted.replies(new), ["new conversation"])


if __name__ == "__main__":
    unittest.main()
