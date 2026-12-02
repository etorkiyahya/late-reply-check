# late-reply-check

[![Tests](https://github.com/etorkiyahya/late-reply-check/actions/workflows/tests.yml/badge.svg)](https://github.com/etorkiyahya/late-reply-check/actions)
![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)
![Python](https://img.shields.io/badge/Python-3.10--3.14-blue.svg)

A dependency-free Python and SQLite reference implementation for preventing delayed AI replies from restoring deleted conversation data.

## The problem

When a user deletes a conversation while a background worker is still generating a response, an unsafe persistence operation can restore unwanted data.

This project demonstrates a transactional approach to preventing that behavior.

## Features

- Transactional session validation.
- Rejection of delayed replies after session deletion.
- Atomic cascading deletion.
- Concurrent write and delete protection.
- Session isolation.
- Persistent SQLite storage.
- Unicode support.
- No external dependencies.

## How it works

Both reply persistence and session deletion use SQLite write transactions with BEGIN IMMEDIATE.

If deletion commits first, subsequent replies are rejected.

If saving commits first, deletion removes the saved replies through foreign-key cascading.

## Usage

Requires Python 3.10 or later.

```python
from late_reply_check import ReplyStore

store = ReplyStore("demo.sqlite3")

session = store.open_session()

assert store.save_reply(session, "First reply")

store.delete_session(session)

assert not store.save_reply(session, "Delayed reply")
assert store.replies(session) == []
```

## Testing

### Try the deletion check in your application

From the root of this checkout, run the following command with Python 3.10 or later.

```bash
python -m unittest -v test_store_contract
```

The worker reads a conversation, the user deletes it, and the worker finishes its
reply on its original connection. The check expects the write and a later retry
after reopening the database to be rejected. A second conversation must still
accept replies and keep its history. The check uses a fresh temporary database
and fixes the order of the operations, so it needs no API key or timing delays.

To run it against your own storage code, copy
[`test_store_contract.py`](test_store_contract.py) into your test suite and replace
its `open_store` import with your own factory. Each call to `open_store(path)`
should open an independent context-managed handle to the same test database.
The adapter needs four methods. `open_session()` returns a new ID,
`save_reply(id, text)` returns a boolean, `delete_session(id)` commits the deletion,
and `replies(id)` returns the stored texts in order.

If you try it in another application, you can [share the result in an issue](https://github.com/etorkiyahya/late-reply-check/issues/new).
Include the storage adapter, the command you ran, and what you observed. A link to
a public integration is welcome. Use synthetic messages for examples.

### Run the full suite

```bash
python -m unittest discover -v
```

GitHub Actions runs the suite on Python 3.10 through 3.14.
[Current test runs](https://github.com/etorkiyahya/late-reply-check/actions/workflows/tests.yml)
and the [v0.2.0 test run](https://github.com/etorkiyahya/late-reply-check/actions/runs/46873326733)
show the result for each version.

The test suite covers concurrent writes and deletion, independent processes, transaction rollback, foreign-key integrity, session isolation, Unicode handling, and persistence after reopening the database.

## Scope and limitations

This is an experimental reference implementation, not a production-ready security library.

Applications must implement authentication, authorization, cancellation, cache invalidation, and retention policies separately.

Session identifiers are not authentication credentials.

Logical deletion does not guarantee physical erasure from database pages, logs, replicas, or backups.

All writers must follow the same transactional rules. SQLite write contention may raise OperationalError. Callers must handle these errors appropriately.

Distributed database behavior is outside the current scope.

## Project status

Initial public implementation with automated regression testing.

External adoption and production deployment have not yet been established.

## Contributions

Reproducible bug reports, regression tests, and technical feedback are welcome.

See CONTRIBUTING.md and SECURITY.md.

## License

MIT License. See LICENSE.
## Integration example (FastAPI-like)

```python
from late_reply_check import ReplyStore

store = ReplyStore("app.sqlite3")

def handle_delete(session_id: str) -> None:
    store.delete_session(session_id)

def background_worker(session_id: str, reply: str) -> None:
    if not store.save_reply(session_id, reply):
        # Session was deleted; drop the reply silently.
        return
```
