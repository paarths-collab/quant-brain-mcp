"""Historical service reads are owner scoped and do not mutate or execute."""
import sqlite3

import pytest

from quant_brain.core.research_service import ResearchService
from quant_brain.core.research_store import ResearchStore
from tests.research_report_fixtures import historical_report


@pytest.fixture
def service(tmp_path):
    def forbidden(*args):
        pytest.fail('retired runtime or resolver invoked')
    class Resolver:
        check = forbidden
    return ResearchService(ResearchStore(tmp_path / 'jobs.sqlite3'), forbidden, instrument_resolver=Resolver())


@pytest.mark.parametrize('method,args', [('start', ('Review', ['EXAMPLE.NS']))])
def test_execution_controls_are_explicitly_retired_without_creating_database(service, method, args):
    result = getattr(service, method)('alice', *args)
    assert result['code'] == 'legacy_runtime_retired' and result['status'] == 'retired'
    assert 'retired' in result['error']
    assert not service.store.path.exists()


@pytest.mark.parametrize('method,args', [('start', ('Review', [])), ('cancel', ('j',)), ('status', ('j',)), ('report', ('j',))])
def test_all_service_operations_require_owner(service, method, args):
    with pytest.raises(ValueError, match='Authentication required'):
        getattr(service, method)('', *args)
    assert not service.store.path.exists()


def test_missing_historical_reads_do_not_initialize_database(service):
    assert service.status('alice', 'missing') == {'error': 'Research job not found'}
    assert service.report('alice', 'missing') == {'error': 'Research job not found'}
    assert not service.store.path.exists()
    assert not service.store.path.parent.joinpath('jobs.sqlite3.worker.lock').exists()


def test_completed_report_is_returned_verbatim_and_isolated(service):
    job = service.store.create('alice', 'Synthetic history', ['EXAMPLE.NS'], 'quick')
    report = historical_report()
    service.store.event('alice', job['id'], 'auditor', {'status': 'completed', 'historical': True})
    service.store.update('alice', job['id'], status='completed', stage='completed', report=report)
    before = service.store.get('alice', job['id'])
    assert service.report('alice', job['id']) == {'id': job['id'], 'status': 'completed', 'report': report, 'events': before['events']}
    assert service.status('bob', job['id']) == {'error': 'Research job not found'}
    assert service.report('bob', job['id']) == {'error': 'Research job not found'}
    service.cancel('alice', job['id'])
    service.close()
    assert service.store.get('alice', job['id']) == before


@pytest.mark.parametrize('status', ['queued', 'running', 'failed', 'cancelled'])
def test_noncompleted_reads_do_not_reconcile_jobs(service, status, monkeypatch):
    job = service.store.create('alice', 'Synthetic history', ['EXAMPLE.NS'], 'quick')
    if status != 'queued':
        service.store.update('alice', job['id'], status=status, stage=status)
    before = service.store.get('alice', job['id'])
    monkeypatch.setattr(service.store, '_connection', lambda: pytest.fail('read used mutable database connection'))
    monkeypatch.setattr(service.store, 'recover_interrupted', lambda: pytest.fail('read recovered worker'))
    monkeypatch.setattr(service.store, 'retire_unfinished', lambda: pytest.fail('read ran migration'))
    assert service.status('alice', job['id'])['status'] == status
    assert service.report('alice', job['id']) == {'status': status, 'stage': status, 'error': None, 'report': None, 'execution_active': False, 'migration_required': status in {'queued', 'running'}}
    service.close()
    assert service.store.get('alice', job['id']) == before


def test_historical_reads_use_sqlite_read_only_mode(service, monkeypatch):
    job = service.store.create('alice', 'Synthetic history', ['EXAMPLE.NS'], 'quick')
    connect = sqlite3.connect
    seen = []
    def checked(path, *args, **kwargs):
        assert path.endswith('?mode=ro') and kwargs['uri'] is True
        seen.append(path)
        connection = connect(path, *args, **kwargs)
        with pytest.raises(sqlite3.OperationalError, match='readonly'):
            connection.execute('DELETE FROM research_jobs')
        return connection
    monkeypatch.setattr(sqlite3, 'connect', checked)
    service.status('alice', job['id'])
    service.report('alice', job['id'])
    assert len(seen) == 2


def test_historical_access_ignores_retired_enablement_flag(monkeypatch, tmp_path):
    import quant_brain.core.research_service as module
    monkeypatch.delenv('QUANT_RESEARCH_ENABLED', raising=False)
    monkeypatch.setenv('QUANT_RESEARCH_DB', str(tmp_path / 'history.sqlite3'))
    monkeypatch.setattr(module, '_service', None)
    assert module.get_research_service().status('alice', 'missing') == {'error': 'Research job not found'}
    assert not (tmp_path / 'history.sqlite3').exists()


def test_retired_cancel_checks_historical_owner(service):
    job = service.store.create('alice', 'Synthetic history', ['EXAMPLE.NS'], 'quick')
    assert service.cancel('bob', job['id']) == service.cancel('bob', 'missing') == {'error': 'Research job not found'}
    result = service.cancel('alice', job['id'])
    assert result['code'] == 'legacy_runtime_retired' and result['legacy_job_status'] == 'queued'
    status = service.status('alice', job['id'])
    assert status['migration_required'] and not status['execution_active']
