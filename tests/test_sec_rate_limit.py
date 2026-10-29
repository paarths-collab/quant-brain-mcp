import os
import sqlite3
import subprocess
import sys
import time

import pytest

from core.financial_facts import ProviderUnavailable
from core.sec_rate_limit import acquire_sec_slot


def test_independent_processes_share_pacing(tmp_path):
    env = dict(os.environ, QUANT_RESEARCH_DB=str(tmp_path / 'research.sqlite3'))
    code = 'import time; from core.sec_rate_limit import acquire_sec_slot; acquire_sec_slot(time.monotonic()+8); print(time.monotonic(),flush=True)'
    procs = [subprocess.Popen([sys.executable, '-c', code], env=env, stdout=subprocess.PIPE, text=True) for _ in range(4)]
    starts = sorted(float(p.communicate(timeout=10)[0]) for p in procs)
    assert all(p.returncode == 0 for p in procs)
    assert all(b-a >= .30 for a,b in zip(starts,starts[1:]))
    assert starts[-1] - starts[0] >= .95
    db = tmp_path / 'sec-rate.sqlite3'
    if os.name != "nt":
        assert db.stat().st_mode & 0o777 == 0o600
    assert 'contact' not in db.read_bytes().decode('latin1')


def test_queue_full_and_deadline_fail_closed(tmp_path, monkeypatch):
    monkeypatch.setenv('QUANT_RESEARCH_DB', str(tmp_path / 'research.sqlite3'))
    acquire_sec_slot(time.monotonic() + 2)
    with sqlite3.connect(tmp_path / 'sec-rate.sqlite3') as db:
        db.executemany('INSERT INTO waiters(ticket,expires) VALUES (?,?)', [(str(i),time.monotonic()+5) for i in range(8)])
    with pytest.raises(ProviderUnavailable, match='queue full'):
        acquire_sec_slot(time.monotonic() + 1)
    with sqlite3.connect(tmp_path / 'sec-rate.sqlite3') as db:
        db.execute('DELETE FROM waiters')
        db.execute('UPDATE pacing SET last=?',(time.monotonic(),))
    with pytest.raises(ProviderUnavailable, match='deadline'):
        acquire_sec_slot(time.monotonic() + .01)


def test_abandoned_pre_reboot_tickets_without_pacing_row_expire(tmp_path,monkeypatch):
    monkeypatch.setenv('QUANT_RESEARCH_DB',str(tmp_path/'research.sqlite3'))
    path=tmp_path/'sec-rate.sqlite3'
    fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);os.close(fd)
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE waiters(seq INTEGER PRIMARY KEY AUTOINCREMENT,ticket TEXT UNIQUE,expires REAL NOT NULL)')
        db.executemany('INSERT INTO waiters(ticket,expires) VALUES (?,?)',[(str(i),time.monotonic()+100000) for i in range(8)])
    acquire_sec_slot(time.monotonic()+2)
    with sqlite3.connect(path) as db: assert db.execute('SELECT count(*) FROM waiters').fetchone()[0]==0


def test_archive_sec_redirects_each_use_limiter_and_403_is_not_retried(monkeypatch):
    import core.filing_fetch as fetch
    calls = []
    requests = []
    monkeypatch.setenv('QUANT_SEC_USER_AGENT', 'Public research contact@example.org')
    monkeypatch.setattr(fetch, 'acquire_sec_slot', lambda deadline: calls.append(deadline))
    monkeypatch.setattr(fetch, 'public_addresses', lambda host: ['1.1.1.1'])

    class Response:
        def __init__(self, status):
            self.status = status
        def getheader(self, name, default=None):
            return 'https://www.sec.gov/Archives/next' if name == 'Location' else default
    class Connection:
        def __init__(self, *args): self.sock = None
        def request(self, *args, **kwargs):
            requests.append(args)
        def getresponse(self):
            return Response(302 if len(requests) == 1 else 403)
        def close(self): pass
    monkeypatch.setattr(fetch, '_PinnedHTTPS', Connection)
    with pytest.raises(fetch.FilingAuthError):
        fetch.fetch_filing_result('https://www.sec.gov/Archives/start')
    assert len(calls) == len(requests) == 2
