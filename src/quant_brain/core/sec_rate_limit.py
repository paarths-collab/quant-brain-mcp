"""Shared, private SEC request pacing for processes using one research database."""
from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import stat
import time
import uuid

from quant_brain.core.financial_facts import ProviderUnavailable

INTERVAL = 0.334  # at most three grants per second in a rolling window
MAX_QUEUE = 8
MAX_WAIT = 35.0


def _path():
    research = Path(os.environ.get('QUANT_RESEARCH_DB', '~/.local/share/quant-brain/research.sqlite3')).expanduser()
    return research.parent / 'sec-rate.sqlite3'


def acquire_sec_slot(deadline: float) -> float:
    """Return the serialized monotonic grant time, or fail closed before the deadline.

    Callers should start their request immediately. Process scheduling and network
    setup can delay an actual request after its grant.
    """
    deadline = min(deadline, time.monotonic() + MAX_WAIT)
    ticket = uuid.uuid4().hex
    path = _path()
    registered = False
    db = None
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        flags = os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0)
        fd = os.open(path, flags, 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or (os.name != 'nt' and info.st_mode & 0o077):
                raise ValueError('SEC pacing database must be private')
        finally:
            os.close(fd)
        db = sqlite3.connect(path, timeout=0.2, isolation_level=None)
        while True:
            now = time.monotonic()
            if now >= deadline:
                raise ProviderUnavailable('SEC request pacing deadline exceeded')
            was_registered = registered
            try:
                db.execute('BEGIN IMMEDIATE')
                now = time.monotonic()
                if now >= deadline:
                    db.rollback()
                    raise ProviderUnavailable('SEC request pacing deadline exceeded')
                db.execute('CREATE TABLE IF NOT EXISTS pacing (id INTEGER PRIMARY KEY CHECK(id=1), last REAL NOT NULL)')
                db.execute('CREATE TABLE IF NOT EXISTS waiters (seq INTEGER PRIMARY KEY AUTOINCREMENT, ticket TEXT UNIQUE, expires REAL NOT NULL)')
                row = db.execute('SELECT last FROM pacing WHERE id=1').fetchone()
                # A monotonic clock reset indicates reboot. Start conservatively and discard
                # pre-reboot waiters whose old clock values no longer have meaning.
                if row and row[0] > now:
                    db.execute('DELETE FROM waiters')
                    db.execute('UPDATE pacing SET last=? WHERE id=1', (now,))
                    registered = False
                # Also discard pre-reboot tickets when no request had yet created
                # a pacing row. New tickets never expire beyond this bound.
                db.execute('DELETE FROM waiters WHERE expires<=? OR expires>?', (now,now+MAX_WAIT+1))
                if not registered:
                    if db.execute('SELECT count(*) FROM waiters').fetchone()[0] >= MAX_QUEUE:
                        db.rollback()
                        raise ProviderUnavailable('SEC request pacing queue full')
                    db.execute('INSERT INTO waiters(ticket,expires) VALUES (?,?)', (ticket, deadline))
                    registered = True
                first = db.execute('SELECT ticket FROM waiters ORDER BY seq LIMIT 1').fetchone()
                row = db.execute('SELECT last FROM pacing WHERE id=1').fetchone()
                last = row[0] if row else 0.0
                # Schema and queue operations can block. Re-read the clock at
                # the actual grant decision, not before those operations.
                now = time.monotonic()
                if now >= deadline:
                    db.rollback()
                    registered = was_registered
                    raise ProviderUnavailable('SEC request pacing deadline exceeded')
                if first and first[0] == ticket and now >= last + INTERVAL:
                    db.execute('INSERT OR REPLACE INTO pacing VALUES (1,?)', (now,))
                    db.execute('DELETE FROM waiters WHERE ticket=?', (ticket,))
                    db.commit()
                    registered = False
                    # A slow commit still consumes this slot; never report a
                    # successful grant after the caller's deadline.
                    if time.monotonic() >= deadline:
                        raise ProviderUnavailable('SEC request pacing deadline exceeded')
                    return now
                db.commit()
            except sqlite3.OperationalError as exc:
                if db.in_transaction:
                    db.rollback()
                    registered = was_registered
                if 'locked' not in str(exc).lower() and 'busy' not in str(exc).lower():
                    raise
            time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))
    except ProviderUnavailable:
        raise
    except Exception as exc:
        raise ProviderUnavailable('SEC request pacing unavailable') from exc
    finally:
        if db is not None:
            if registered:
                try:
                    db.execute('DELETE FROM waiters WHERE ticket=?', (ticket,))
                except sqlite3.Error:
                    pass  # expires at the bounded deadline
            db.close()
