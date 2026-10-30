from datetime import datetime, timezone
import pytest
from quant_brain.core.financial_facts import FinancialFact, SourceSnapshot, InsufficientEvidence
from quant_brain.core.thesis_service import ThesisService


def test_durability_isolation_and_retries(tmp_path):
    path = tmp_path / 'db.sqlite'
    service = ThesisService(path)
    source = SourceSnapshot(id='s', provider='test', retrieved_at=datetime(2025, 1, 1, tzinfo=timezone.utc))
    service.store.add_snapshot('alice', source)
    def fact(fid, year):
        return FinancialFact(id=fid, entity_id='ACME', metric='revenue', metric_definition='revenue', value='100', scale='ones', kind='monetary', currency='USD', raw_value='100', raw_unit='USD', period_start=f'{year}-01-01', period_end=f'{year}-12-31', basis='consolidated', available_at=datetime(year+1, 1, 1, tzinfo=timezone.utc), source_id='s', source_locator='p1')
    for fid, year in [('base',2022),('new',2023)]: service.store.add_fact('alice', fact(fid, year))
    definition = service.create_thesis('alice','ACME','Thesis','Hypothesis',[{'id':'r','label':'Revenue','baseline_fact_id':'base','measure':'value','operator':'gte','threshold':'90'}], '2024-01-01T00:00:00Z')
    tid = definition['thesis']['id']
    with pytest.raises(InsufficientEvidence): service.get_thesis('bob', tid)
    first = service.evaluate_thesis('alice',tid,[{'assumption_id':'r','fact_id':'new'}], '2024-02-01T00:00:00Z')
    second = service.evaluate_thesis('alice',tid,[{'assumption_id':'r','fact_id':'missing'}], '2024-03-01T00:00:00Z')
    assert second['checkpoint']['report']['status'] == 'incomplete'
    retry = ThesisService(path).evaluate_thesis('alice',tid,[{'assumption_id':'r','fact_id':'new'}], '2024-02-01T00:00:00Z')
    assert retry['duplicate'] and retry['checkpoint'] == first['checkpoint']
    assert len(ThesisService(path).get_thesis('alice',tid)['checkpoints']) == 2
    with pytest.raises(ValueError): service.evaluate_thesis('alice',tid,[], '2024-03-01T00:00:00Z')


def setup_service(tmp_path):
    path = tmp_path / 'db.sqlite'
    svc = ThesisService(path)
    svc.store.add_snapshot('alice', SourceSnapshot(id='s', provider='test', retrieved_at=datetime(2024, 1, 1, tzinfo=timezone.utc)))
    def add(fid, year, available, value='100', owner='alice'):
        if owner != 'alice': svc.store.add_snapshot(owner, SourceSnapshot(id='s', provider='test', retrieved_at=datetime(2024, 1, 1, tzinfo=timezone.utc)))
        svc.store.add_fact(owner, FinancialFact(id=fid, entity_id='ACME', metric='revenue', metric_definition='revenue', value=value, scale='ones', kind='monetary', currency='USD', raw_value=value, raw_unit='USD', period_start=f'{year}-01-01', period_end=f'{year}-12-31', basis='consolidated', available_at=datetime.fromisoformat(available), source_id='s', source_locator='p1'))
    add('base', 2022, '2023-01-01T00:00:00+00:00')
    tid = svc.create_thesis('alice','ACME','Thesis','Hypothesis',[{'id':'r','label':'Revenue','baseline_fact_id':'base','measure':'value','operator':'gte','threshold':'90'}], '2024-01-01T00:00:00Z')['thesis']['id']
    return svc, tid, add


def test_revision_order_and_unknown_privacy(tmp_path):
    svc, tid, add = setup_service(tmp_path)
    add('new', 2023, '2024-01-15T00:00:00+00:00', '80')
    add('old_revision', 2023, '2024-01-10T00:00:00+00:00')
    add('later_revision', 2023, '2024-01-20T00:00:00+00:00')
    add('foreign', 2023, '2024-01-10T00:00:00+00:00', owner='bob')
    obs = lambda fid: [{'assumption_id':'r','fact_id':fid}]
    svc.evaluate_thesis('alice',tid,obs('new'),'2024-02-01T00:00:00Z')
    result = svc.evaluate_thesis('alice',tid,obs('foreign'),'2024-03-01T00:00:00Z')
    assert result['checkpoint']['report']['assumptions'][0]['reason'] == 'observation is missing'
    with pytest.raises(ValueError, match='later availability'):
        svc.evaluate_thesis('alice',tid,obs('old_revision'),'2024-04-01T00:00:00Z')
    assert svc.evaluate_thesis('alice',tid,obs('later_revision'),'2024-04-01T00:00:00Z')['checkpoint']['report']['status'] == 'holding'
    with pytest.raises(ValueError, match='backwards'):
        svc.evaluate_thesis('alice',tid,obs('base'),'2024-05-01T00:00:00Z')


@pytest.mark.parametrize('target', ['status', 'evidence', 'assumptions', 'definition'])
def test_corrupt_json_fails_closed(tmp_path, target):
    import json, sqlite3
    from quant_brain.core.thesis_service import ThesisStoreError
    svc, tid, add = setup_service(tmp_path)
    svc.evaluate_thesis('alice',tid,[], '2024-02-01T00:00:00Z')
    with sqlite3.connect(svc.store.path) as db:
        table = 'thesis_definitions' if target == 'definition' else 'thesis_checkpoints'
        payload = json.loads(db.execute(f'SELECT payload FROM {table}').fetchone()[0])
        if target == 'definition': payload['title'] = 'tampered'
        elif target == 'status': payload['report']['status'] = 'holding'
        elif target == 'evidence': payload['report']['assumptions'][0]['evidence'] = []
        else: payload['report']['assumptions'] = []
        db.execute(f'UPDATE {table} SET payload=?', (json.dumps(payload),))
    with pytest.raises(ThesisStoreError): svc.get_thesis('alice',tid)


def test_quotas_and_concurrent_append(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    svc, tid, _ = setup_service(tmp_path)
    monkeypatch.setattr(svc.store, 'MAX_THESES', 1)
    with pytest.raises(ValueError, match='limit'):
        svc.create_thesis('alice','ACME','Another','Hypothesis',[{'id':'r','label':'Revenue','baseline_fact_id':'base','measure':'value','operator':'gte','threshold':'90'}], '2024-01-01T00:00:00Z')
    def run(date):
        try: return svc.evaluate_thesis('alice',tid,[],date)
        except ValueError: return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(run,['2024-02-01T00:00:00Z','2024-03-01T00:00:00Z']))
    state = svc.get_thesis('alice',tid)
    assert state['checkpoints']
    monkeypatch.setattr(svc.store, 'MAX_CHECKPOINTS', len(state['checkpoints']))
    with pytest.raises(ValueError, match='limit'):
        svc.evaluate_thesis('alice',tid,[], '2024-04-01T00:00:00Z')
