from quant_brain.cli.filing_worker import _health_write, get_worker_health


def test_health_is_owner_scoped_and_failure_preserves_success(tmp_path):
    db = tmp_path / 'worker.sqlite'
    _health_write(db, 'first', 'healthy', attempt=True, success=True)
    before = get_worker_health(db, 'first')
    _health_write(db, 'first', 'degraded', attempt=True)
    after = get_worker_health(db, 'first')
    assert after['status'] == 'degraded'
    assert after['last_success'] == before['last_success']
    assert after['last_attempt'] >= before['last_attempt']
    assert get_worker_health(db, 'other')['status'] == 'unknown'


def test_missed_heartbeat_uses_configured_poll_deadline(tmp_path):
    from datetime import datetime,timedelta,timezone
    import sqlite3
    db=tmp_path/'worker.sqlite'
    _health_write(db,'sample','degraded',stale_after=180)
    with sqlite3.connect(db) as con:
        con.execute('UPDATE filing_worker_health SET heartbeat=?',((datetime.now(timezone.utc)-timedelta(seconds=181)).isoformat(),))
    status=get_worker_health(db,'sample')
    assert status['status']=='stale'
    assert status['recorded_status']=='degraded'
    assert status['stale_after_seconds']==180
