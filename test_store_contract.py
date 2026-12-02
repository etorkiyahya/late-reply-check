"""A portable deletion check. Adapt the open_store import to test another backend."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from late_reply_check import ReplyStore as open_store


class TestStoreContract(unittest.TestCase):
    def test_worker_finishing_after_deletion(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "conversations.sqlite3"
            with open_store(path) as app, open_store(path) as worker:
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

            with open_store(path) as restarted:
                self.assertEqual(restarted.replies(session), [])
                self.assertIs(restarted.save_reply(session, "retried completion"), False)
                self.assertEqual(restarted.replies(session), [])
                self.assertEqual(restarted.replies(other_session), ["keep this", "still active"])


if __name__ == "__main__":
    unittest.main()
