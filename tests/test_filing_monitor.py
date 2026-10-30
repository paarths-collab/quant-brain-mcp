"""Offline filing monitor integration with synthetic SEC responses."""
import base64
import json

import pytest

from quant_brain.core.filing_monitor import FilingMonitor
from quant_brain.core.financial_facts import InsufficientEvidence

OWNER = 'alice'
ENTITY = 'US:0000000001'
CUTOFF = '2025-12-01T00:00:00+00:00'
A1 = '0000000001-25-000001'
A2 = '0000000001-25-000002'


def companyfacts():
    records = [
        dict(start='2025-01-01', end='2025-03-31', val=100, accn=A1, form='10-Q', filed='2025-05-01'),
        dict(start='2025-04-01', end='2025-06-30', val=70, accn=A2, form='10-Q', filed='2025-08-01'),
    ]
    return dict(cik=1, entityName='Demo Corp', facts={'us-gaap': {'Revenues': {'units': {'USD': records}}}})


def document(accession):
    return {'market': 'US', 'entity_id': ENTITY, 'entity_name': 'Demo Corp', 'accession': accession,
            'source_url': 'https://data.sec.gov/api/xbrl/companyfacts/CIK0000000001.json',
            'content_base64': base64.b64encode(json.dumps(companyfacts()).encode()).decode()}


def setup_thesis(monitor):
    first = monitor.ingest_company_filings(OWNER, [document(A1)], CUTOFF)
    fact_id = first['updated_fact_ids'][0]
    rule = {'id': 'revenue', 'label': 'Revenue retained', 'baseline_fact_id': fact_id,
            'measure': 'pct_change', 'operator': 'gte', 'threshold': '-10'}
    thesis = monitor.theses.create_thesis(OWNER, ENTITY, 'Revenue thesis', 'Revenue remains resilient', [rule], CUTOFF)
    return fact_id, thesis['thesis']['id']


def test_ingest_updates_thesis_and_duplicate_is_idempotent(tmp_path):
    monitor = FilingMonitor(tmp_path / 'research.db')
    baseline, thesis_id = setup_thesis(monitor)
    update = monitor.ingest_company_filings(OWNER, [document(A2)], CUTOFF)
    assert update['updated_fact_ids']
    assert update['thesis_updates'][0]['status'] == 'breached'
    state = monitor.theses.get_thesis(OWNER, thesis_id)
    row = state['latest']['report']['assumptions'][0]
    assert row['baseline_fact_id'] == baseline
    assert row['observed_fact_id'] in update['updated_fact_ids']
    assert all(e['snapshot']['id'] == e['fact']['source_id'] for e in row['evidence'])
    retry = monitor.ingest_company_filings(OWNER, [document(A2)], CUTOFF)
    assert retry['imports'][0]['duplicate']
    assert not retry['updated_fact_ids']
    assert len(monitor.theses.get_thesis(OWNER, thesis_id)['checkpoints']) == 1


def test_cutoff_excludes_future_disclosure(tmp_path):
    monitor = FilingMonitor(tmp_path / 'research.db')
    with pytest.raises(InsufficientEvidence):
        monitor.ingest_company_filings(OWNER, [document(A2)], '2025-07-01T00:00:00+00:00')
    assert not monitor.store.list_facts(OWNER)


def test_sec_discovery_and_retry_without_network(tmp_path, monkeypatch):
    monitor = FilingMonitor(tmp_path / 'research.db')
    _, thesis_id = setup_thesis(monitor)
    submissions = {'cik': '1', 'filings': {'recent': {'form': ['10-Q'], 'accessionNumber': [A2], 'filingDate': ['2025-08-01']}}}
    calls = []
    def fake_sec(path):
        calls.append(path)
        return json.dumps(submissions if '/submissions/' in path else companyfacts()).encode()
    monkeypatch.setattr('quant_brain.core.filing_monitor._sec_get', fake_sec)
    first = monitor.sync_company_filings(OWNER, ENTITY, CUTOFF)
    assert first['discovery']['selected_accessions'] == [A2]
    assert first['updated_fact_ids']
    assert first['thesis_updates'][0]['status'] == 'breached'
    second = monitor.sync_company_filings(OWNER, ENTITY, CUTOFF)
    assert not second['updated_fact_ids']
    assert second['imports'][0]['duplicate']
    assert len(monitor.theses.get_thesis(OWNER, thesis_id)['checkpoints']) == 1
    assert len(calls) == 4


