from datetime import datetime, timezone
import pytest
from quant_brain.core.company_financials import CompanyFinancials
from quant_brain.core.financial_facts import FinancialFact, SourceSnapshot, InsufficientEvidence

NOW='2025-06-01T00:00:00Z'

def record(c,id,start,end,value,available='2025-01-01T00:00:00Z',owner='a'):
    s=SourceSnapshot(id='s'+id,provider='test',document_id='same-vintage',retrieved_at=datetime(2025,1,1,tzinfo=timezone.utc))
    f=FinancialFact(id=id,entity_id='E',metric='revenue',metric_definition='same',value=value,scale='ones',kind='monetary',currency='USD',raw_value=value,raw_unit='USD',period_start=start,period_end=end,basis='consolidated',fiscal_convention='calendar_annual',available_at=available,source_id=s.id,source_locator='test')
    c.store.add_batch(owner,snapshots=[s],facts=[f])


def test_ttm_and_point_in_time(tmp_path):
    c=CompanyFinancials(tmp_path/'db')
    for i,(a,b,v) in enumerate([('2024-01-01','2024-03-31','10'),('2024-04-01','2024-06-30','20'),('2024-07-01','2024-09-30','30'),('2024-10-01','2024-12-31','40')]): record(c,str(i),a,b,v)
    view=c.select('a','E','revenue',NOW,period='ttm')
    assert view['normalized_value']=='100' and len(view['source_fact_ids'])==4
    assert c.store.get_fact('a',view['fact']['id']) is not None
    assert c.store.get_snapshot('a',view['snapshot']['id']).content_hash
    with pytest.raises(InsufficientEvidence): c.select('other','E','revenue',NOW,period='ttm')
    with pytest.raises(InsufficientEvidence): c.select('a','E','revenue','2024-06-01T00:00:00Z',period='ttm')


def test_revisions_conflicts_and_gaps(tmp_path):
    c=CompanyFinancials(tmp_path/'db')
    record(c,'a','2024-01-01','2024-03-31','10')
    record(c,'b','2024-01-01','2024-03-31','11','2025-02-01T00:00:00Z')
    assert c.select('a','E','revenue',NOW,period='quarterly')['normalized_value']=='11'
    with pytest.raises(InsufficientEvidence): c.select('a','E','revenue',NOW,period='ttm')
    record(c,'c','2024-01-01','2024-03-31','12','2025-02-01T00:00:00Z')
    with pytest.raises(InsufficientEvidence): c.select('a','E','revenue',NOW,period='quarterly')


def test_ytd_derivation_no_future_leak(tmp_path):
    c=CompanyFinancials(tmp_path/'db')
    for id,end,value in [('q1','2024-03-31','10'),('h1','2024-06-30','30'),('nine','2024-09-30','60'),('annual','2024-12-31','100')]: record(c,id,'2024-01-01',end,value)
    result=c.select('a','E','revenue',NOW,period='ttm')
    assert result['normalized_value']=='100'
    assert set(result['source_fact_ids']) == {'q1','h1','nine','annual'}
    with pytest.raises(InsufficientEvidence): c.select('a','E','revenue','2024-12-31T00:00:00Z',period='ttm')


def test_derived_quarter_and_revision_precedence(tmp_path):
    c=CompanyFinancials(tmp_path/'db')
    record(c,'q1','2024-01-01','2024-03-31','10')
    record(c,'h1','2024-01-01','2024-06-30','30')
    record(c,'nine','2024-01-01','2024-09-30','60')
    record(c,'annual','2024-01-01','2024-12-31','100')
    q=c.select('a','E','revenue',NOW,period='quarterly')
    assert q['normalized_value']=='40' and set(q['source_fact_ids']) == {'nine','annual'}
    assert any(r['fact']['id']==q['fact']['id'] for r in c.get_company_financials('a','E',NOW)['rows'])
    record(c,'direct','2024-10-01','2024-12-31','44','2025-02-01T00:00:00Z')
    assert c.select('a','E','revenue',NOW,period='quarterly')['normalized_value']=='44'


