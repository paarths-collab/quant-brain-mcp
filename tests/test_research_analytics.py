from datetime import datetime, timezone
from decimal import Decimal
import pytest
from quant_brain.core.research_analytics import ResearchAnalytics
from quant_brain.core.financial_facts import FinancialFact, SourceSnapshot, InsufficientEvidence

@pytest.fixture
def svc(tmp_path):
    s=ResearchAnalytics(tmp_path/'db')
    snap=SourceSnapshot(id='s',provider='test',retrieved_at=datetime(2024,1,1,tzinfo=timezone.utc),published_at=datetime(2024,1,1,tzinfo=timezone.utc))
    s.store.add_snapshot('a',snap)
    for fid,metric,value in [('rev','revenue','100'),('net','net_income','20'),('fcf','free_cash_flow','10')]:
        s.store.add_fact('a',FinancialFact(id=fid,entity_id='A',metric=metric,metric_definition=metric,value=value,scale='ones',kind='monetary',currency='USD',raw_value=value,raw_unit='USD',period_start='2023-01-01',period_end='2023-12-31',basis='consolidated',available_at=datetime(2024,1,1,tzinfo=timezone.utc),source_id='s',source_locator='p1'))
    return s

def test_screen_unknown_and_peer(svc):
    rules=[{'id':'m','metric':'net_margin','operator':'gte','threshold':'15'}]
    result=svc.screen_companies('a',['A','B'],rules,'2024-02-01T00:00:00Z')['companies']
    assert result[0]['status']=='pass' and Decimal(result[0]['criteria'][0]['value'])==20
    assert result[1]['status']=='unknown'
    assert svc.compare_peers('b',['A'],['revenue'],'2024-02-01T00:00:00Z')['rows'][0]['metrics'][0]['status']=='unknown'

def test_dcf_reverse(svc):
    scenario={'name':'base','growth_rate':'0.1','discount_rate':'0.12','terminal_growth':'0.02'}
    args=('a','A','fcf','100','0',[scenario],'2024-02-01T00:00:00Z')
    value=svc.valuation_scenarios(*args,cash_flow_basis='fcff')['scenarios'][0]['equity_value']
    result=svc.valuation_scenarios(*args,market_cap=value[:29],cash_flow_basis='fcff')['scenarios'][0]
    assert abs(Decimal(result['implied_growth']['value'])-Decimal('.1'))<Decimal('1e-23')
    with pytest.raises(InsufficientEvidence): svc.valuation_scenarios('b',*args[1:],cash_flow_basis='fcff')

def test_guidance_record_review_and_isolation(svc):
    source={'snapshot':{'id':'g','provider':'test','retrieved_at':'2023-01-02T00:00:00Z','published_at':'2023-01-01T00:00:00Z'},'locator':'p1'}
    args=('a','A','revenue','2023-01-01','2023-12-31','90','110','monetary','ones','USD','consolidated',source,'Target revenue','2023-02-01T00:00:00Z')
    assert not svc.record_guidance(*args)['duplicate']
    assert svc.record_guidance(*args)['duplicate']
    assert svc.review_guidance('a','A','2024-02-01T00:00:00Z')['entries'][0]['status']=='met'
    assert svc.review_guidance('b','A','2024-02-01T00:00:00Z')['entries']==[]

def test_screen_requires_currency_and_no_currency_assumption(svc):
    result=svc.screen_companies('a',['A'],[{'id':'r','metric':'revenue','operator':'gte','threshold':'1'}],'2024-02-01T00:00:00Z')['companies'][0]
    assert result['status']=='unknown' and 'currency' in result['criteria'][0]['reason']
    result=svc.screen_companies('a',['A'],[{'id':'r','metric':'revenue','operator':'gte','threshold':'1','currency':'USD'}],'2024-02-01T00:00:00Z')['companies'][0]
    assert result['status']=='pass'

def test_growth_ignores_future_and_other_basis(svc):
    for fid,year,basis,available in [('old',2022,'consolidated',2023),('future',2022,'consolidated',2025),('other',2022,'standalone',2023)]:
        svc.store.add_fact('a',FinancialFact(id=fid,entity_id='A',metric='revenue',metric_definition='revenue',value='50',scale='ones',kind='monetary',currency='USD',raw_value='50',raw_unit='USD',period_start=f'{year}-01-01',period_end=f'{year}-12-31',basis=basis,available_at=datetime(available,1,1,tzinfo=timezone.utc),source_id='s',source_locator='p1'))
    result=svc.screen_companies('a',['A'],[{'id':'g','metric':'revenue_growth_yoy','operator':'gte','threshold':'90'}],'2024-02-01T00:00:00Z')['companies'][0]
    assert result['status']=='pass' and Decimal(result['criteria'][0]['value'])==100

def test_dcf_invalid_rates_and_guidance_corruption(svc):
    bad={'name':'bad','growth_rate':'0.1','discount_rate':'0.02','terminal_growth':'0.02'}
    with pytest.raises(ValueError): svc.valuation_scenarios('a','A','fcf','100','0',[bad],'2024-02-01T00:00:00Z',cash_flow_basis='fcff')
    source={'snapshot':{'id':'g','provider':'test','retrieved_at':'2023-01-02T00:00:00Z','published_at':'2023-01-01T00:00:00Z'},'locator':'p1'}
    args=('a','A','revenue','2023-01-01','2023-12-31','110','90','monetary','ones','USD','consolidated',source,'Target','2023-02-01T00:00:00Z')
    with pytest.raises(ValueError): svc.record_guidance(*args)
    args=list(args); args[5:7]=['90','110']; svc.record_guidance(*args)
    import sqlite3
    with sqlite3.connect(svc.store.path) as db: db.execute("UPDATE research_guidance SET payload=replace(payload,'Target','Changed')")
    with pytest.raises(ValueError,match='invalid'): svc.review_guidance('a','A','2024-02-01T00:00:00Z')