def test_watch_owner_isolation_and_failure_preserves_evidence(tmp_path, monkeypatch):
    monitor = FilingMonitor(tmp_path / 'research.db')
    baseline, thesis_id = setup_thesis(monitor)
    monitor.watch_company_filings(OWNER, ENTITY, thesis_id)
    assert monitor.list_filing_watches('other')['watches'] == []
    with pytest.raises(InsufficientEvidence):
        monitor.watch_company_filings('other', ENTITY, thesis_id)
    def offline(_path):
        raise RuntimeError('simulated unavailable provider')
    monkeypatch.setattr('quant_brain.core.filing_monitor._sec_get', offline)
    assert monitor.poll_filing_watches('other', CUTOFF)['checked_count'] == 0
    result = monitor.poll_filing_watches(OWNER, CUTOFF)
    assert result['results'][0]['status'] == 'failed'
    watch = monitor.list_filing_watches(OWNER)['watches'][0]
    assert watch['lease_until'] is None
    assert watch['last_result']['status'] == 'failed'
    assert monitor.store.get_fact(OWNER, baseline)
    assert monitor.store.get_fact('other', baseline) is None
    assert not monitor.theses.get_thesis(OWNER, thesis_id)['checkpoints']

def test_partial_import_updates_successes(tmp_path, monkeypatch):
    from quant_brain.core.filing_monitor import FilingMonitor
    from quant_brain.core.financial_facts import InsufficientEvidence
    m=FilingMonitor(tmp_path/'db')
    def ingest(owner, doc, as_of):
        if doc=='bad': raise InsufficientEvidence('bad filing')
        return {'entity_id':'A','fact_ids':['f'], 'duplicate':False}
    monkeypatch.setattr(m,'_import',ingest)
    monkeypatch.setattr(m,'_update_theses',lambda owner,entity,as_of:[{'thesis_id':'t','status':'breached'}])
    result=m.ingest_company_filings('a',['good','bad'],'2024-01-01T00:00:00Z')
    assert result['failures']==[{'index':1,'reason':'bad filing'}]
    assert result['thesis_updates'][0]['status']=='breached'
    with pytest.raises(InsufficientEvidence): m.ingest_company_filings('a',['bad'],'2024-01-01T00:00:00Z')

def test_poll_lease_loss_and_interruption(tmp_path, monkeypatch):
    from quant_brain.core.filing_monitor import FilingMonitor
    m=FilingMonitor(tmp_path/'db')
    with m.store._connection() as db:
        m._schema(db)
        db.execute("INSERT INTO desk_watches VALUES (?,?,?,?,?,?,NULL,NULL)",('a','w','US:0000000001','t',60,'2020-01-01T00:00:00+00:00'))
    def lost(*args):
        with m.store._connection() as db: db.execute("UPDATE desk_watches SET lease_until='other' WHERE id='w'")
        return {'updated_fact_ids':[], 'thesis_updates':[], 'discovery':{}}
    monkeypatch.setattr(m,'sync_company_filings',lost)
    result=m.poll_filing_watches('a','2024-01-01T00:00:00Z')
    assert result['results'][0]['status']=='lease_lost'
    with m.store._connection() as db: db.execute("UPDATE desk_watches SET lease_until=NULL WHERE id='w'")
    def interrupt(*args): raise KeyboardInterrupt()
    monkeypatch.setattr(m,'sync_company_filings',interrupt)
    with pytest.raises(KeyboardInterrupt): m.poll_filing_watches('a','2024-01-01T00:00:00Z')
    assert m.list_filing_watches('a')['watches'][0]['lease_until'] is None
