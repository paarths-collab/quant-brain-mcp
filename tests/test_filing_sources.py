"""Recovery and immutable-source controls with invented provider responses."""
import json

import pytest

from quant_brain.core.filing_monitor import FilingMonitor
from quant_brain.core.financial_facts import ProviderUnavailable, InsufficientEvidence
from scripts.demos.demo_filing_reliability import run_demo, synthetic_body, ENTITY, OWNER, ASOF, ACCESSION, URLS


def doc(url=URLS[1]):
    return dict(market='US',entity_id=ENTITY,entity_name='Synthetic Demo Corporation',url=url,
                accession=ACCESSION,available_at='2025-05-02T04:00:00Z',expected_period_end='2025-03-31')


def offline(*args, **kwargs):
    raise ProviderUnavailable('Synthetic outage')


def test_offline_fallback_outage_recovery(tmp_path):
    result = run_demo(tmp_path/'research.sqlite3')
    assert result['initial_check'] == 'partial'
    assert result['outage_check'] == 'cached_only'
    assert result['recovery_check'] == 'partial'


def test_source_config_isolation_identity_and_reviewed_urls(tmp_path):
    monitor = FilingMonitor(tmp_path/'research.sqlite3')
    monitor.configure_filing_sources(OWNER,ENTITY,[doc()])
    assert monitor.get_filing_source_status('other',ENTITY)['documents'] == []
    for changed in [dict(url='https://127.0.0.1/private'),dict(entity_id='US:0000000002'),dict(expected_period_end=None),dict(available_at=None)]:
        with pytest.raises(ValueError):
            monitor.configure_filing_sources(OWNER,ENTITY,[{**doc(),**changed}])
    assert monitor.configure_filing_sources(OWNER,ENTITY,[])['documents'] == []


def test_changed_rolling_report_is_refused_until_metadata_review(tmp_path,monkeypatch):
    monitor = FilingMonitor(tmp_path/'research.sqlite3')
    monitor.configure_filing_sources(OWNER,ENTITY,[doc()])
    monkeypatch.setattr('quant_brain.core.filing_monitor._sec_get',offline)
    body = [synthetic_body()]
    monkeypatch.setattr('quant_brain.core.filing_retrieval.fetch_filing_result',lambda url,**kw:(body[0],url))
    first = monitor.sync_company_filings(OWNER,ENTITY,ASOF)
    baseline = [f.id for f in monitor.store.list_facts(OWNER)]
    changed = json.loads(body[0]); changed['facts']['us-gaap']['Revenues']['units']['USD'][0]['val'] = 999
    body[0] = json.dumps(changed).encode()
    with pytest.raises(ProviderUnavailable): monitor.sync_company_filings(OWNER,ENTITY,ASOF)
    assert baseline == [f.id for f in monitor.store.list_facts(OWNER)]
    assert monitor.get_filing_source_status(OWNER,ENTITY)['last_check']['status'] == 'failed'
    # Extraction options are not a new publication vintage.
    monitor.configure_filing_sources(OWNER,ENTITY,[{**doc(),'pages':[1]}])
    with pytest.raises(ProviderUnavailable): monitor.sync_company_filings(OWNER,ENTITY,ASOF)
    # A deliberately reviewed revision has a new, explicit publication date.
    monitor.configure_filing_sources(OWNER,ENTITY,[{**doc(),'available_at':'2025-06-01T00:00:00Z'}])
    revised = monitor.sync_company_filings(OWNER,ENTITY,ASOF)
    assert revised['updated_fact_ids']
    assert first['imports'][0]['source_receipt']['sha256'] != revised['imports'][0]['source_receipt']['sha256']


def test_http200_error_document_does_not_stop_next_source(tmp_path,monkeypatch):
    monitor = FilingMonitor(tmp_path/'research.sqlite3')
    monitor.configure_filing_sources(OWNER,ENTITY,[doc(URLS[0]),doc()])
    monkeypatch.setattr('quant_brain.core.filing_monitor._sec_get',offline)
    monkeypatch.setattr('quant_brain.core.filing_retrieval.fetch_filing_result',lambda url,**kw:(b'<html>Service unavailable</html>' if url==URLS[0] else synthetic_body(),url))
    result = monitor.sync_company_filings(OWNER,ENTITY,ASOF)
    assert result['updated_fact_ids']
    assert result['source_check']['status'] == 'partial'
    assert len(result['imports']) == 1
    archive = result['imports'][0]['source_receipt']['archive_id']
    assert monitor.get_filing_original(OWNER,ENTITY,archive)['hash_verified']
    with pytest.raises(InsufficientEvidence): monitor.get_filing_original('other',ENTITY,archive)


def test_period_pin_rejects_a_different_report_before_writing(tmp_path,monkeypatch):
    monitor = FilingMonitor(tmp_path/'research.sqlite3')
    monitor.configure_filing_sources(OWNER,ENTITY,[{**doc(),'expected_period_end':'2025-06-30','available_at':'2025-08-01T00:00:00Z'}])
    monkeypatch.setattr('quant_brain.core.filing_monitor._sec_get',offline)
    monkeypatch.setattr('quant_brain.core.filing_retrieval.fetch_filing_result',lambda url,**kw:(synthetic_body(),url))
    with pytest.raises(ProviderUnavailable): monitor.sync_company_filings(OWNER,ENTITY,ASOF)
    assert not monitor.store.list_facts(OWNER)
