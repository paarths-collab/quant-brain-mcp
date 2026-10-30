"""Independent integration regressions for owned processing and observation time."""
import base64
import hashlib
import json
from datetime import datetime, timezone

import pytest

from quant_brain.core.fact_store import FactStoreError
from quant_brain.core.filing_documents import FilingDocuments
from quant_brain.core.filing_monitor import FilingMonitor
from quant_brain.core.financial_facts import InsufficientEvidence, ProviderUnavailable
from tests.test_filing_pdf_worker import statement_pdf

OWNER = 'review-owner'
ENTITY = 'IN:DEMO'
METADATA = {'market': 'IN', 'entity_id': ENTITY, 'entity_name': 'Demo Corp',
            'available_at': '2025-05-01T00:00:00Z'}
CUTOFF = '2026-01-01T00:00:00Z'
FEED = 'https://www.bseindia.com/feed.xml'
URL = 'https://www.bseindia.com/annual-report.pdf'


def processing(tmp_path, monkeypatch, *, rewrite=True):
    service = FilingDocuments(tmp_path / 'research.sqlite3')
    original, derived = statement_pdf(), statement_pdf() + b'\n% synthetic rewrite\n'
    def fake_process(body, **options):
        result = {'status': 'needs_review', 'original_sha256': hashlib.sha256(body).hexdigest(),
                  'ocr_candidates': [{'page': 1, 'text': 'UNTRUSTED OCR REVENUE 999999', 'status': 'needs_review'}],
                  'warnings': ['Synthetic preprocessing boundary; parser is real.']}
        if rewrite:
            result.update(derived_pdf=derived, derived_sha256=hashlib.sha256(derived).hexdigest())
        return result
    monkeypatch.setattr('quant_brain.core.filing_documents.preprocess_pdf', fake_process)
    receipt = service.preprocess_filing(OWNER, ENTITY, base64.b64encode(original).decode(), repair=rewrite, ocr=True)
    return service, receipt


def test_processing_is_owner_scoped_and_ocr_only_cannot_be_imported(tmp_path, monkeypatch):
    service, receipt = processing(tmp_path, monkeypatch, rewrite=False)
    key = receipt['processing_id']
    with pytest.raises(InsufficientEvidence):
        service.get_preprocessed_filing('another-owner', key)
    with pytest.raises(InsufficientEvidence):
        service.ingest_preprocessed_filing('another-owner', key, METADATA, CUTOFF, reviewed=True)
    with pytest.raises(InsufficientEvidence, match='OCR'):
        service.ingest_preprocessed_filing(OWNER, key, METADATA, CUTOFF, reviewed=True)
    assert service.store.list_facts(OWNER) == []


def test_receipt_metadata_tamper_is_rejected(tmp_path, monkeypatch):
    service, receipt = processing(tmp_path, monkeypatch)
    with service.store._connection() as db:
        row = db.execute('SELECT payload FROM processed_filings WHERE owner=? AND id=?', (OWNER, receipt['processing_id'])).fetchone()
        payload = json.loads(row['payload'])
        payload['original_sha256'] = '0' * 64
        db.execute('UPDATE processed_filings SET payload=? WHERE owner=? AND id=?',
                   (json.dumps(payload), OWNER, receipt['processing_id']))
    with pytest.raises(FactStoreError):
        service.get_preprocessed_filing(OWNER, receipt['processing_id'])


@pytest.mark.parametrize('archive_field', ['original_archive_id', 'derived_archive_id'])
def test_ingestion_requires_intact_original_and_derived_archives(tmp_path, monkeypatch, archive_field):
    service, receipt = processing(tmp_path, monkeypatch)
    with service.store._connection() as db:
        db.execute('UPDATE filing_originals_v2 SET body=? WHERE owner=? AND id=?',
                   (b'%PDF-corrupt', OWNER, receipt[archive_field]))
    with pytest.raises(FactStoreError):
        service.ingest_preprocessed_filing(OWNER, receipt['processing_id'], METADATA, CUTOFF, reviewed=True)
    assert service.store.list_facts(OWNER) == []


