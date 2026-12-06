"""Check deletion and late replies against a chat-history store."""

import argparse
import sys
import unittest
from collections.abc import Callable
from contextlib import AbstractContextManager
from importlib import import_module
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Protocol, cast


class HistoryStore(Protocol):
    """Operations exercised by the deletion check."""

    def open_session(self) -> str: ...
    def save_reply(self, session_id: str, text: str, /) -> bool: ...
    def delete_session(self, session_id: str, /) -> object: ...
    def replies(self, session_id: str, /) -> list[str]: ...


def open_store(path: Path) -> AbstractContextManager[HistoryStore]:
    from late_reply_check import ReplyStore

    return ReplyStore(path)


def _load_factory(spec: str) -> Callable[[Path], AbstractContextManager[HistoryStore]]:
    module_name, _, name = spec.partition(":")
    if not name.isidentifier() or not all(part.isidentifier() for part in module_name.split(".")):
        raise argparse.ArgumentTypeError(
            "expected MODULE:NAME, for example history:open_test_store"
        )
    try:
        module = import_module(module_name)
    except ImportError as exc:
        raise argparse.ArgumentTypeError(f"could not import {module_name}: {exc}") from exc
    factory = getattr(module, name, None)
    if not callable(factory):
        raise argparse.ArgumentTypeError(f"{spec} must name a callable store factory")
    return cast(Callable[[Path], AbstractContextManager[HistoryStore]], factory)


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
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="Use -v for individual results. See python -m unittest -h for other test options.",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--factory",
        metavar="MODULE:NAME",
        help="Application callable that opens the temporary database at the supplied path.",
    )
    options, test_args = parser.parse_known_args()
    if options.factory is not None:
        try:
            application_factory = _load_factory(options.factory)
        except argparse.ArgumentTypeError as exc:
            parser.error(f"--factory: {exc}")
        TestStoreContract.open_store = staticmethod(lambda path: application_factory(path))
        print(f"Testing store factory {options.factory}", file=sys.stderr)
    elif find_spec("late_reply_check") is None:
        parser.error("Pass --factory MODULE:NAME for your store, or install the reference wheel.")
    else:
        print("Testing the bundled SQLite reference store", file=sys.stderr)
    unittest.main(argv=[sys.argv[0], *test_args])
