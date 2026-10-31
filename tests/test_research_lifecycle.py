"""Retirement migration and ASGI shutdown preserve historical records."""
import asyncio

from quant_brain.core.research_service import ResearchLifecycle, ResearchService
from quant_brain.core.research_store import ResearchStore
from tests.research_report_fixtures import historical_report


def test_explicit_retirement_migration_is_idempotent_and_preserves_history(tmp_path):
    store = ResearchStore(tmp_path / 'history.sqlite3')
    jobs = {}
    for status in ('queued', 'running', 'completed', 'failed', 'cancelled'):
        owner = 'bob' if status == 'running' else 'alice'
        job = store.create(owner, 'Synthetic history', ['EXAMPLE.NS'], 'quick')
        store.event(owner, job['id'], 'historical', {'status': status})
        if status != 'queued':
            store.update(owner, job['id'], status=status, stage=status,
                         report=historical_report() if status == 'completed' else None)
        jobs[status] = (owner, store.get(owner, job['id']))
    assert store.retire_unfinished() == 2
    after_first = {}
    for status, (owner, before) in jobs.items():
        after = store.get(owner, before['id'])
        after_first[status] = after
        if status in ('queued', 'running'):
            assert after['status'] == 'failed' and after['stage'] == 'legacy_runtime_retired'
            assert 'no execution was resumed' in after['error']
            for key in ('id', 'question', 'tickers', 'depth', 'created', 'events', 'report'):
                assert after[key] == before[key]
        else:
            assert after == before
    assert store.retire_unfinished() == 0
    for status, (owner, before) in jobs.items():
        assert store.get(owner, before['id']) == after_first[status]


def test_retirement_of_missing_store_creates_no_files(tmp_path):
    store = ResearchStore(tmp_path / 'missing' / 'history.sqlite3')
    assert store.retire_unfinished() == 0
    assert not store.path.parent.exists()


def test_lifecycle_shutdown_never_reconciles_or_migrates(tmp_path, monkeypatch):
    import quant_brain.core.research_service as module
    store = ResearchStore(tmp_path / 'history.sqlite3')
    job = store.create('alice', 'Synthetic history', ['EXAMPLE.NS'], 'quick')
    before = store.get('alice', job['id'])
    monkeypatch.setattr(module, '_service', ResearchService(store))
    messages = iter([{'type': 'lifespan.startup'}, {'type': 'lifespan.shutdown'}])
    sent = []
    async def receive():
        return next(messages)
    async def send(message):
        sent.append(message)
    async def wrapped(scope, receive, send):
        assert (await receive())['type'] == 'lifespan.startup'
        await send({'type': 'lifespan.startup.complete'})
        assert (await receive())['type'] == 'lifespan.shutdown'
        await send({'type': 'lifespan.shutdown.complete'})
    asyncio.run(ResearchLifecycle(wrapped)({'type': 'lifespan'}, receive, send))
    assert len(sent) == 2 and module._service is None
    assert store.get('alice', job['id']) == before
