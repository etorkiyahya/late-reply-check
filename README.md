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

With Python 3.10 or later, run this from the repository directory to install the
module in your current Python environment.

```bash
python -m pip install .
```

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

GitHub Actions runs the suite on Linux with Python 3.10 through 3.14 and on
Windows and macOS with Python 3.14. A separate step installs the wheel into an
empty environment and runs the portable deletion test outside the checkout.
[Current test runs](https://github.com/etorkiyahya/late-reply-check/actions/workflows/tests.yml)
and the [v0.2.0 test run](https://github.com/etorkiyahya/late-reply-check/actions/runs/46873326733)
show the result for each version.

The test suite covers concurrent writes and deletion, independent processes, transaction rollback, foreign-key integrity, session isolation, Unicode handling, and persistence after reopening the database.

## Scope and limitations

This is an experimental reference implementation, not a production-ready security library.

Applications must implement authentication, authorization, cancellation, cache invalidation, and retention policies separately.

Session identifiers are not authentication credentials.

Logical deletion does not guarantee physical erasure from database pages, logs, replicas, or backups.

All writers must follow the same transactional rules. Each process opens its own handle.

Distributed database behavior is outside the current scope.

## Project status

The latest tagged pre-release is [v0.2.0](https://github.com/etorkiyahya/late-reply-check/releases/tag/v0.2.0).
Changes on the main branch are recorded in the [changelog](CHANGELOG.md).

External adoption and production deployment have not yet been established.

## Contributions

Reproducible bug reports, regression tests, and technical feedback are welcome.

See CONTRIBUTING.md and SECURITY.md.

## License

MIT License. See LICENSE.
