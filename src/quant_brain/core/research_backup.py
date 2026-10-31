"""Private, bounded SQLite snapshots for local disaster recovery."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path
import sqlite3
import tempfile
import time
import zipfile

MAX_BYTES = 1024 * 1024 * 1024
MAX_SECONDS = 120
REQUIRED = {'facts', 'fact_snapshots', 'fact_calculations', 'fact_job_links'}
TRACKED = ('facts', 'fact_snapshots', 'thesis_definitions', 'thesis_checkpoints',
           'desk_imports', 'desk_watches', 'filing_originals_v2', 'filing_source_config',
           'filing_source_checks', 'filing_source_pins', 'research_jobs', 'research_events',
           'market_listings', 'release_migrations', 'legacy_job_retirements', 'unresolved_legacy_listings')


class BackupLimitError(ValueError):
    code = 'backup_size_limit'


def _limit():
    raw = os.getenv('QUANT_BACKUP_MAX_MIB', str(MAX_BYTES // (1024*1024)))
    if not raw.isdecimal() or not 16 <= int(raw) <= 4096:
        raise ValueError('Invalid backup limit configuration')
    return int(raw)*1024*1024


def _digest_file(path):
    digest=hashlib.sha256()
    with open(path,'rb') as source:
        for chunk in iter(lambda:source.read(1024*1024),b''):
            digest.update(chunk)
    return digest.hexdigest()


def _exclusive(path):
    return os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_NOFOLLOW', 0), 0o600)


def _inspect(path):
    db = sqlite3.connect(f'{Path(path).resolve().as_uri()}?mode=ro', uri=True, timeout=2)
    try:
        deadline = time.monotonic() + MAX_SECONDS
        db.set_progress_handler(lambda: int(time.monotonic() > deadline), 10000)
        db.execute('PRAGMA trusted_schema=OFF')
        if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise ValueError('SQLite integrity check failed')
        if db.execute("SELECT 1 FROM sqlite_master WHERE type IN ('trigger','view') LIMIT 1").fetchone():
            raise ValueError('Unsupported database schema')
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not REQUIRED.issubset(tables) and not {'research_jobs', 'research_events'}.issubset(tables):
            raise ValueError('Not a research database or unsupported schema')
        expected = {'research_jobs': {'owner', 'id', 'status', 'stage', 'report', 'tickers', 'question', 'depth', 'created', 'updated', 'error'},
                    'research_events': {'job_id', 'role', 'payload', 'created'},
                    'facts': {'owner', 'id', 'payload', 'entity_id', 'metric'},
                    'fact_snapshots': {'owner', 'id', 'payload'},
                    'fact_calculations': {'owner', 'id', 'payload'},
                    'fact_job_links': {'owner', 'job_id', 'kind', 'id'},
                    'desk_watches': {'owner', 'id', 'lease_until'},
                    'filing_originals_v2': {'owner', 'body', 'sha256'},
                    'filing_worker_health': {'owner', 'status'}}
        for table, required in expected.items():
            if table in tables and not required.issubset({row[1] for row in db.execute(f'PRAGMA table_info("{table}")')}):
                raise ValueError('Unsupported database schema')
        if 'filing_originals_v2' in tables:
            for body, digest in db.execute('SELECT body,sha256 FROM filing_originals_v2'):
                if time.monotonic() > deadline:
                    raise ValueError('Validation exceeds time limit')
                if not isinstance(body, bytes) or hashlib.sha256(body).hexdigest() != digest:
                    raise ValueError('Stored original hash mismatch')
        return {table: db.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
                for table in TRACKED if table in tables}
    finally:
        db.close()


def create_backup(source, archive):
    """Create a consistent private archive without overwriting an existing path."""
    source = Path(source)
    if not source.is_file() or source.is_symlink() or source.stat().st_size > _limit():
        raise BackupLimitError('Source must be a regular database within the configured backup size limit')
    start = time.monotonic()
    fd = _exclusive(archive)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            snapshot = Path(tmp) / 'snapshot.sqlite3'
            src = sqlite3.connect(f'{source.resolve().as_uri()}?mode=ro', uri=True, timeout=2)
            dst = sqlite3.connect(snapshot)
            try:
                def progress(status, remaining, total):
                    if time.monotonic() - start > MAX_SECONDS or total * 65536 > _limit() * 16:
                        raise ValueError('Backup exceeds resource limits')
                src.backup(dst, pages=128, progress=progress, sleep=.05)
            finally:
                dst.close()
                src.close()
            if snapshot.stat().st_size > _limit():
                raise BackupLimitError('Backup exceeds configured size limit')
            counts = _inspect(snapshot)
            manifest = {'version': 1, 'sha256': _digest_file(snapshot), 'bytes': snapshot.stat().st_size, 'counts': counts}
            with os.fdopen(fd, 'wb') as output:
                fd = None
                with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_DEFLATED) as z:
                    z.writestr('manifest.json', json.dumps(manifest, sort_keys=True))
                    z.write(snapshot, 'research.sqlite3')
        return manifest
    except BaseException:
        if fd is not None:
            os.close(fd)
        os.unlink(archive)
        raise


def _unpack(archive, snapshot):
    if Path(archive).stat().st_size > _limit() + 1024 * 1024:
        raise BackupLimitError('Archive exceeds configured size limit')
    start=time.monotonic()
    with zipfile.ZipFile(archive) as z:
        if sorted(z.namelist()) != ['manifest.json', 'research.sqlite3']:
            raise ValueError('Invalid archive contents')
        if z.getinfo('manifest.json').file_size > 16384 or z.getinfo('research.sqlite3').file_size > _limit():
            raise BackupLimitError('Archive exceeds configured size limit')
        manifest = json.loads(z.read('manifest.json'))
        digest,size=hashlib.sha256(),0
        with z.open('research.sqlite3') as source, open(snapshot,'xb') as output:
            while chunk:=source.read(1024*1024):
                size+=len(chunk)
                if size>_limit() or time.monotonic()-start>MAX_SECONDS:
                    raise BackupLimitError('Backup exceeds configured resource limits')
                digest.update(chunk);output.write(chunk)
    if (manifest.get('version') != 1 or manifest.get('bytes') != size
            or manifest.get('sha256') != digest.hexdigest()):
        raise ValueError('Backup hash or manifest mismatch')
    if _inspect(snapshot) != manifest.get('counts'):
        raise ValueError('Backup table counts mismatch')
    return manifest


def verify_backup(archive):
    with tempfile.TemporaryDirectory() as tmp:
        return _unpack(archive, Path(tmp) / 'snapshot.sqlite3')


def restore_backup(archive, destination):
    """Restore only to a new database, releasing any interrupted watch leases."""
    if any(Path(str(destination) + suffix).exists() for suffix in ('-wal', '-shm', '-journal')):
        raise ValueError('Destination has existing SQLite sidecars')
    fd = _exclusive(destination)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            snapshot = Path(tmp) / 'snapshot.sqlite3'
            manifest = _unpack(archive, snapshot)
            with os.fdopen(fd, 'wb') as output:
                fd = None
                with open(snapshot,'rb') as source:
                    shutil.copyfileobj(source,output,length=1024*1024)
        db = sqlite3.connect(destination)
        try:
            db.execute('PRAGMA trusted_schema=OFF')
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if 'desk_watches' in tables:
                db.execute('UPDATE desk_watches SET lease_until=NULL')
            if 'filing_worker_health' in tables:
                db.execute("UPDATE filing_worker_health SET status='stopped'")
            db.commit()
        finally:
            db.close()
        _inspect(destination)
        return manifest
    except BaseException:
        if fd is not None:
            os.close(fd)
        os.unlink(destination)
        raise
