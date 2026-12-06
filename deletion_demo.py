"""Replay both orders of a chat deletion and a worker write in temporary SQLite files."""

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from late_reply_check import ReplyStore


@dataclass(frozen=True)
class Result:
    worker_saved: bool
    retry_saved: bool
    deleted_rows: int
    other_rows: int


def replay(*, delete_first: bool) -> Result:
    with TemporaryDirectory() as directory:
        path = Path(directory) / "chats.sqlite3"
        with ReplyStore(path) as app, ReplyStore(path) as worker:
            chat = app.open_session()
            other = app.open_session()
            app.save_reply(chat, "First message")
            app.save_reply(other, "Keep this message")
            pending = "Reply to " + worker.replies(chat)[0]

            if delete_first:
                app.delete_session(chat)
                saved = worker.save_reply(chat, pending)
            else:
                saved = worker.save_reply(chat, pending)
                app.delete_session(chat)

        with ReplyStore(path) as restarted:
            retried = restarted.save_reply(chat, pending)

        # Inspect the rows independently of the store's history-reading method.
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as reader:
            counts: dict[str, int] = dict(
                reader.execute("SELECT session_id, COUNT(*) FROM replies GROUP BY session_id")
            )
        return Result(saved, retried, counts.get(chat, 0), counts.get(other, 0))


def print_results() -> None:
    deletion = replay(delete_first=True)
    reply = replay(delete_first=False)

    def outcome(saved: bool) -> str:
        return "Saved" if saved else "Rejected"

    print("| Observation | Delete first | Reply first |")
    print("| --- | --- | --- |")
    print(f"| Worker's reply | {outcome(deletion.worker_saved)} | {outcome(reply.worker_saved)} |")
    print(
        f"| Retry after reopening | {outcome(deletion.retry_saved)} | {outcome(reply.retry_saved)} |"
    )
    print(f"| Stored replies in deleted chat | {deletion.deleted_rows} | {reply.deleted_rows} |")
    print(f"| Stored replies in other chat | {deletion.other_rows} | {reply.other_rows} |")


if __name__ == "__main__":
    print_results()
