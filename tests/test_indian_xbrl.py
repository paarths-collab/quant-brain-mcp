import pytest
from quant_brain.core.filing_parser import parse_filing
from quant_brain.core.financial_facts import InsufficientEvidence
from quant_brain.core.filing_discovery import FilingDiscovery

FEED = 'https://nsearchives.nseindia.com/content/RSS/Financial_Results.xml'

def document(start='2021-01-01', end='2021-03-31', declared='2021-01-01', segment='', unit='iso4217:INR'):
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:iso4217="http://www.xbrl.org/2003/iso4217" xmlns:f="http://www.bseindia.com/xbrl/fin/2020-03-31/in-bse-fin">
<xbrli:context id="c"><xbrli:entity><xbrli:identifier scheme="http://www.nseindia.com/NSESymbol">DEMO</xbrli:identifier></xbrli:entity><xbrli:period><xbrli:startDate>{start}</xbrli:startDate><xbrli:endDate>{end}</xbrli:endDate></xbrli:period>{segment}</xbrli:context>
<xbrli:unit id="u"><xbrli:measure>{unit}</xbrli:measure></xbrli:unit>
<f:NameOfTheCompany contextRef="c">Demo Industries Limited</f:NameOfTheCompany>
<f:DateOfStartOfReportingPeriod contextRef="c">{declared}</f:DateOfStartOfReportingPeriod><f:DateOfEndOfReportingPeriod contextRef="c">{end}</f:DateOfEndOfReportingPeriod>
<f:NatureOfReportStandaloneConsolidated contextRef="c">Consolidated</f:NatureOfReportStandaloneConsolidated>
<f:RevenueFromOperations contextRef="c" unitRef="u" decimals="-5">499725000.00</f:RevenueFromOperations>
</xbrli:xbrl>'''.encode()

def parse(body, **kwargs):
    return parse_filing(body,market='IN',entity_id='IN:DEMO',entity_name='Demo Industries Limited', available_at='2026-01-01T00:00:00Z', **kwargs)

@pytest.mark.parametrize('start,end', [('2021-01-01','2021-03-31'),('2020-04-01','2021-03-31'),('2020-04-01','2020-12-31')])
def test_indas_uses_exact_context_period(start,end):
    fact=parse(document(start,end,start),basis='consolidated').facts[0]
    assert str(fact.value)=='499725000.00' and fact.currency=='INR' and fact.scale=='ones'
    assert fact.period_start.isoformat()==start and fact.period_end.isoformat()==end
    assert fact.source_locator=='xbrl:RevenueFromOperations;context=c;unit=u'

@pytest.mark.parametrize('body', [document(declared='2020-04-01'), document(segment='<xbrli:scenario/>'),document(unit='iso4217:USD')])
def test_refuses_ambiguous_period_segment_or_currency(body):
    with pytest.raises(InsufficientEvidence): parse(body)

def test_identity_mismatch_and_bad_basis():
    with pytest.raises(InsufficientEvidence): parse(document().replace(b'DEMO',b'OTHER'))
    with pytest.raises(InsufficientEvidence): parse(document(),basis='standalone')

def test_nse_feed_description_and_explicit_timezone(tmp_path,monkeypatch):
    service=FilingDiscovery(tmp_path/'db')
    service.configure('a','IN:DEMO','Demo Industries Limited','IN',FEED,feed_timezone='Asia/Kolkata')
    body=b'<rss><channel><item><title>Demo Industries Limited</title><link>https://archives.nseindia.com/corporate/xbrl/report.xml</link><description>RELATING TO:Annual</description><pubDate>24-Aug-2026 17:39:16</pubDate></item></channel></rss>'
    monkeypatch.setattr('quant_brain.core.filing_discovery.fetch_filing_result',lambda *a,**kw:(body,FEED))
    c=service.discover('a','IN:DEMO')['candidates'][0]
    assert c['published_at']=='2026-08-24T12:09:16+00:00'
    assert c['publication_proof']['feed_timezone']=='Asia/Kolkata'
    service.configure('b','IN:DEMO','Demo Industries Limited','IN',FEED)
    assert service.discover('b','IN:DEMO')['needs_review'][0]['published_at'] is None

def integrated_document():
    body=document().decode().replace('http://www.bseindia.com/xbrl/fin/2020-03-31/in-bse-fin','http://www.sebi.gov.in/xbrl/2026-01-31/in-capmkt')
    body=body.replace('http://www.nseindia.com/NSESymbol">DEMO', 'http://www.sebi.gov.in/in-capmkt/ScripCode">123456')
    body=body.replace('<f:NameOfTheCompany', '<f:Symbol contextRef="c">DEMO</f:Symbol><f:ScripCode contextRef="c">123456</f:ScripCode><f:NameOfTheCompany')
    return body.encode()

def test_integrated_taxonomy_binds_symbol_and_scrip_code():
    body=integrated_document()
    fact=parse(body,basis='consolidated').facts[0]
    assert str(fact.value)=='499725000.00' and fact.source_locator=='xbrl:RevenueFromOperations;context=c;unit=u'
    with pytest.raises(InsufficientEvidence): parse(body.replace(b'>123456</xbrli:identifier>',b'>654321</xbrli:identifier>'))
    with pytest.raises(InsufficientEvidence): parse(body.replace(b'>DEMO</f:Symbol>',b'>OTHER</f:Symbol>'))

def test_integrated_feed_description_financials(tmp_path,monkeypatch):
    service=FilingDiscovery(tmp_path/'db')
    service.configure('a','IN:DEMO','Demo Industries Limited','IN',FEED,feed_timezone='Asia/Kolkata')
    body=b'<rss><channel><item><title>Demo Industries Limited</title><link>https://nsearchives.nseindia.com/corporate/xbrl/report.xml</link><description>Integrated Filing- Financials|Original|</description><pubDate>24-Aug-2026 17:39:16</pubDate></item></channel></rss>'
    monkeypatch.setattr('quant_brain.core.filing_discovery.fetch_filing_result',lambda *a,**kw:(body,FEED))
    out=service.discover('a','IN:DEMO')
    assert len(out['candidates'])==1 and out['candidates'][0]['published_at']=='2026-08-24T12:09:16+00:00'

def test_us_inline_parser_remains_independent_of_indian_taxonomy():
    from tests.test_filing_workflow import inline_body
    result = parse_filing(inline_body(value='120'), market='US', entity_id='US:0000000001', entity_name='Demo Corp')
    assert result.parser == 'sec_inline_xbrl'
    assert result.facts[0].metric == 'revenue' and str(result.facts[0].value) == '120'
    assert result.facts[0].scale == 'million' and result.facts[0].currency == 'USD'
