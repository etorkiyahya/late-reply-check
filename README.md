# late-reply-check

**Someone deletes a chat while an AI reply is still generating. Can the worker bring it back?**

Run the same two deletion tests against your own Python chat-history store
or the included SQLite reference. Both tests retry an old reply after reopening
the database. One also checks whether the reply can land in a newly created chat.

[Run the SQLite demo in your browser](https://etorkiyahya.github.io/late-reply-check/) ·
[Test your own store](#try-the-deletion-check-in-your-application) ·
[Try the FastAPI endpoint](#try-the-fastapi-example)

[![Tests](https://github.com/etorkiyahya/late-reply-check/actions/workflows/tests.yml/badge.svg)](https://github.com/etorkiyahya/late-reply-check/actions)
![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)
![Python](https://img.shields.io/badge/Python-3.10--3.14-blue.svg)

## What SQLite stored

Open the [browser demo](https://etorkiyahya.github.io/late-reply-check/) and
choose **Delete the chat first** or **Save the reply first**. It runs the same
Python code as the command below, on two temporary chats in your browser.
The first run downloads Python and SQLite. English and Moroccan Arabic are available.

The app and worker open separate connections to a temporary database. The
worker reads a message, then the demo runs each possible commit order. After
both connections close, a new worker retries the reply. A separate read-only
SQLite connection counts the rows that remain.

| Observation | Delete first | Reply first |
| --- | --- | --- |
| Worker's reply | Rejected | Saved |
| Retry after reopening | Rejected | Rejected |
| Stored replies in deleted chat | 0 | 0 |
| Stored replies in other chat | 1 | 1 |

To reproduce the table, run this command from the project directory with Python
3.10 or later. You can use a checkout or extract the
[source ZIP](https://github.com/etorkiyahya/late-reply-check/archive/refs/heads/main.zip).
The [demo](deletion_demo.py) uses the standard library and synthetic messages.

```bash
python deletion_demo.py
```

## How it works

Both reply persistence and session deletion use SQLite write transactions with `BEGIN IMMEDIATE`.

If deletion commits first, subsequent replies are rejected.

If saving commits first, deletion removes the saved replies through foreign-key cascading.

## Usage

With Python 3.10 or later, download the wheel from the
[GitHub release](https://github.com/etorkiyahya/late-reply-check/releases/tag/v0.3.0rc4).
Run these commands from the download directory to install it and check the
bundled SQLite store.

```bash
python -m pip install ./late_reply_check-0.3.0rc4-py3-none-any.whl
python -m unittest -v late_reply_contract
```

To install from a source checkout, run `python -m pip install .` in its root.

The application and its background worker can open separate handles to the same file.

```python
from late_reply_check import ReplyStore

with ReplyStore("demo.sqlite3") as app, ReplyStore("demo.sqlite3") as worker:
    session = app.open_session()
    assert worker.save_reply(session, "First reply")
    assert app.delete_session(session)
    assert worker.save_reply(session, "Delayed reply") is False
    assert app.replies(session) == []
```

Pass the string returned by `open_session()` to all three operations. A non-string
ID raises `TypeError`. With a deleted or unknown ID, `save_reply` and
`delete_session` return `False`, and `replies` returns an empty list.

### When another connection is writing

A newly opened handle can read committed replies while another connection holds
a reserved write lock on an up-to-date database. The default SQLite lock timeout
is five seconds. Use `ReplyStore(path, timeout=0)` to report lock contention
immediately. A busy save or delete raises `sqlite3.OperationalError`. After the
lock is released, you can retry that operation on the same handle. Retrying a
save still checks whether the session is active.

### Upgrading a v0.1.0 database

Stop workers running the old version, back up the database and open the same path
with the new version. The first opener upgrades the schema in one transaction.
Session IDs and saved replies keep their values. An interrupted or failed upgrade
rolls back, so the original database can be opened again after the cause is resolved.
If SQLite requires integers in an existing `sessions.id` column, opening the
store raises `sqlite3.DatabaseError` before making schema changes. To test a
different application's store, use its own factory with the
[portable deletion check](#try-the-deletion-check-in-your-application).

## Testing

### Try the FastAPI example

Download [fastapi_chat.py](examples/fastapi_chat.py) and run it with
[uv](https://docs.astral.sh/uv/). The script installs its dependencies in an
isolated environment and uses the published SQLite package.

```bash
uv run fastapi_chat.py -v
```

Two tests send HTTP requests to a FastAPI app in the same process, using a
temporary database. In the first, the app pauses reply generation while a
second request deletes the chat. The late request returns `404` and the other
chat still accepts replies. In the second, a reply returns `201` before the
delete arrives. Both checks reopen the database to verify the stored history.

To run the example from a source checkout, follow the [test instructions below](#run-the-full-suite).

### Try the deletion check in your application

If your app already has a function that opens a test store, you can run both
checks from the app's root. Download
[`late_reply_contract.py`](https://github.com/etorkiyahya/late-reply-check/releases/download/v0.3.0rc4/late_reply_contract.py)
into that directory, or install the wheel above. The single file uses the Python standard library.

```bash
python -m late_reply_contract --factory my_application.history:open_test_store -v
```

Replace `my_application.history:open_test_store` with your module and function.
The function receives a fresh temporary database path. Each call must open an
independent, context-managed handle to that path. The test creates and deletes
synthetic conversations, so point your adapter at the supplied path.
`open_session()` returns a new string ID, `save_reply(id, text)` returns a
boolean, `delete_session(id)` commits the deletion, and `replies(id)` returns
the stored texts in order.

The command prints the selected factory. Both tests passing gives exit code
`0`. A failing check or an error while running the store gives `1`. An invalid
factory name or an import failure reported by the argument parser gives `2`.

The worker reads a conversation, the user deletes it, and the worker finishes its
reply on its original connection. The check expects the write and a later retry
after reopening the database to be rejected. A second conversation must still
accept replies and keep its history. A second test deletes the most recently
created conversation and then opens a new one. It checks that the two handles
are distinct and that the new history contains only its own reply, even after
the old worker retries. Both tests use a fresh temporary database and fix the
order of operations, so they need no API key or timing delays.

To keep both checks in your application's regular `unittest` suite, use
`test_chat_history.py` from the
[standalone kit](https://github.com/etorkiyahya/late-reply-check/releases/download/v0.3.0rc4/chat-history-check-0.3.0rc4.zip)
or save this example under that name.

```python
import late_reply_contract
from my_application.history import open_test_store


class TestChatHistory(late_reply_contract.TestStoreContract):
    open_store = staticmethod(open_test_store)
```

Change the example import and run `python -m unittest -v test_chat_history`.
From this repository's checkout, `python -m unittest -v test_store_contract`
runs both scenarios against the reference store.

#### Connecting a store with integer conversation IDs

Suppose your app's `create_chat()` returns an integer, `append_reply()` returns
the number of replies inserted (zero or one), and `reply_texts()` returns stored
texts oldest first. Put this example in `history_adapter.py` next to the test.
Replace the import and method names with those from your application. Converting
an integer to a string preserves the underlying ID. If your store recycles
that number, expose a persistent conversation ID or include a generation in the
handle and check it when writing. SQLite describes when it can
[reuse a deleted row ID](https://www.sqlite.org/autoinc.html).

```python
from contextlib import contextmanager

from my_application.history import open_history


class ChatHistoryAdapter:
    def __init__(self, history):
        self.history = history

    def open_session(self):
        return str(self.history.create_chat())

    def save_reply(self, chat_id, text):
        return self.history.append_reply(int(chat_id), text) == 1

    def delete_session(self, chat_id):
        self.history.delete_chat(int(chat_id))

    def replies(self, chat_id):
        return list(self.history.reply_texts(int(chat_id)))


@contextmanager
def open_test_store(path):
    with open_history(path) as history:
        yield ChatHistoryAdapter(history)
```

Run `python -m late_reply_contract --factory history_adapter:open_test_store -v`
from the directory containing the adapter. The test
opens two handles to the same file, closes them, and opens a third. Have
`open_history(path)` use the supplied test path each time. The adapter should
call the same write and delete operations as your app and let unexpected errors
reach the test. A pre-check that skips the write would hide how a late reply is
actually handled.

You can [report a result or a setup problem](https://github.com/etorkiyahya/late-reply-check/issues/new?template=integration-result.yml).
Tell us which store you tried and what the check observed, even if you got stuck
before the first write.

### Run the full suite

From the repository root, run the storage and portable deletion tests with the
Python standard library.

```bash
python -m unittest discover -v
```

Then run the two HTTP tests against the local FastAPI example. Install its
dependencies in your virtual environment.

```bash
python -m pip install "fastapi>=0.115,<1" "httpx>=0.28,<1"
python -m unittest -v examples.fastapi_chat
```

GitHub Actions runs the suite on Linux with Python 3.10 through 3.14 and on
Windows and macOS with Python 3.14. A separate step installs the wheel into an
empty environment and runs the portable deletion tests outside the checkout.
[View test results by platform and Python version](https://github.com/etorkiyahya/late-reply-check/actions/workflows/tests.yml).

The test suite covers concurrent writes and deletion, independent processes, transaction rollback, foreign-key integrity, session isolation, Unicode handling, and persistence after reopening the database.

## Scope and limitations

This is an experimental reference implementation, not a production-ready security library.

Applications must implement authentication, authorization, cancellation, cache invalidation, and retention policies separately.

Session identifiers are not authentication credentials.

Logical deletion does not guarantee physical erasure from database pages, logs, replicas, or backups.

All writers must follow the same transactional rules. Each process opens its own handle.

Distributed database behavior is outside the current scope.

## Project status

Release notes and packaged downloads are available on the
[releases page](https://github.com/etorkiyahya/late-reply-check/releases).
The [changelog](CHANGELOG.md) records changes between versions.

External adoption and production deployment have not yet been established.

## Contributions

Reproducible bug reports, regression tests, and technical feedback are welcome.

See CONTRIBUTING.md and SECURITY.md.

## License

MIT License. See LICENSE.
