# Changelog

## 0.3.0rc4 - 2026-12-06

- Run both portable deletion checks against an application's store with
  `python -m late_reply_contract --factory module:open_test_store -v`. The
  command works from the installed wheel or a single Python file in the release.
  It prints the chosen factory and reports setup errors separately from test failures.

## 0.3.0rc3 - 2026-12-05

- Opening an existing database checks whether SQLite allows text IDs in the
  session primary key before changing the schema. Integer rowid aliases and
  incompatible `STRICT` key types now raise `sqlite3.DatabaseError` at open.

## 0.3.0rc2 - 2026-12-05

- The portable test kit now opens a new conversation after deleting the most
  recent one. It verifies that the new handle is distinct and that a late reply
  or a retry after reopening the store cannot appear in the new history.
- The in-process FastAPI example disables its optional OpenTelemetry log hook.
  Its HTTP tests now run with FastAPI 0.165.1 and OpenTelemetry API 1.46.0.

## 0.3.0rc1 - 2026-12-03

- Opening an up-to-date database uses a read transaction. A new reader can
  inspect committed replies while another connection holds a reserved write lock.
- `ReplyStore(path, timeout=...)` accepts a SQLite lock timeout in seconds.
- Reading, saving and deleting consistently reject non-string session IDs.
- Opening a database checks the foreign key used to delete replies. Concurrent
  openers recheck the migration after acquiring the write lock.
- Added regression coverage for contention, migration rollback and a portable
  deletion check that can run against another application's store.
- The wheel now includes `late_reply_contract.TestStoreContract`. An application
  can supply its own store factory and run the same check in its test suite.
  The standalone check imports the reference implementation only when used.
- CI also runs on Windows and macOS, checks types in the tests, and exercises an
  installed wheel from outside the source checkout.

## 0.2.0 - 2026-12-02

### Added

- `pyproject.toml` for `pip install -e .` support.
- `ARCHITECTURE.md` explaining `BEGIN IMMEDIATE` guarantees.
- `ReplyStore` context manager (`__enter__` / `__exit__`).
- Explicit `session_id` type validation when saving a reply.
- Stress, persistence, and `SQLITE_BUSY` regression tests.
- `ruff` and `mypy` checks in CI.

## 0.1.0 - 2026-11-27

### Added

- Transactional validation of active sessions.
- Protection against delayed replies after deletion.
- Atomic cascading deletion.
- Concurrent write and delete regression tests.
- Independent process testing.
- Transaction rollback and data integrity checks.
- Unicode support.
- GitHub Actions automated testing.
- MIT license and contribution guidelines.

### Verified

- 16 regression tests passed on each Python version.
- Python 3.10, 3.11, 3.12, 3.13 and 3.14.
- 80 successful test executions in total.

### Limitations

- Experimental SQLite reference implementation.
- No verified external adoption yet.
- Not a production-ready security library.
