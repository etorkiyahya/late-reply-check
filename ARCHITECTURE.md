# Architecture

## The race condition

A background worker generates a reply. Meanwhile, the user deletes the session.
Without transactional ordering, the reply write can commit **after** the delete,
resurrecting the session's replies.

## Why `BEGIN IMMEDIATE`

SQLite's default `DEFERRED` transactions acquire a write lock only at the first
write statement. Two concurrent connections can both read the session as "alive"
before either writes. `BEGIN IMMEDIATE` acquires the write lock **at transaction
start**, serializing the check-and-write sequence.

## Ordering guarantees

1. If `delete_session` commits first, any later `save_reply` sees `deleted = 1`
   and returns `False`.
2. If `save_reply` commits first, `delete_session` cascades and removes it via
   `ON DELETE CASCADE`.

Deleting a session removes its replies and records a deletion marker in the same
transaction. A failure to record the marker or commit the transaction rolls back
both changes. The caller can retry a busy operation after the lock is released.

## Opening and upgrading a database

Each new handle checks the schema in a short read transaction. An up-to-date
database can therefore be opened for reading while another connection holds a
reserved write lock. SQLite may still block readers during an exclusive lock.

When setup or migration is needed, the handle ends the read transaction,
acquires a write lock with `BEGIN IMMEDIATE`, and checks the schema again.
Another opener may have completed the upgrade in the meantime. The v0.1.0
upgrade adds the session deletion flag and renames `replies.content` to `body`.
An existing replies table must have a foreign key from `replies.session_id` to
`sessions.id` with `ON DELETE CASCADE`, which the deletion operation relies on.

## Scope

This is a reference implementation, not a distributed lock. SQLite serializes
writes per database file; applications with multiple databases must coordinate
externally.
