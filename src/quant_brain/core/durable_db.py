"""Durable storage for user decisions (rule sets and workflows).

With QUANT_RULES_DATABASE_URL set, rule sets, drafts, workflows and workflow
runs are kept in PostgreSQL so they survive restarts of hosts without a
persistent disk. Without it they stay in
the local SQLite research database. Financial facts and filings always stay in
SQLite: they are re-importable evidence, while rules are the user's own choices.

This is deliberately a separate setting from DATABASE_URL, which already means
"PostgreSQL for alerts and telemetry"; reusing it would silently hide rules an
existing installation keeps in SQLite. Switching storage does not copy data.

Both backends expose the same tiny interface: execute(sql, params) with "?"
placeholders, rows readable by column name, and begin_exclusive(owner) to
serialize one owner's writes.
"""
from __future__ import annotations

import os
import threading
from contextlib import contextmanager

ENV = "QUANT_RULES_DATABASE_URL"
_SCHEMA_READY: set[tuple[str, str]] = set()
_SCHEMA_LOCK = threading.Lock()


def _dsn() -> str:
    return os.getenv(ENV, "").strip()


def backend() -> str:
    return "postgres" if _dsn() else "local_file"


class _Postgres:
    kind = "postgres"

    def __init__(self, connection, dsn):
        self.connection, self.dsn = connection, dsn
        self.cursor = connection.cursor()

    def execute(self, sql, params=()):
        self.cursor.execute(sql.replace("?", "%s"), tuple(params))
        return self.cursor

    def begin_exclusive(self, owner):
        # One transaction per call; this lock serializes an owner's writes.
        self.cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ("quant-brain:" + owner,))


class _SQLite:
    kind = "local_file"

    def __init__(self, connection):
        self.connection = connection

    def execute(self, sql, params=()):
        return self.connection.execute(sql, tuple(params))

    def begin_exclusive(self, owner):
        self.connection.execute("BEGIN IMMEDIATE")


def ensure_schema(db, key, create):
    """Create tables once. On PostgreSQL concurrent first calls are serialized,
    because simultaneous CREATE TABLE IF NOT EXISTS can fail with a unique violation."""
    if db.kind != "postgres":
        create(db)  # SQLite DDL is cheap and per-file
        return
    marker = (db.dsn, key)
    if marker in _SCHEMA_READY:
        return
    with _SCHEMA_LOCK:
        db.execute("SELECT pg_advisory_xact_lock(hashtext(?))", ("quant-brain:schema",))
        create(db)
        db.connection.commit()
        _SCHEMA_READY.add(marker)


@contextmanager
def connect(sqlite_path):
    """Yield a connection to the configured durable store; commit on success."""
    dsn = _dsn()
    if dsn:
        import psycopg2
        from psycopg2.extras import RealDictCursor
        from quant_brain.core.telemetry import _normalize_dsn
        try:
            connection = psycopg2.connect(_normalize_dsn(dsn), connect_timeout=10, cursor_factory=RealDictCursor)
        except psycopg2.Error:
            # psycopg2 can echo the whole connection string, password included; never pass it on.
            raise OSError(f"cannot connect to the rules database; check {ENV}") from None
        try:
            yield _Postgres(connection, dsn)
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
    else:
        from quant_brain.core.fact_store import FactStore
        with FactStore(sqlite_path)._connection() as connection:
            yield _SQLite(connection)