def test_reviewed_rewrite_import_retains_provenance_without_ocr_values(tmp_path, monkeypatch):
    service, receipt = processing(tmp_path, monkeypatch)
    key = receipt['processing_id']
    with pytest.raises(ValueError, match='reviewed'):
        service.ingest_preprocessed_filing(OWNER, key, METADATA, CUTOFF)
    first = service.ingest_preprocessed_filing(OWNER, key, METADATA, CUTOFF, reviewed=True)['imports'][0]
    assert first['preprocessing']['original_sha256'] == receipt['original_sha256']
    assert first['preprocessing']['derived_sha256'] == receipt['derived_sha256']
    assert first['preprocessing']['processing_id'] == key
    assert {str(f.value) for f in service.store.list_facts(OWNER)} == {'100', '120'}
    ids = first['fact_ids']
    second = service.ingest_preprocessed_filing(OWNER, key, METADATA, CUTOFF, reviewed=True)['imports'][0]
    assert second['duplicate'] and second['fact_ids'] == ids
    assert len(service.store.list_facts(OWNER)) == 2
    assert service.store.list_facts('another-owner') == []


def setup_feed(tmp_path, monkeypatch):
    monitor = FilingMonitor(tmp_path / 'research.sqlite3')
    monitor.configure_filing_feed(OWNER, ENTITY, 'Demo Corp', 'IN', FEED)
    body = f'''<rss><channel><item><title>Demo Corp annual report</title><link>{URL}</link>
      <pubDate>Thu, 01 May 2025 12:00:00 GMT</pubDate></item></channel></rss>'''.encode()
    monkeypatch.setattr('quant_brain.core.filing_discovery.fetch_filing_result', lambda *a, **kw: (body, FEED))
    monkeypatch.setattr('quant_brain.core.filing_retrieval.fetch_filing_result', lambda url, **kw: (statement_pdf(), url))
    return monitor


def test_fresh_feed_facts_are_not_backdated_and_repeat_import_is_stable(tmp_path, monkeypatch):
    monitor = setup_feed(tmp_path, monkeypatch)
    before = datetime.now(timezone.utc)
    first = monitor.sync_company_filings(OWNER, ENTITY)
    facts = monitor.store.list_facts(OWNER)
    assert facts and all(f.available_at >= before for f in facts)
    ids = sorted(f.id for f in facts)
    first_times = [f.available_at for f in facts]
    second = monitor.sync_company_filings(OWNER, ENTITY)
    assert second['updated_fact_ids'] == []
    assert sorted(f.id for f in monitor.store.list_facts(OWNER)) == ids
    assert [f.available_at for f in monitor.store.list_facts(OWNER)] == first_times
    assert first['imports'][0]['discovery_evidence']['published_at'].startswith('2025-05-01')
    with pytest.raises(ProviderUnavailable):
        monitor.sync_company_filings(OWNER, ENTITY, CUTOFF)
    assert sorted(f.id for f in monitor.store.list_facts(OWNER)) == ids


def test_duplicate_catalog_batch_is_atomic(tmp_path):
    monitor = FilingMonitor(tmp_path / 'research.sqlite3')
    record = {'entity_id': ENTITY, 'entity_name': 'Demo Corp', 'market': 'IN'}
    with pytest.raises(ValueError, match='duplicate'):
        monitor.register_companies(OWNER, [record, record])
    assert monitor.search_companies(OWNER)['coverage_count'] == 0
    monitor.register_companies(OWNER, [record])
    monitor.register_companies(OWNER, [record])
    assert monitor.search_companies(OWNER)['coverage_count'] == 1


def test_empty_feed_is_a_bounded_no_update_check_not_a_provider_outage(tmp_path,monkeypatch):
    monitor=FilingMonitor(tmp_path/'research.sqlite3')
    monitor.configure_filing_feed(OWNER,ENTITY,'Demo Corp','IN',FEED)
    monkeypatch.setattr('quant_brain.core.filing_discovery.fetch_filing_result',lambda *a,**kw:(b'<rss><channel></channel></rss>',FEED))
    result=monitor.sync_company_filings(OWNER,ENTITY)
    assert result['source_check']['status']=='checked_no_updates'
    assert result['imports']==[] and result['updated_fact_ids']==[] and result['thesis_updates']==[]
    assert monitor.store.list_facts(OWNER)==[]
