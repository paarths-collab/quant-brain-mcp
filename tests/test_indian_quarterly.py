"""Synthetic fixed-width interim tables; no issuer filing is reproduced here."""
from datetime import date
from decimal import Decimal
import pytest
from quant_brain.core.filing_parser import parse_filing
from quant_brain.core.financial_facts import InsufficientEvidence


def page(*, group="Three months ended", basis="Consolidated", units="INR in crore", split=False):
    width=24
    cols=["31 December 2025", "30 September 2025", "31 December 2024", "31 December 2025", "31 December 2024", "31 March 2025"]
    def row(label, values): return label.ljust(40)+''.join(v.center(width) for v in values)
    group_line=' '*40+group.center(width*3)+"Nine months ended".center(width*2)+"Year ended".center(width)
    if split:
        dates=row('',[x.rsplit(' ',1)[0] for x in cols]); years=row('',[x.rsplit(' ',1)[1] for x in cols]); header=[dates,years]
    else: header=[row('',cols)]
    lines=['Demo Corp', f'{basis} Statement of Profit and Loss',f'({units})',group_line,*header,
           row('Revenue from operations',['110','100','90','310','270','360']),
           row('Profit for the period',['(10)','20','25','30','70','100']),
           row('Profit after tax',['11','21','26','31','71','101'])]
    return {'page':1,'text':'\n'.join(lines),'font_currencies':[]}


def parse(monkeypatch,p):
    monkeypatch.setattr('quant_brain.core.filing_parser._pdf_pages', lambda *_: [p])
    return parse_filing(b'%PDF-synthetic',market='IN',entity_id='IN:DEMO',entity_name='Demo Corp')

@pytest.mark.parametrize('split',[False,True])
def test_quarter_and_ytd_are_distinct(monkeypatch,split):
    out=parse(monkeypatch,page(split=split))
    revenue=[f for f in out.facts if f.metric=='revenue']
    assert len(revenue)==6
    assert [(f.period_start,f.period_end,f.value) for f in revenue][:4]==[(date(2025,10,1),date(2025,12,31),Decimal(110)),(date(2025,7,1),date(2025,9,30),Decimal(100)),(date(2024,10,1),date(2024,12,31),Decimal(90)),(date(2025,4,1),date(2025,12,31),Decimal(310))]
    assert all(f.currency=='INR' and f.scale=='crore' and f.basis=='consolidated' for f in revenue)
    assert next(f for f in out.facts if f.metric=='net_income').value==Decimal(-10)
    assert next(f for f in out.facts if f.metric=='profit_after_tax').metric_definition=='profit after tax'
    assert all(f.fiscal_year==2026 for f in revenue[:2])

@pytest.mark.parametrize('changes',[{'group':'Period ended'}, {'basis':'Standalone Consolidated'}, {'units':'crore'}, {'units':'INR in crore and lakh'}])
def test_ambiguous_headers_refused(monkeypatch,changes):
    with pytest.raises(InsufficientEvidence): parse(monkeypatch,page(**changes))


def test_identity_must_match(monkeypatch):
    p=page();p['text']=p['text'].replace('Demo Corp','Wrong Corp')
    with pytest.raises(InsufficientEvidence): parse(monkeypatch,p)


def test_worker_accepts_only_explicit_financial_results_title():
    from quant_brain.core.filing_pdf_worker import statement_titles
    assert statement_titles(['Audited Consolidated Interim Statement of Financial Results'])
    assert not statement_titles(['Audited Consolidated Interim Segment Information'])


def test_quarter_heading_is_not_treated_as_annual(monkeypatch):
    out = parse(monkeypatch, page(group='Quarter ended'))
    first = next(f for f in out.facts if f.metric == 'revenue')
    assert first.period_start == date(2025,10,1) and first.period_end == date(2025,12,31)


def test_operator_currency_hint_is_explicit_and_source_bound(monkeypatch):
    p = page(units='crore')
    monkeypatch.setattr('quant_brain.core.filing_parser._pdf_pages', lambda *_: [p])
    kwargs = dict(market='IN', entity_id='IN:DEMO', entity_name='Demo Corp')
    with pytest.raises(InsufficientEvidence):
        parse_filing(b'%PDF-synthetic', **kwargs)
    a = parse_filing(b'%PDF-synthetic', currency_hint='INR', **kwargs)
    b = parse_filing(b'%PDF-synthetic', currency_hint='USD', **kwargs)
    assert {f.currency for f in a.facts} == {'INR'}
    assert a.snapshot.id != b.snapshot.id
    assert any('currency supplied by caller' in warning.lower() for warning in a.warnings)
    p['text'] = p['text'].replace('(crore)', '(INR in crore)')
    with pytest.raises(InsufficientEvidence, match='conflicts'):
        parse_filing(b'%PDF-synthetic', currency_hint='USD', **kwargs)
    with pytest.raises(ValueError, match='currency_hint'):
        parse_filing(b'%PDF-synthetic', currency_hint='EUR', **kwargs)
