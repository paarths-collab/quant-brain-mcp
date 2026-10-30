import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import zipfile

import pytest

from quant_brain.core.fact_store import FactStore
from quant_brain.core.research_backup import create_backup, restore_backup, verify_backup


def test_snapshot_restore_restart_and_lease(tmp_path):
    db = tmp_path / 'source.sqlite'
    with FactStore(db)._connection() as con:
        con.executescript('''
          CREATE TABLE desk_watches(owner TEXT, id TEXT, lease_until TEXT);
          CREATE TABLE filing_originals_v2(owner TEXT, body BLOB, sha256 TEXT);
          CREATE TABLE thesis_checkpoints(owner TEXT, payload TEXT);
          CREATE TABLE filing_source_config(owner TEXT, payload TEXT);
          INSERT INTO desk_watches VALUES ('sample', 'watch', '2099-01-01');
          INSERT INTO thesis_checkpoints VALUES ('sample', 'checkpoint');
          INSERT INTO filing_source_config VALUES ('sample', 'source');
        ''')
        content = b'synthetic public example'
        con.execute('INSERT INTO filing_originals_v2 VALUES (?, ?, ?)', ('sample', content, hashlib.sha256(content).hexdigest()))
    # The online backup must include committed WAL data while the connection is open.
    con = sqlite3.connect(db)
    con.execute('PRAGMA journal_mode=WAL')
    con.execute("INSERT INTO thesis_checkpoints VALUES ('sample', 'wal checkpoint')")
    con.commit()
    archive = tmp_path / 'backup.zip'
    manifest = create_backup(db, archive)
    assert manifest == verify_backup(archive)
    assert manifest['counts']['thesis_checkpoints'] == 2
    if os.name != 'nt': assert os.stat(archive).st_mode & 0o777 == 0o600
    restored = tmp_path / 'restored.sqlite'
    restore_backup(archive, restored)
    if os.name != 'nt': assert os.stat(restored).st_mode & 0o777 == 0o600
    code = '''import sqlite3, sys, hashlib
c=sqlite3.connect(sys.argv[1])
b,h=c.execute("select body,sha256 from filing_originals_v2").fetchone()
assert hashlib.sha256(b).hexdigest()==h
assert c.execute("select lease_until from desk_watches").fetchone()[0] is None
assert c.execute("select count(*) from thesis_checkpoints").fetchone()[0] == 2
assert c.execute("select payload from filing_source_config").fetchone()[0] == 'source'
'''
    subprocess.run([sys.executable, '-c', code, str(restored)], check=True)
    with pytest.raises(FileExistsError):
        restore_backup(archive, restored)
    with pytest.raises(FileExistsError):
        create_backup(db, archive)
    con.close()


def test_tamper_rejected_and_no_partial_restore(tmp_path):
    db = tmp_path / 'db'
    with FactStore(db)._connection():
        pass
    archive = tmp_path / 'backup.zip'
    create_backup(db, archive)
    with zipfile.ZipFile(archive) as z:
        data = z.read('research.sqlite3')
        manifest = json.loads(z.read('manifest.json'))
    manifest['sha256'] = '0' * 64
    with zipfile.ZipFile(archive, 'w') as z:
        z.writestr('research.sqlite3', data)
        z.writestr('manifest.json', json.dumps(manifest))
    restored = tmp_path / 'restored'
    with pytest.raises(ValueError):
        restore_backup(archive, restored)
    assert not restored.exists()
