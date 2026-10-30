#!/usr/bin/env python3
"""Labelled synthetic discovery-to-thesis and backup-recovery journey, no model/network."""
import json
from datetime import datetime,timezone
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[2] / "src"))
from quant_brain.core.filing_monitor import FilingMonitor
from quant_brain.core.financial_facts import ProviderUnavailable
from quant_brain.core.research_backup import create_backup,restore_backup,verify_backup


def body(quarter,value):
    start,end=('2025-01-01','2025-03-31') if quarter==1 else ('2025-04-01','2025-06-30')
    return f'''<html><xbrli:context id="q"><xbrli:entity><xbrli:identifier>1</xbrli:identifier></xbrli:entity>
    <xbrli:period><xbrli:startdate>{start}</xbrli:startdate><xbrli:enddate>{end}</xbrli:enddate></xbrli:period></xbrli:context>
    <xbrli:unit id="usd"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>
    <ix:nonnumeric name="dei:EntityRegistrantName">Synthetic Research Corporation</ix:nonnumeric>
    <ix:nonnumeric name="dei:DocumentFiscalYearFocus">2025</ix:nonnumeric>
    <ix:nonfraction name="us-gaap:Revenues" contextref="q" unitref="usd">{value}</ix:nonfraction></html>'''.encode()


def run_demo(directory):
    root=Path(directory); monitor=FilingMonitor(root/'research.sqlite3')
    owner='synthetic-selfhost'; entity='US:0000000001'
    feed='https://www.microsoft.com/synthetic-research-feed.xml'
    state=[1]
    def document_url(): return f'https://www.microsoft.com/synthetic-q{state[0]}.htm'
    def feed_fetch(*args,**kwargs):
        data=f'<rss><channel><item><title>Synthetic Research Corporation quarterly financial results</title><link>{document_url()}</link><pubDate>Thu, 01 Jan 2026 12:00:00 GMT</pubDate></item></channel></rss>'.encode()
        return data,feed
    def report_fetch(url,**kwargs): return body(state[0],100 if state[0]==1 else 70),url
    def primary_down(*args): raise ProviderUnavailable('Synthetic primary outage')
    monitor.configure_filing_feed(owner,entity,'Synthetic Research Corporation','US',feed)
    with patch('quant_brain.core.filing_discovery.fetch_filing_result',feed_fetch),patch('quant_brain.core.filing_retrieval.fetch_filing_result',report_fetch),patch('quant_brain.core.filing_monitor._sec_get',primary_down):
        first=monitor.sync_company_filings(owner,entity)
        baseline=first['imports'][0]['fact_ids'][0]
        asof=datetime.now(timezone.utc).isoformat()
        thesis=monitor.theses.create_thesis(owner,entity,'Synthetic revenue resilience','Illustrative only',[
            dict(id='growth',label='Revenue change',baseline_fact_id=baseline,measure='pct_change',operator='gte',threshold='-10')],asof)
        tid=thesis['thesis']['id']
        state[0]=2
        second=monitor.sync_company_filings(owner,entity)
        assert second['thesis_updates'][0]['status']=='breached'
        repeated=monitor.sync_company_filings(owner,entity)
        assert repeated['updated_fact_ids']==[]
        screen=monitor.screen_universe(owner,[dict(id='r',metric='revenue',operator='gte',threshold='50',period='quarterly',currency='USD')],datetime.now(timezone.utc).isoformat())
        assert screen['companies'][0]['status']=='pass'
    archive=root/'backup.zip'; restored=root/'restored.sqlite3'
    manifest=create_backup(root/'research.sqlite3',archive)
    assert manifest==verify_backup(archive)
    restore_backup(archive,restored)
    recovered=FilingMonitor(restored)
    assert recovered.theses.get_thesis(owner,tid)['latest']['report']['status']=='breached'
    assert recovered.search_companies(owner)['stored_facts_ready_count']==1
    return {'synthetic':True,'model_calls':0,'network_requests':0,'automatic_feed_imports':True,
            'source_outage_visible':second['source_check']['status']=='partial',
            'thesis_status':'breached','repeat_import_idempotent':True,
            'catalog_screen':'pass','backup_verified_and_restored':True,
            'warnings':['Invented responses demonstrate execution and recovery, not live source coverage or investment results.']}


def main():
    with TemporaryDirectory(prefix='quant-selfhost-') as directory: result=run_demo(directory)
    print(json.dumps(result,indent=2));return 0


if __name__=='__main__': raise SystemExit(main())
