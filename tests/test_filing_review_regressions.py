"""Parser regressions for ambiguous signs, revision provenance and source routing."""
import json
from decimal import Decimal
import pytest
from quant_brain.core.filing_parser import parse_filing
from quant_brain.core.financial_facts import FinancialFact, InsufficientEvidence
from tests.test_filing_workflow import pdf_page, sec_data
from tests.test_indian_quarterly import page
from tests.test_indian_xbrl import document as indas_document
from tests.test_fact_store import make_fact
from tests.test_company_financials import record, NOW
from quant_brain.core.company_financials import CompanyFinancials

@pytest.mark.parametrize('token',['–10','—10','−10','( 10)'])
@pytest.mark.parametrize('interim',[False,True])
def test_signed_pdf_cells_do_not_flip(monkeypatch,token,interim):
    p=page() if interim else pdf_page(values=(token,'100'))
    if interim: p['text']=p['text'].replace('(10)'.center(24),token.center(24))
    monkeypatch.setattr('quant_brain.core.filing_parser._pdf_pages',lambda *_:[p])
    parsed=parse_filing(b'%PDF-synthetic',market='IN',entity_id='IN:DEMO',entity_name='Demo Corp')
    metric='net_income' if interim else 'revenue'
    fact=next(f for f in parsed.facts if f.metric==metric and f.period_end.isoformat() in ('2025-12-31','2025-03-31'))
    assert fact.value==Decimal('-10') and fact.raw_value==token

@pytest.mark.parametrize('token',['10-','10–','(10','10)'])
@pytest.mark.parametrize('interim',[False,True])
def test_ambiguous_sign_never_becomes_positive(monkeypatch,token,interim):
    p=page() if interim else pdf_page(values=(token,'100'))
    if interim: p['text']=p['text'].replace('(10)'.center(24),token.center(24))
    monkeypatch.setattr('quant_brain.core.filing_parser._pdf_pages',lambda *_:[p])
    parsed=parse_filing(b'%PDF-synthetic',market='IN',entity_id='IN:DEMO',entity_name='Demo Corp')
    assert all(f.raw_value != token for f in parsed.facts)
    assert any('ambiguous numeric sign' in w for w in parsed.warnings)
    with pytest.raises(ValueError): make_fact(value='10',raw_value=token)

def test_contract_checks_unicode_negative_sign():
    with pytest.raises(ValueError): make_fact(value='10',raw_value='–10')
    assert make_fact(value='-10',raw_value='( 10)').value==Decimal('-10')

def test_net_income_and_total_profit_are_distinct_concepts():
    data=json.loads(sec_data())
    records=data['facts']['us-gaap']['Revenues']['units']['USD']
    data['facts']['us-gaap']['NetIncomeLoss']={'units':{'USD':[{**records[1],'val':90}]}}
    data['facts']['us-gaap']['ProfitLoss']={'units':{'USD':[{**records[1],'val':95}]}}
    out=parse_filing(json.dumps(data).encode(),market='US',entity_id='US:0000000001',entity_name='Demo Corp',accession='0000000001-25-000001')
    assert {(f.metric,f.value) for f in out.facts if f.metric in ('net_income','profit_including_nci')}=={('net_income',Decimal(90)),('profit_including_nci',Decimal(95))}

def test_bom_json_and_indian_xml_routing():
    a=parse_filing(b'\xef\xbb\xbf'+sec_data(),market='US',entity_id='US:0000000001',entity_name='Demo Corp',accession='0000000001-25-000001')
    b=parse_filing(b'\xef\xbb\xbf'+indas_document(),market='IN',entity_id='IN:DEMO',entity_name='Demo Industries Limited')
    assert a.parser=='sec_companyfacts_accession' and b.parser=='india_indas_xbrl'
    assert all(f.fiscal_convention!='calendar_annual' for f in a.facts)

def test_revised_values_show_prior_fact_ids(tmp_path):
    c=CompanyFinancials(tmp_path/'db')
    record(c,'original','2024-01-01','2024-03-31','10')
    record(c,'later','2024-01-01','2024-03-31','11','2025-02-01T00:00:00Z')
    selected=c.select('a','E','revenue',NOW,period='quarterly')
    assert selected['normalized_value']=='11' and any('original' in w for w in selected['warnings'])
    result=c.get_company_financials('a','E',NOW)
    assert any('original' in w and 'not necessarily a restatement' in w for w in result['warnings'])

@pytest.mark.parametrize('group',['Quarter ended','3 months ended','three month period ended'])
def test_explicit_aligned_quarter_headings(monkeypatch,group):
    p=page(group=group)
    p['text']=p['text'].replace('Consolidated Statement of Profit and Loss', 'Consolidated Statement of Profit and Loss for the three months and nine months ended')
    monkeypatch.setattr('quant_brain.core.filing_parser._pdf_pages',lambda *_:[p])
    # Call the bounded interim extractor directly: statement-title admission belongs to the PDF worker.
    from quant_brain.core.filing_parser import ParsedFiling, _indian_interim_page
    from quant_brain.core.financial_facts import SourceSnapshot
    from datetime import datetime, timezone
    out=ParsedFiling(SourceSnapshot(id='s',provider='test',retrieved_at=datetime.now(timezone.utc)),'IN','IN:DEMO','Demo Corp')
    _indian_interim_page(out,p,p['text'].splitlines(),'consolidated','INR','crore',None)
    assert len([f for f in out.facts if f.metric=='revenue'])==6
    assert next(f for f in out.facts if f.metric=='revenue').period_start.isoformat()=='2025-10-01'

