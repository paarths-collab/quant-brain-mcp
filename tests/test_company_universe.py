from datetime import datetime, timezone
import pytest

from quant_brain.core.company_universe import CompanyUniverse
from quant_brain.core.fact_store import FactStoreError
from tests.test_fact_store import make_fact


def company(entity_id, name='Alpha Limited', market='IN'):
    return {'entity_id': entity_id, 'entity_name': name, 'market': market}


def test_batch_validation_atomic_capacity_and_owners(tmp_path):
    service = CompanyUniverse(tmp_path/'db')
    with pytest.raises(ValueError):
        service.register_many('alice', [company('IN:1'), company('US:2')])
    assert service.search('alice')['coverage_count'] == 0
    service.register_many('alice', [company('IN:1'), company('IN:2', 'Beta Limited')])
    service.register_many('bob', [company('IN:3')])
    assert service.search('alice')['coverage_count'] == 2
    assert service.search('bob')['coverage_count'] == 1
    service.MAX_ISSUERS = 3
    with pytest.raises(ValueError, match='limit'):
        service.register_many('alice', [company('IN:4'), company('IN:5')])
    assert service.search('alice')['coverage_count'] == 2


def test_register_in_follows_caller_transaction(tmp_path):
    service = CompanyUniverse(tmp_path/'db')
    with pytest.raises(RuntimeError):
        with service.store._connection() as db:
            service._schema(db)
            db.execute('BEGIN IMMEDIATE')
            service.register_in(db, 'alice', 'IN:1', 'Alpha Limited', 'IN')
            raise RuntimeError('rollback')
    assert service.search('alice')['coverage_count'] == 0


def test_ready_requires_valid_available_valued_fact_and_period(tmp_path):
    service = CompanyUniverse(tmp_path/'db')
    service.register('alice','IN:1','Alpha Limited','IN')
    service.register('bob','IN:1','Alpha Limited','IN')
    store = service.store
    store.add_fact('alice', make_fact('missing', entity_id='IN:1', value=None, missing_reason='not reported', raw_value='', available_at=datetime(2025,5,1,tzinfo=timezone.utc)))
    store.add_fact('alice', make_fact('unknown', entity_id='IN:1', available_at=None))
    store.add_fact('alice', make_fact('future', entity_id='IN:1', available_at=datetime(2099,5,1,tzinfo=timezone.utc)))
    assert not service.search('alice')['issuers'][0]['ready']
    store.add_fact('alice', make_fact('known', entity_id='IN:1', available_at=datetime(2025,5,1,tzinfo=timezone.utc)))
    assert service.search('alice', as_of='2025-04-01T00:00:00Z')['stored_facts_ready_count'] == 0
    assert service.search('alice', as_of='2025-06-01T00:00:00Z')['issuers'][0]['stored_fact_count'] == 1
    assert service.search('bob')['stored_facts_ready_count'] == 0
    with store._connection() as db:
        db.execute("UPDATE facts SET metric='wrong' WHERE owner='alice' AND id='known'")
    with pytest.raises(FactStoreError):
        service.search('alice')
