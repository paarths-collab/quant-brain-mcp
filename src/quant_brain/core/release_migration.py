"""Explicit, backed-up additive migration; never executed by an MCP read."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

from quant_brain.core.market_identity import ListingStore
from quant_brain.core.research_backup import create_backup

VERSION = "model-free-1"


def migrate(database, backup, *, _before_commit=None):
    path = Path(database)
    if path.is_symlink() or not path.is_file():
        raise ValueError("An existing regular research database is required")
    # An exact replay must not overwrite or try to recreate the original backup.
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as check:
        if check.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='release_migrations'").fetchone():
            if check.execute("SELECT 1 FROM release_migrations WHERE version=?", (VERSION,)).fetchone():
                return {"version": VERSION, "status": "already_applied", "retired_jobs": 0,
                        "backup": None, "note": "No writes performed; retain the original pre-migration backup"}
    # A verified full backup is mandatory before opening a write transaction.
    # Operators must stop old servers/workers before running this command.
    backup_result = create_backup(path, Path(backup))
    with sqlite3.connect(path) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS release_migrations (version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)")
        if db.execute("SELECT 1 FROM release_migrations WHERE version=?", (VERSION,)).fetchone():
            return {"version": VERSION, "status": "already_applied", "retired_jobs": 0, "backup": backup_result}
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        ListingStore.schema(db)
        db.execute("""CREATE TABLE IF NOT EXISTS legacy_job_retirements (
            job_id TEXT PRIMARY KEY, owner TEXT NOT NULL, original_record TEXT NOT NULL,
            retired_at TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS unresolved_legacy_listings (
            owner TEXT NOT NULL, symbol TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'unresolved',
            PRIMARY KEY(owner,symbol))""")
        now = datetime.now(timezone.utc).isoformat()
        retired = 0
        if "research_jobs" in tables:
            for row in db.execute("SELECT * FROM research_jobs").fetchall():
                # Preserve ticker-only history without inventing listing or issuer mappings.
                for symbol in json.loads(row["tickers"]):
                    db.execute("INSERT OR IGNORE INTO unresolved_legacy_listings(owner,symbol) VALUES (?,?)",
                               (row["owner"], symbol))
                if row["status"] in {"queued", "running"}:
                    db.execute("INSERT INTO legacy_job_retirements VALUES (?,?,?,?)",
                               (row["id"], row["owner"], json.dumps(dict(row)), now))
                    db.execute("""UPDATE research_jobs SET status='failed', stage='legacy_runtime_retired',
                        error=?, updated=? WHERE id=? AND owner=?""",
                        ("Embedded model execution retired; no execution resumed or result fabricated.", now,
                         row["id"], row["owner"]))
                    retired += 1
        db.execute("INSERT INTO release_migrations VALUES (?,?)", (VERSION, now))
        if _before_commit:
            _before_commit(db)
    return {"version": VERSION, "status": "applied", "retired_jobs": retired, "backup": backup_result,
            "rollback": "Stop all processes and restore the verified backup to a separate destination. New-version writes are not preserved by rollback."}
