#!/usr/bin/env python3
"""Poll due filing watches locally. No model calls or external notifications."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import signal
import sqlite3
import os
import sys
import threading

from quant_brain.core.filing_monitor import FilingMonitor
from quant_brain.core.fact_store import FactStore
from quant_brain.core.nse_results_index import NSEResultsIndex
from quant_brain.core.thesis_service import _text


def _timestamp():
    return datetime.now(timezone.utc).isoformat()


def _health_write(path, owner, status, *, attempt=False, success=False, stale_after=900):
    owner = _text(owner, 'owner')
    with sqlite3.connect(path, timeout=5) as db:
        db.execute('''CREATE TABLE IF NOT EXISTS filing_worker_health (
            owner TEXT PRIMARY KEY, heartbeat TEXT NOT NULL, last_attempt TEXT,
            last_success TEXT, status TEXT NOT NULL)''')
        columns={r[1] for r in db.execute('PRAGMA table_info(filing_worker_health)')}
        if 'stale_after' not in columns:
            db.execute('ALTER TABLE filing_worker_health ADD COLUMN stale_after INTEGER NOT NULL DEFAULT 3900')
        now = _timestamp()
        db.execute('''INSERT INTO filing_worker_health (owner,heartbeat,last_attempt,last_success,status,stale_after) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(owner) DO UPDATE SET heartbeat=excluded.heartbeat,
            last_attempt=COALESCE(excluded.last_attempt, last_attempt),
            last_success=COALESCE(excluded.last_success, last_success), status=excluded.status,stale_after=excluded.stale_after''',
            (owner, now, now if attempt else None, now if success else None, status,stale_after))


def get_worker_health(db_path, owner):
    """Return only this owner's health; old heartbeats are explicitly stale."""
    owner = _text(owner, 'owner')
    path = Path(db_path)
    if not path.is_file():
        return {'status': 'unknown', 'heartbeat': None, 'last_attempt': None, 'last_success': None}
    with sqlite3.connect(f'{path.resolve().as_uri()}?mode=ro', uri=True, timeout=5) as db:
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='filing_worker_health'").fetchone()
        columns={r[1] for r in db.execute('PRAGMA table_info(filing_worker_health)')} if exists else set()
        query='SELECT heartbeat,last_attempt,last_success,status'+(',stale_after' if 'stale_after' in columns else ',3900')+' FROM filing_worker_health WHERE owner=?'
        row = db.execute(query, (owner,)).fetchone() if exists else None
    if not row:
        return {'status': 'unknown', 'heartbeat': None, 'last_attempt': None, 'last_success': None}
    heartbeat, attempt, success, status,stale_after = row
    recorded_status=status
    if status in ('healthy', 'starting','degraded'):
        try:
            if (datetime.now(timezone.utc) - datetime.fromisoformat(heartbeat)).total_seconds() > stale_after:
                status = 'stale'
        except (ValueError, TypeError):
            status = 'degraded'
    return {'status': status, 'recorded_status':recorded_status,'heartbeat': heartbeat, 'last_attempt': attempt, 'last_success': success,'stale_after_seconds':stale_after}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--owner', required=True, help='Owner in the local database; requires operator filesystem access')
    parser.add_argument('--db', required=True)
    parser.add_argument('--interval', type=int, help='Keep polling every 60–3600 seconds; omit for one poll')
    parser.add_argument('--once', action='store_true', help='Run one poll')
    args = parser.parse_args()
    if args.interval is not None and not 60 <= args.interval <= 3600:
        parser.error('--interval must be 60–3600 seconds')
    args.db=str(Path(args.db).expanduser().resolve())
    os.environ['QUANT_RESEARCH_DB']=args.db
    service = FilingMonitor(args.db)
    stop = threading.Event()
    previous = {}
    if threading.current_thread() is threading.main_thread():
        for sig in (signal.SIGINT, signal.SIGTERM):
            previous[sig] = signal.signal(sig, lambda *_: stop.set())
    failures = 0
    try:
        # Initialize the database with the normal private-file creation path.
        with FactStore(args.db)._connection():
            pass
        _health_write(args.db, args.owner, 'starting')
        while not stop.is_set():
            _health_write(args.db, args.owner, 'starting', attempt=True)
            if os.getenv('QUANT_EXCHANGE_FETCH_ENABLED') == '1':
                try:
                    # Builds a free index of every issuer's results links; failure never blocks watches.
                    NSEResultsIndex(args.db).record(args.owner)
                except Exception:
                    print('NSE results feed recording failed; watches continue.', file=sys.stderr, flush=True)
            try:
                result = service.poll_filing_watches(args.owner, None)
                healthy = all(r['status'] == 'checked' for r in result['results'])
                failures = 0 if healthy else min(failures + 1, 6)
                wait_seconds=min(3600,(args.interval or 60)*(2**failures))
                _health_write(args.db, args.owner, 'healthy' if healthy else 'degraded', success=healthy,stale_after=wait_seconds+120)
                # Detailed poll results may contain URLs and private identifiers.
                print(json.dumps({'status': 'healthy' if healthy else 'degraded', 'checked_count': len(result['results'])}), flush=True)
            except Exception:
                healthy = False
                failures = min(failures + 1, 6)
                wait_seconds=min(3600,(args.interval or 60)*(2**failures))
                _health_write(args.db, args.owner, 'degraded',stale_after=wait_seconds+120)
                print('Filing worker poll failed; existing evidence was retained.', file=sys.stderr, flush=True)
            if args.once or args.interval is None:
                return 0 if healthy else 1
            stop.wait(wait_seconds)
        return 0
    except Exception:
        print('Filing worker failed; inspect configuration and stored watch state.', file=sys.stderr)
        return 1
    finally:
        if stop.is_set():
            try:
                _health_write(args.db, args.owner, 'stopped')
            except Exception:
                pass
        for sig, handler in previous.items():
            signal.signal(sig, handler)


if __name__ == '__main__':
    raise SystemExit(main())