def test_guidance_exact_30_digit_scaled_boundary(svc):
    value='123456789012345678901234567890'
    svc.store.add_fact('a',FinancialFact(id='huge',entity_id='A',metric='assets',metric_definition='assets',value=value,scale='ones',kind='monetary',currency='USD',raw_value=value,raw_unit='USD',period_start='2023-01-01',period_end='2023-12-31',basis='consolidated',available_at=datetime(2024,1,1,tzinfo=timezone.utc),source_id='s',source_locator='p1'))
    source={'snapshot':{'id':'g','provider':'test','retrieved_at':'2023-01-02T00:00:00Z','published_at':'2023-01-01T00:00:00Z'},'locator':'p1'}
    svc.record_guidance('a','A','assets','2023-01-01','2023-12-31','123456789012345678901234567.890','123456789012345678901234567.890','monetary','thousand','USD','consolidated',source,'Target','2023-02-01T00:00:00Z')
    assert svc.review_guidance('a','A','2024-02-01T00:00:00Z')['entries'][0]['status']=='met'

def test_cash_flow_basis_and_proxy(svc):
    scenario={'name':'base','growth_rate':'0.1','discount_rate':'0.12','terminal_growth':'0.02'}
    args=('a','A','fcf','100','10',[scenario],'2024-02-01T00:00:00Z')
    with pytest.raises(ValueError,match='cash_flow_basis'): svc.valuation_scenarios(*args)
    firm=svc.valuation_scenarios(*args,cash_flow_basis='fcff')['scenarios'][0]
    equity=svc.valuation_scenarios(*args,cash_flow_basis='fcfe')['scenarios'][0]
    assert equity['enterprise_value'] is None
    assert abs(Decimal(equity['equity_value'])-Decimal(firm['equity_value'])-10)<Decimal('1e-25')
    proxy=FinancialFact(id='ocf',entity_id='A',metric='operating_cash_flow',value='10',scale='ones',kind='monetary',currency='USD',raw_value='10',raw_unit='USD',period_start='2023-01-01',period_end='2023-12-31',basis='consolidated',available_at=datetime(2024,1,1,tzinfo=timezone.utc),source_id='s',source_locator='p1')
    svc.store.add_fact('a',proxy)
    with pytest.raises(ValueError,match='ocf_proxy'): svc.valuation_scenarios('a','A','ocf','100','0',[scenario],'2024-02-01T00:00:00Z',cash_flow_basis='fcff')
    assert 'capital expenditure' in svc.valuation_scenarios('a','A','ocf','100','0',[scenario],'2024-02-01T00:00:00Z',cash_flow_basis='fcff',ocf_proxy=True)['warnings'][-1]

def test_per_share_currency_and_cash_conversion_loss(svc):
    def add(fid,entity,metric,value,kind,currency):
        svc.store.add_fact('a',FinancialFact(id=fid,entity_id=entity,metric=metric,metric_definition=metric,value=value,scale='ones',kind=kind,currency=currency,raw_value=value,raw_unit=currency,period_start='2023-01-01',period_end='2023-12-31',basis='consolidated',available_at=datetime(2024,1,1,tzinfo=timezone.utc),source_id='s',source_locator='p1'))
    add('epsa','A','basic_eps','2','per_share','USD')
    add('epsb','B','basic_eps','2','per_share','INR')
    result=svc.screen_companies('a',['A'],[{'id':'e','metric':'basic_eps','operator':'gte','threshold':'1'}],'2024-02-01T00:00:00Z')['companies'][0]
    assert result['status']=='unknown' and 'currency' in result['criteria'][0]['reason']
    peers=svc.compare_peers('a',['A','B'],['basic_eps'],'2024-02-01T00:00:00Z')
    assert peers['rows'][0]['metrics'][0]['unit']=='USD/share'
    assert peers['rows'][1]['metrics'][0]['unit']=='INR/share'
    assert any('Currencies differ' in warning for warning in peers['warnings'])
    add('loss','B','net_income','-10','monetary','INR')
    add('burn','B','operating_cash_flow','-20','monetary','INR')
    result=svc.screen_companies('a',['B'],[{'id':'c','metric':'cash_conversion','operator':'gte','threshold':'1'}],'2024-02-01T00:00:00Z')['companies'][0]
    assert result['status']=='unknown' and 'positive' in result['criteria'][0]['reason']

def test_debt_to_equity_uses_actual_debt(svc):
    for fid,metric,val in [('debt','total_debt','40'),('equity','stockholders_equity','20')]:
        svc.store.add_fact('a',FinancialFact(id=fid,entity_id='A',metric=metric,value=val,scale='ones',kind='monetary',currency='USD',raw_value=val,raw_unit='USD',period_start='2023-12-31',period_end='2023-12-31',period_type='instant',basis='consolidated',available_at=datetime(2024,1,1,tzinfo=timezone.utc),source_id='s',source_locator='p1'))
    result=svc.screen_companies('a',['A'],[{'id':'d','metric':'debt_to_equity','period':'instant','operator':'lte','threshold':'2'}],'2024-02-01T00:00:00Z')['companies'][0]
    assert result['status']=='pass' and Decimal(result['criteria'][0]['value'])==2
    assert set(result['criteria'][0]['source_fact_ids'])=={'debt','equity'}