def test_eps_ttm_refused_and_future_timestamp(tmp_path):
    c=CompanyFinancials(tmp_path/'db')
    with pytest.raises((ValueError,InsufficientEvidence)):
        c.select('a','E','basic_eps', '2999-01-01T00:00:00Z',period='ttm')
    record(c,'a','2024-01-01','2024-03-31','10')
    with pytest.raises(InsufficientEvidence): c._ttm('a',c._items('a','E',NOW,'consolidated',None),'basic_eps')


def test_different_currencies_do_not_collapse_as_revisions(tmp_path):
    c=CompanyFinancials(tmp_path/'db')
    record(c,'usd','2024-01-01','2024-12-31','100')
    old=c.store.get_fact('a','usd')
    inr=old.model_copy(update={'id':'inr','currency':'INR','value':__import__('decimal').Decimal('8300'),'raw_value':'8300','available_at':datetime(2025,2,1,tzinfo=timezone.utc)})
    c.store.add_fact('a',inr)
    with pytest.raises(InsufficientEvidence): c.select('a','E','revenue',NOW)
    assert c.select('a','E','revenue',NOW,currency='USD')['normalized_value']=='100'
    assert c.select('a','E','revenue',NOW,currency='INR')['normalized_value']=='8300'


def test_weekly_98_day_quarter_and_ttm(tmp_path):
    c=CompanyFinancials(tmp_path/'db')
    for i,(a,b) in enumerate([('2023-10-01','2023-12-30'),('2023-12-31','2024-03-30'),('2024-03-31','2024-06-29'),('2024-06-30','2024-10-05')]):
        record(c,str(i),a,b,'10')
        f=c.store.get_fact('a',str(i))
        # Use distinct identifiers because facts are immutable.
        c.store.add_fact('a',f.model_copy(update={'id':'weekly'+str(i),'fiscal_convention':'52_53_week'}))
    # Isolate weekly facts in a second owner.
    for f in c.store.list_facts('a',entity_id='E'):
        if f.id.startswith('weekly'):
            s=c.store.get_snapshot('a',f.source_id); c.store.add_batch('weekly',snapshots=[s],facts=[f])
    assert c.select('weekly','E','revenue',NOW,period='ttm')['normalized_value']=='40'


def test_quarterly_and_ttm_refuse_currency_stream_ambiguity(tmp_path):
    from decimal import Decimal
    c=CompanyFinancials(tmp_path/'db')
    dates=[('2024-01-01','2024-03-31'),('2024-04-01','2024-06-30'),('2024-07-01','2024-09-30'),('2024-10-01','2024-12-31')]
    for i,(start,end) in enumerate(dates): record(c,str(i),start,end,'100')
    usd=c.store.get_fact('a','3')
    c.store.add_fact('a',usd.model_copy(update={'id':'inr-quarter','currency':'INR','value':Decimal('8300'),'raw_value':'8300','available_at':datetime(2025,2,1,tzinfo=timezone.utc)}))
    for period in ('quarterly','ttm'):
        with pytest.raises(InsufficientEvidence): c.select('a','E','revenue',NOW,period=period)
        assert c.select('a','E','revenue',NOW,period=period,currency='USD')['normalized_value'] == ('100' if period=='quarterly' else '400')


def test_comparison_refuses_changed_definition(tmp_path):
    c=CompanyFinancials(tmp_path/'db')
    record(c,'q1','2024-01-01','2024-03-31','100')
    record(c,'q2','2024-04-01','2024-06-30','120')
    q2=c.store.get_fact('a','q2')
    c.store.add_fact('a',q2.model_copy(update={'id':'revised','metric_definition':'adjusted','available_at':datetime(2025,2,1,tzinfo=timezone.utc)}))
    # Remove the original stream for this period to isolate the comparison issue.
    with c.store._connection() as db: db.execute("DELETE FROM facts WHERE owner=? AND id=?", ('a','q2'))
    result=c.get_company_financials('a','E',NOW)
    qoq=next(x for x in result['comparisons'] if x['period']=='qoq')
    assert 'unavailable' in qoq and 'calculation' not in qoq
