#!/usr/bin/env python3
"""Offline, labelled synthetic demonstration of filing fallback, outage and recovery."""
from __future__ import annotations

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from quant_brain.core.filing_monitor import FilingMonitor
from quant_brain.core.financial_facts import ProviderUnavailable
from quant_brain.core.filing_fetch import FilingHTTPError

ENTITY = 'US:0000000001'
OWNER = 'synthetic-reliability-demo'
ASOF = '2025-12-01T00:00:00Z'
ACCESSION = '0000000001-25-000001'
URLS = ['https://www.microsoft.com/synthetic-demo-primary.json',
        'https://www.apple.com/synthetic-demo-secondary.json']


def synthetic_body():
    return json.dumps({'cik': 1, 'entityName': 'Synthetic Demo Corporation', 'facts': {'us-gaap': {
        'Revenues': {'units': {'USD': [{'start': '2025-01-01', 'end': '2025-03-31', 'val': 100,
            'accn': ACCESSION, 'form': '10-Q', 'filed': '2025-05-01'}]}}}}}).encode()


def run_demo(path):
    monitor = FilingMonitor(path)
    documents = [dict(market='US', entity_id=ENTITY, entity_name='Synthetic Demo Corporation',
        url=url, accession=ACCESSION, available_at='2025-05-02T04:00:00Z',
        expected_period_end='2025-03-31') for url in URLS]
    monitor.configure_filing_sources(OWNER, ENTITY, documents)
    mode = ['online']
    def download(url, **_):
        if mode[0] == 'offline':
            raise ProviderUnavailable('Synthetic network outage')
        if url == URLS[0]:
            raise FilingHTTPError(503)
        return synthetic_body(), url
    def sec_unavailable(*_):
        raise ProviderUnavailable('Synthetic unavailable primary')
    with patch('quant_brain.core.filing_monitor._sec_get', sec_unavailable), patch('quant_brain.core.filing_retrieval.fetch_filing_result', download), patch('quant_brain.core.filing_retrieval.time.sleep'):
        first = monitor.sync_company_filings(OWNER, ENTITY, ASOF)
        original = first['imports'][0]['source_receipt']
        before = monitor.get_filing_source_status(OWNER, ENTITY)
        fact_ids = [f.id for f in monitor.store.list_facts(OWNER)]
        mode[0] = 'offline'
        cached = monitor.sync_company_filings(OWNER, ENTITY, ASOF, allow_cached=True)
        after = monitor.get_filing_source_status(OWNER, ENTITY)
        assert cached['source_check']['status'] == 'cached_only'
        assert cached['updated_fact_ids'] == [] and cached['thesis_updates'] == []
        assert before['last_successful_live_check_at'] == after['last_successful_live_check_at']
        assert fact_ids == [f.id for f in monitor.store.list_facts(OWNER)]
        assert monitor.get_filing_original(OWNER, ENTITY, original['archive_id'])['hash_verified']
        mode[0] = 'online'
        recovered = monitor.sync_company_filings(OWNER, ENTITY, ASOF)
        assert recovered['imports'][0]['duplicate']
        assert not recovered['updated_fact_ids']
    return {'synthetic': True, 'network_requests': 0, 'initial_check': first['source_check']['status'],
            'outage_check': cached['source_check']['status'], 'recovery_check': recovered['source_check']['status'],
            'original_hash_verified': True, 'unchanged_facts': True,
            'cache_did_not_advance_live_check': True,
            'warnings': ['Invented responses only. This demonstrates failure handling, not live provider access.']}


def main():
    with TemporaryDirectory(prefix='quant-reliability-') as directory:
        result = run_demo(Path(directory) / 'research.sqlite3')
    print(json.dumps(result, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
