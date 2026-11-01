"""Durable, owner-scoped storage for source snapshots, facts and calculations (SQLite).

Mirrors core/research_store.py: same database file resolution, a connection per operation,
WAL, BEGIN IMMEDIATE for writes, private file mode. No filesystem activity occurs on import
or construction; the database is created on first write. Facts, snapshots and calculations
are immutable: re-adding identical content is a no-op, different content under an existing
id is refused (revisions need a new id). Reads validate through the pydantic models, and a
corrupted row raises FactStoreError instead of returning partial data.
"""
from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from quant_brain.core.financial_facts import Calculation, FinancialFact, SourceSnapshot


class FactStoreError(RuntimeError):
    """A stored row is unreadable or inconsistent; nothing partial is returned."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class FactStore:
    MAX_FACTS = 5000  # per owner
    MAX_CALCULATIONS = 5000  # per owner
    MAX_SNAPSHOTS = 5000  # per owner
    MAX_PAYLOAD_BYTES = 64 * 1024
    MAX_STRING = 2000  # any string field inside a payload
    MAX_KEY = 200  # owner, job_id, ids, entity_id, metric

    def __init__(self, path: str | Path | None = None):
        # Same resolution and default as ResearchStore.
        self.path = Path(path or os.environ.get(
            "QUANT_RESEARCH_DB", "~/.local/share/quant-brain/research.sqlite3"
        )).expanduser()

    @contextmanager
    def _connection(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(descriptor)
        connection = sqlite3.connect(str(self.path), timeout=30)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA busy_timeout=30000")
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS fact_snapshots (
                    owner TEXT NOT NULL, id TEXT NOT NULL, job_id TEXT,
                    payload JSON NOT NULL, created TEXT NOT NULL,
                    PRIMARY KEY (owner, id)
                );
                CREATE TABLE IF NOT EXISTS facts (
                    owner TEXT NOT NULL, id TEXT NOT NULL, job_id TEXT,
                    entity_id TEXT NOT NULL, metric TEXT NOT NULL,
                    payload JSON NOT NULL, created TEXT NOT NULL,
                    PRIMARY KEY (owner, id)
                );
                CREATE TABLE IF NOT EXISTS fact_calculations (
                    owner TEXT NOT NULL, id TEXT NOT NULL, job_id TEXT,
                    payload JSON NOT NULL, created TEXT NOT NULL,
                    PRIMARY KEY (owner, id)
                );
                CREATE TABLE IF NOT EXISTS fact_job_links (
                    owner TEXT NOT NULL, job_id TEXT NOT NULL,
                    kind TEXT NOT NULL CHECK (kind IN ('snapshot', 'fact', 'calculation')),
                    id TEXT NOT NULL,
                    PRIMARY KEY (owner, job_id, kind, id)
                );
                CREATE TABLE IF NOT EXISTS facts_quarantine (
                    owner TEXT NOT NULL, id TEXT NOT NULL, payload JSON NOT NULL,
                    reason TEXT NOT NULL, quarantined TEXT NOT NULL,
                    PRIMARY KEY (owner, id)
                );
                CREATE INDEX IF NOT EXISTS fact_snapshots_job ON fact_snapshots(owner, job_id);
                CREATE INDEX IF NOT EXISTS facts_job ON facts(owner, job_id);
                CREATE INDEX IF NOT EXISTS fact_calculations_job ON fact_calculations(owner, job_id);
            """)
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    @contextmanager
    def _read_connection(self, table):
        """Read existing storage without initializing schemas or changing pragmas."""
        try:
            self.path.stat()
        except FileNotFoundError:
            yield None
            return
        connection = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
        connection.row_factory = sqlite3.Row
        try:
            exists = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
            yield connection if exists else None
        finally:
            connection.close()

    # -- validation -------------------------------------------------------------------

    def _check_key(self, name: str, value: Any, *, optional: bool = False) -> None:
        if value is None and optional:
            return
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} is required")
        if len(value) > self.MAX_KEY:
            raise ValueError(f"{name} is longer than {self.MAX_KEY} characters")

    def _check_strings(self, node: Any, path: str) -> None:
        if isinstance(node, str):
            if len(node) > self.MAX_STRING:
                raise ValueError(f"{path} is longer than {self.MAX_STRING} characters")
        elif isinstance(node, dict):
            for key, value in node.items():
                self._check_strings(value, f"{path}.{key}")
        elif isinstance(node, list):
            for index, value in enumerate(node):
                self._check_strings(value, f"{path}[{index}]")

    def _payload(self, owner: str, model: Any, job_id: str | None, label: str) -> str:
        self._check_key("owner", owner)
        self._check_key("job_id", job_id, optional=True)
        self._check_key(f"{label} id", model.id)
        self._check_strings(model.model_dump(mode="json"), label)
        payload = model.model_dump_json()
        if len(payload.encode("utf-8")) > self.MAX_PAYLOAD_BYTES:
            raise ValueError(f"{label} payload exceeds {self.MAX_PAYLOAD_BYTES} bytes")
        return payload

    @staticmethod
    def _coerce(cls, value):
        return value if isinstance(value, cls) else cls.model_validate(value)

    @staticmethod
    def _decode(cls, row: sqlite3.Row, label: str):
        try:
            model = cls.model_validate_json(row["payload"])
        except ValueError as exc:
            hint = ("; run scripts/ops/manage_research.py check-facts to list invalid stored facts"
                    if label == "fact" else "")
            raise FactStoreError(f"corrupted {label} row {row['id']!r}: {exc}{hint}") from exc
        if model.id != row["id"]:
            raise FactStoreError(f"corrupted {label} row {row['id']!r}: payload id is {model.id!r}")
        if label == "fact" and (model.entity_id != row["entity_id"] or model.metric != row["metric"]):
            raise FactStoreError(f"corrupted fact row {row['id']!r}: indexed columns disagree with payload")
        return model

    # -- shared write path ------------------------------------------------------------

    _KINDS = {"snapshot": ("fact_snapshots", SourceSnapshot), "fact": ("facts", FinancialFact),
              "calculation": ("fact_calculations", Calculation)}

    def _clean_id(self, value: Any) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("id is required")
        return value.strip()

    def _link(self, connection, owner: str, job_id: str, kind: str, item_id: str) -> None:
        """Idempotently attach an existing row to a job; the immutable row itself is untouched."""
        table = self._KINDS[kind][0]
        if connection.execute(f"SELECT 1 FROM {table} WHERE owner=? AND id=?", (owner, item_id)).fetchone() is None:
            raise ValueError(f"cannot link unknown {kind} {item_id!r} to job {job_id!r}")
        connection.execute(
            "INSERT OR IGNORE INTO fact_job_links(owner, job_id, kind, id) VALUES (?, ?, ?, ?)",
            (owner, job_id, kind, item_id),
        )

    def _put_in(self, connection, kind: str, limit: int, owner: str, model, job_id: str | None,
                extra: dict[str, str] | None = None) -> bool:
        """Insert unless identical content exists (False); different content raises ValueError.

        Runs inside the caller's open transaction. With a job_id the row is linked to the job
        in either case, so a row reused by a second job shows up under both.
        """
        table, cls = self._KINDS[kind]
        payload = self._payload(owner, model, job_id, kind)
        row = connection.execute(f"SELECT * FROM {table} WHERE owner=? AND id=?", (owner, model.id)).fetchone()
        created = row is None
        if row is not None:
            if self._decode(cls, row, kind) != model:
                raise ValueError(
                    f"{kind} {model.id!r} already exists with different content; "
                    f"{kind}s are immutable, so a revision needs a new id"
                )
        else:
            count = connection.execute(f"SELECT COUNT(*) FROM {table} WHERE owner=?", (owner,)).fetchone()[0]
            if count >= limit:
                raise ValueError(f"{kind} limit reached: at most {limit} {kind}s per owner")
            columns = {"owner": owner, "id": model.id, "job_id": job_id, **(extra or {}),
                       "payload": payload, "created": _now()}
            connection.execute(
                f"INSERT INTO {table}({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
                tuple(columns.values()),
            )
        if job_id is not None:
            self._link(connection, owner, job_id, kind, model.id)
        return created

    def _put(self, kind: str, limit: int, owner: str, model, job_id: str | None,
             extra: dict[str, str] | None = None) -> bool:
        self._payload(owner, model, job_id, kind)  # validate before opening a transaction
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            return self._put_in(connection, kind, limit, owner, model, job_id, extra)

    def _get(self, kind: str, owner: str, item_id: str):
        table, cls = self._KINDS[kind]
        item_id = self._clean_id(item_id)
        with self._read_connection(table) as connection:
            if connection is None:
                return None
            row = connection.execute(
                f"SELECT * FROM {table} WHERE owner=? AND id=?", (owner, item_id)
            ).fetchone()
            return None if row is None else self._decode(cls, row, kind)

    def _list(self, kind: str, owner: str, job_id: str | None, filters: dict[str, str | None]) -> list:
        table, cls = self._KINDS[kind]
        clauses, params = ["t.owner=?"], [owner]
        join = ""
        if job_id is not None:  # read through the link table, not the first-writer column
            join = " JOIN fact_job_links l ON l.owner=t.owner AND l.kind=? AND l.id=t.id"
            params = [kind, owner]
            clauses.append("l.job_id=?")
            params.append(job_id)
        for column, value in filters.items():
            if value is not None:
                clauses.append(f"t.{column}=?")
                params.append(value)
        with self._read_connection(table) as connection:
            if connection is None:
                return []
            rows = connection.execute(
                f"SELECT t.* FROM {table} t{join} WHERE {' AND '.join(clauses)} ORDER BY t.rowid", params
            ).fetchall()
            return [self._decode(cls, row, kind) for row in rows]

    # -- public API -------------------------------------------------------------------

    def add_snapshot(self, owner: str, snapshot: SourceSnapshot | dict, job_id: str | None = None) -> bool:
        snapshot = self._coerce(SourceSnapshot, snapshot)
        return self._put("snapshot", self.MAX_SNAPSHOTS, owner, snapshot, job_id)

    def get_snapshot(self, owner: str, snapshot_id: str) -> SourceSnapshot | None:
        return self._get("snapshot", owner, snapshot_id)

    def _fact_extra(self, fact: FinancialFact) -> dict[str, str]:
        self._check_key("entity_id", fact.entity_id)
        self._check_key("metric", fact.metric)
        return {"entity_id": fact.entity_id, "metric": fact.metric}

    def add_fact(self, owner: str, fact: FinancialFact | dict, job_id: str | None = None) -> bool:
        fact = self._coerce(FinancialFact, fact)
        return self._put("fact", self.MAX_FACTS, owner, fact, job_id, self._fact_extra(fact))

    def add_batch(self, owner: str, snapshots=(), facts=(), job_id: str | None = None) -> list[bool]:
        """Store snapshots then facts (and their job links) in ONE transaction.

        Any conflict, bound or validation failure rolls back everything. Returns one
        created-flag per fact, in order.
        """
        snapshots = [self._coerce(SourceSnapshot, item) for item in snapshots]
        facts = [self._coerce(FinancialFact, item) for item in facts]
        extras = [self._fact_extra(fact) for fact in facts]
        for item, kind in [(s, "snapshot") for s in snapshots] + [(f, "fact") for f in facts]:
            self._payload(owner, item, job_id, kind)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            for snapshot in snapshots:
                self._put_in(connection, "snapshot", self.MAX_SNAPSHOTS, owner, snapshot, job_id)
            return [self._put_in(connection, "fact", self.MAX_FACTS, owner, fact, job_id, extra)
                    for fact, extra in zip(facts, extras)]

    def get_fact(self, owner: str, fact_id: str) -> FinancialFact | None:
        return self._get("fact", owner, fact_id)

    def invalid_facts(self, owner: str) -> list[dict[str, str]]:
        """List stored facts that no longer pass validation (for example, saved by an older parser)."""
        self._check_key("owner", owner)
        bad = []
        with self._read_connection("facts") as connection:
            if connection is None:
                return []
            for row in connection.execute("SELECT * FROM facts WHERE owner=? ORDER BY rowid", (owner,)):
                try:
                    self._decode(FinancialFact, row, "fact")
                except FactStoreError as exc:
                    bad.append({"id": row["id"], "entity_id": row["entity_id"], "metric": row["metric"],
                                "reason": str(exc).split("; run scripts/")[0]})
        return bad

    def quarantine_invalid_facts(self, owner: str) -> list[str]:
        """Move invalid fact rows into facts_quarantine; valid rows are never touched.

        Rows are kept (not deleted) so they can be inspected; re-import the source
        filing to rebuild correct facts.
        """
        self._check_key("owner", owner)
        moved = []
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            for row in connection.execute("SELECT * FROM facts WHERE owner=? ORDER BY rowid", (owner,)).fetchall():
                try:
                    self._decode(FinancialFact, row, "fact")
                    continue
                except FactStoreError as exc:
                    reason = str(exc).split("; run scripts/")[0]
                connection.execute(
                    "INSERT OR REPLACE INTO facts_quarantine (owner, id, payload, reason, quarantined) VALUES (?,?,?,?,?)",
                    (owner, row["id"], row["payload"], reason, _now()))
                connection.execute("DELETE FROM fact_job_links WHERE owner=? AND kind='fact' AND id=?", (owner, row["id"]))
                connection.execute("DELETE FROM facts WHERE owner=? AND id=?", (owner, row["id"]))
                moved.append(row["id"])
        return moved

    def list_facts(self, owner: str, job_id: str | None = None, entity_id: str | None = None) -> list[FinancialFact]:
        return self._list("fact", owner, job_id, {"entity_id": entity_id})

    def save_calculation(self, owner: str, calculation: Calculation | dict, job_id: str | None = None) -> bool:
        calculation = self._coerce(Calculation, calculation)
        return self._put("calculation", self.MAX_CALCULATIONS, owner, calculation, job_id)

    def get_calculation(self, owner: str, calculation_id: str) -> Calculation | None:
        return self._get("calculation", owner, calculation_id)

    def list_calculations(self, owner: str, job_id: str | None = None) -> list[Calculation]:
        return self._list("calculation", owner, job_id, {})

    def link(self, owner: str, job_id: str, *, snapshots=(), facts=(), calculations=()) -> None:
        """Attach already-stored rows to a job (idempotent, one transaction, unknown ids refused)."""
        self._check_key("owner", owner)
        self._check_key("job_id", job_id)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            for kind, ids in (("snapshot", snapshots), ("fact", facts), ("calculation", calculations)):
                for item_id in ids:
                    self._link(connection, owner, job_id, kind, self._clean_id(item_id))
