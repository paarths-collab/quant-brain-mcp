import os
import sqlite3
import subprocess
import sys
import time

import pytest

from quant_brain.core.financial_facts import ProviderUnavailable
from quant_brain.core.sec_rate_limit import INTERVAL, acquire_sec_slot


def test_independent_processes_share_pacing(tmp_path):
    env = dict(os.environ, QUANT_RESEARCH_DB=str(tmp_path / 'research.sqlite3'))
    # The first child may be descheduled after its grant: returned grant times,
    # unlike later print times, measure the transaction's serialized decision.
    code = 'import sys,time; from quant_brain.core.sec_rate_limit import acquire_sec_slot; grant=acquire_sec_slot(time.monotonic()+8); time.sleep(float(sys.argv[1])); print(grant,flush=True)'
    procs = [subprocess.Popen([sys.executable, '-c', code, str(1 if i == 0 else 0)], env=env, stdout=subprocess.PIPE, text=True) for i in range(4)]
    starts = sorted(float(p.communicate(timeout=10)[0]) for p in procs)
    assert all(p.returncode == 0 for p in procs)
    assert all(b-a >= INTERVAL - 1e-6 for a,b in zip(starts,starts[1:]))
    assert starts[-1] - starts[0] >= 3 * INTERVAL - 1e-6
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
    import quant_brain.core.filing_fetch as fetch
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


def test_slow_sql_refreshes_grant_time_before_next_process(tmp_path, monkeypatch):
    import threading
    import quant_brain.core.sec_rate_limit as pacing
    monkeypatch.setenv('QUANT_RESEARCH_DB', str(tmp_path / 'research.sqlite3'))
    original = sqlite3.connect
    delay_started = threading.Event()
    delayed = threading.Event()
    class Connection:
        def __init__(self, db): self.db = db
        def __getattr__(self, name): return getattr(self.db, name)
        def execute(self, sql, *args):
            if sql.startswith('CREATE TABLE IF NOT EXISTS pacing') and not delayed.is_set():
                delayed.set()
                delay_started.set()
                time.sleep(.8)
            return self.db.execute(sql, *args)
    monkeypatch.setattr(pacing.sqlite3, 'connect', lambda *a, **k: Connection(original(*a, **k)))
    grants, errors = [], []
    def run():
        try: grants.append(acquire_sec_slot(time.monotonic() + 5))
        except Exception as exc: errors.append(exc)
    started = time.monotonic()
    first = threading.Thread(target=run)
    first.start()
    assert delay_started.wait(2)
    second = threading.Thread(target=run)
    second.start()
    first.join(6); second.join(6)
    assert not first.is_alive() and not second.is_alive() and not errors
    grants.sort()
    assert len(grants) == 2
    assert grants[0] - started >= .75
    assert grants[1] - grants[0] >= INTERVAL - 1e-6


def test_deadline_expires_during_sql_or_commit(tmp_path, monkeypatch):
    import quant_brain.core.sec_rate_limit as pacing
    monkeypatch.setenv('QUANT_RESEARCH_DB', str(tmp_path / 'research.sqlite3'))
    original = sqlite3.connect
    class Connection:
        def __init__(self, db, phase): self.db, self.phase = db, phase
        def __getattr__(self, name): return getattr(self.db, name)
        def execute(self, sql, *args):
            if self.phase == 'sql' and sql.startswith('CREATE TABLE IF NOT EXISTS pacing'):
                time.sleep(.2)
            return self.db.execute(sql, *args)
        def commit(self):
            if self.phase == 'commit': time.sleep(.2)
            return self.db.commit()
    for phase in ('sql', 'commit'):
        monkeypatch.setattr(pacing.sqlite3, 'connect', lambda *a, phase=phase, **k: Connection(original(*a, **k), phase))
        with pytest.raises(ProviderUnavailable, match='deadline'):
            acquire_sec_slot(time.monotonic() + .05)
    with original(tmp_path / 'sec-rate.sqlite3') as db:
        assert db.execute('SELECT last FROM pacing WHERE id=1').fetchone() is not None
        assert db.execute('SELECT count(*) FROM waiters').fetchone()[0] == 0