def test_unmatched_interim_headings_report_reason():
    from quant_brain.core.filing_parser import ParsedFiling, _indian_interim_page
    from quant_brain.core.financial_facts import SourceSnapshot
    from datetime import datetime, timezone
    p=page(group='Unrecognized period')
    out=ParsedFiling(SourceSnapshot(id='s',provider='test',retrieved_at=datetime.now(timezone.utc)),'IN','IN:DEMO','Demo Corp')
    _indian_interim_page(out,p,p['text'].splitlines(),'consolidated','INR','crore',None)
    assert not out.facts and any('interim' in w for w in out.warnings)

def test_two_panel_columns_have_distinct_fact_ids(monkeypatch):
    label_width, width=40,20
    header=' '*label_width+'2024-25'.center(width)+'2023-24'.center(width)+' '*label_width+'2024-25'.center(width)+'2023-24'.center(width)
    row='Revenue from Operations'.ljust(label_width)+'120'.center(width)+'100'.center(width)+'Revenue from Operations'.ljust(label_width)+'130'.center(width)+'90'.center(width)
    p={'page':1,'text':'\n'.join(['Demo Corp','Consolidated Statement of Profit and Loss','For the year ended 31st March, 2025','(INR in crore)',header,row]),'font_currencies':[]}
    monkeypatch.setattr('quant_brain.core.filing_parser._pdf_pages',lambda *_:[p])
    parsed=parse_filing(b'%PDF-synthetic',market='IN',entity_id='IN:DEMO',entity_name='Demo Corp')
    current=[f for f in parsed.facts if f.period_end.isoformat()=='2025-03-31']
    assert {f.value for f in current}=={Decimal('120'),Decimal('130')}
    assert len({f.id for f in current})==2 and len({f.source_locator for f in current})==2
    assert all(f.id in parsed.excerpts for f in current)

@pytest.mark.parametrize('heading',['three month period ended','Half year ended'])
def test_interim_headings_never_fall_through_to_annual(monkeypatch,heading):
    p=page(group=heading)
    monkeypatch.setattr('quant_brain.core.filing_parser._pdf_pages',lambda *_:[p])
    try:
        parsed=parse_filing(b'%PDF-synthetic',market='IN',entity_id='IN:DEMO',entity_name='Demo Corp')
    except InsufficientEvidence as exc:
        assert 'interim' in str(exc).lower()
    else:
        assert parsed.facts and all(';months=' in f.source_locator for f in parsed.facts)

def test_annual_earnings_refuses_quarter_only(monkeypatch):
    from quant_brain.core.earnings_review import review_document_earnings
    from quant_brain.core.financial_facts import NotAvailableAsOf
    p=page()
    monkeypatch.setattr('quant_brain.core.filing_parser._pdf_pages',lambda *_:[p])
    parsed=parse_filing(b'%PDF-synthetic',market='IN',entity_id='IN:DEMO',entity_name='Demo Corp',available_at='2025-12-31T00:00:00Z')
    parsed.facts[:]=[f for f in parsed.facts if (f.period_end-f.period_start).days<100]
    monkeypatch.setattr('quant_brain.core.filing_service.load_document',lambda *_:parsed)
    with pytest.raises(NotAvailableAsOf): review_document_earnings({},'non_financial',as_of='2026-01-01T00:00:00Z')

def test_annual_earnings_selectors_include_start_date(monkeypatch):
    from quant_brain.core.earnings_review import review_document_earnings
    monkeypatch.setattr('quant_brain.core.filing_parser._pdf_pages',lambda *_:[pdf_page()])
    parsed=parse_filing(b'%PDF-synthetic',market='IN',entity_id='IN:DEMO',entity_name='Demo Corp',available_at='2025-05-01T00:00:00Z')
    parsed.facts.append(parsed.facts[0].model_copy(update={'id':'quarter','period_start':parsed.facts[0].period_end.replace(month=1,day=1)}))
    parsed.excerpts['quarter'] = 'Synthetic quarterly revenue'
    monkeypatch.setattr('quant_brain.core.filing_service.load_document',lambda *_:parsed)
    import quant_brain.core.filing_service as svc
    real=svc.inspect_filings
    observed=[]
    def wrapped(documents, requests, **kwargs):
        observed.extend(requests)
        return real(documents,requests,**kwargs)
    monkeypatch.setattr('quant_brain.core.filing_service.inspect_filings',wrapped)
    review_document_earnings({},'non_financial',as_of='2026-01-01T00:00:00Z')
    assert observed and all('period_start' in selector for req in observed for selector in req['inputs'])
    assert all(selector['period_start'].endswith('-04-01') for req in observed for selector in req['inputs'])
