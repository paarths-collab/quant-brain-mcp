import json
import pytest
from quant_brain.core.company_universe import CompanyUniverse
from quant_brain.core.financial_facts import ProviderUnavailable

NSE=b'SYMBOL,NAME OF COMPANY\nM&M,Example Motors Limited\nABC,Alpha Limited\n'
SEC=json.dumps({'0':{'cik_str':123,'ticker':'ABC','title':'Alpha Corp'},'1':{'cik_str':123,'ticker':'ABCD','title':'Alpha Corp'},'2':{'cik_str':124,'ticker':'XYZ','title':'Example Corp'}}).encode()

def test_nse_cache_scoping_refresh_and_owned_mark(tmp_path,monkeypatch):
    service=CompanyUniverse(tmp_path/'db')
    service.register('alice','IN:M&M','Example Motors Limited','IN')
    calls=[]
    def fetch(url,**kwargs): calls.append(url); return NSE,url
    monkeypatch.setattr('quant_brain.core.filing_fetch.fetch_filing_result',fetch)
    first=service.lookup_listed_companies('alice','IN',query='m&m')
    assert first['status']=='live_checked' and first['issuers'][0]['registered']
    assert first['issuers'][0]['entity_id']=='IN:M&M'
    assert service.lookup_listed_companies('alice','IN')['status']=='cached' and len(calls)==1
    other=service.lookup_listed_companies('bob','IN',query='m&m')
    assert not other['issuers'][0]['registered'] and len(calls)==2
    def fail(*a,**kw): raise ProviderUnavailable('network')
    monkeypatch.setattr('quant_brain.core.filing_fetch.fetch_filing_result',fail)
    cached=CompanyUniverse(tmp_path/'db').lookup_listed_companies('alice','IN',refresh=True)
    assert cached['status']=='cached_only' and cached['warning']
    assert cached['source']['sha256']==first['source']['sha256']
    with pytest.raises(ProviderUnavailable): service.lookup_listed_companies('new','IN')

def test_sec_aliases_and_pagination(tmp_path,monkeypatch):
    service=CompanyUniverse(tmp_path/'db')
    monkeypatch.setattr('quant_brain.core.filing_fetch.fetch_filing_result',lambda url,**kw:(SEC,url))
    result=service.lookup_listed_companies('a','US',limit=1)
    assert result['total_matches']==2 and result['next_offset']==1
    assert result['issuers'][0]['entity_id']=='US:0000000123'
    assert result['issuers'][0]['tickers']==['ABC','ABCD']
    assert service.lookup_listed_companies('a','US',query='ABCD')['total_matches']==1

def test_invalid_refresh_never_replaces_archived_directory(tmp_path,monkeypatch):
    service=CompanyUniverse(tmp_path/'db')
    monkeypatch.setattr('quant_brain.core.filing_fetch.fetch_filing_result',lambda u,**kw:(NSE,u))
    old=service.lookup_listed_companies('a','IN')
    monkeypatch.setattr('quant_brain.core.filing_fetch.fetch_filing_result',lambda u,**kw:(b'<html>error</html>',u))
    out=service.lookup_listed_companies('a','IN',refresh=True)
    assert out['status']=='cached_only' and out['source']['archive_id']==old['source']['archive_id']
