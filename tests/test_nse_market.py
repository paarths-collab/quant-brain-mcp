"""Local-first NSE resolution; provider fixtures never contact an exchange."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import pytest
from quant_brain.markets.nse import NSEAdapter
from quant_brain.core.market_identity import ListingStore
from quant_brain.core.optional_yahoo import YahooUnavailable


@pytest.fixture
def adapter(tmp_path, monkeypatch):
    monkeypatch.delenv('QUANT_YFINANCE_ENABLED', raising=False)
    monkeypatch.setattr('quant_brain.core.company_universe.CompanyUniverse.lookup_listed_companies',
                        lambda *a, **k: pytest.fail('Mandatory NSE directory download'))
    monkeypatch.setattr('quant_brain.core.filing_fetch.fetch_filing_result',
                        lambda *a, **k: pytest.fail('Unexpected filing network request'))
    return NSEAdapter(tmp_path / 'local.sqlite')


def local(adapter, owner='alice', **extra):
    return adapter.listings.register_local(owner, [dict(exchange='NSE', symbol='SYNTH',
        entity_id='IN:STABLE', security_type='EQUITY', name='Synthetic Company', currency='INR', **extra)])['listings'][0]


def metadata(**extra):
    return dict(symbol='SYNTH.NS', exchange='NSI', quoteType='EQUITY', currency='INR', **extra)


def enable(monkeypatch, data=None):
    monkeypatch.setenv('QUANT_YFINANCE_ENABLED', '1')
    calls=[]
    def lookup(symbol):
        calls.append(symbol)
        return metadata() if data is None else data
    monkeypatch.setattr('quant_brain.markets.nse._yahoo_metadata', lookup)
    return calls


@pytest.mark.parametrize('query,code', [('AAPL.BO','wrong_market'), ('BSE:SYNTH','wrong_market'),
    ('NASDAQ:AAPL','wrong_market'), ('US:0000000101','wrong_market'), ('VOD.L','wrong_market'),
    ('^NSEI','unsupported_asset_class'), ('BTC-USD','unsupported_asset_class')])
def test_wrong_market_never_fetches(adapter, monkeypatch, query, code):
    monkeypatch.setattr('quant_brain.markets.nse._yahoo_metadata',lambda *a: pytest.fail('Wrong market reached Yahoo'))
    assert adapter.search('alice',query)['error']['code']==code
    assert adapter.resolve('alice',query,refresh=True)['error']['code']==code


def test_empty_local_catalog_needs_no_provider(adapter):
    assert adapter.search('alice')['result']['listings']==[]
    assert adapter.resolve('alice','SYNTH')['error']['code']=='unresolved_identity'
    assert adapter.search('alice','SYNTH',refresh=True)['error']['code']=='provider_disabled'


def test_local_search_resolution_and_owner_isolation(adapter):
    item=local(adapter)
    assert item['provider_symbols']=={}
    assert item['verification_status']=='unverified'
    assert adapter.search('bob')['result']['listings']==[]
    for q in ['SYNTH','SYNTH.NS','NSE:SYNTH','IN:STABLE']:
        result=adapter.resolve('alice',q)
        assert result['result']['listing']['entity_id']=='IN:STABLE'
        assert result['result']['network_used'] is False
        assert result['status']=='partial'
    assert adapter.search('alice','Synthetic')['result']['total_matches']==1
    assert adapter.readiness('alice','IN:STABLE','company_review',['revenue'],'2025-06-01T00:00:00Z')['result']['ready'] is False


def test_manual_identity_cannot_be_used_for_market_prices(adapter, monkeypatch):
    local(adapter)
    enable(monkeypatch)
    for method in ['quote','history']:
        with pytest.raises(ValueError,match='unverified'):
            getattr(adapter,method)('alice','NSE:SYNTH')


def test_opted_in_exact_symbol_refresh_preserves_stable_issuer(adapter,monkeypatch):
    local(adapter)
    calls=enable(monkeypatch)
    assert adapter.resolve('alice','SYNTH')['result']['network_used'] is False
    assert calls==[]
    result=adapter.resolve('alice','SYNTH.NS',refresh=True)
    item=result['result']['listing']
    assert calls==['SYNTH.NS']
    assert item['entity_id']=='IN:STABLE'
    assert item['identity_basis']=='yahoo_metadata'
    assert item['verification_status']=='provider_reported'
    assert item['currency']=='INR' and item['security_id'] is None
    assert result['evidence'][0]['provider']=='yahoo'


@pytest.mark.parametrize('field,value,code',[('symbol','SYNTH.BO','unresolved_identity'),
    ('exchange','NYQ','wrong_market'),('quoteType','ETF','unsupported_asset_class'),
    ('quoteType',None,'unsupported_asset_class')])
def test_provider_mismatch_never_creates_identity(adapter,monkeypatch,field,value,code):
    data=metadata();data[field]=value
    calls=enable(monkeypatch,data)
    assert adapter.resolve('alice','SYNTH',refresh=True)['error']['code']==code
    assert calls==['SYNTH.NS']
    assert adapter.listings.get('alice','NSE:SYNTH') is None


def test_provider_failure_does_not_upgrade_user_assertion(adapter,monkeypatch):
    prior=local(adapter)
    enable(monkeypatch)
    def fail(*a): raise TimeoutError('synthetic failure')
    monkeypatch.setattr('quant_brain.markets.nse._yahoo_metadata',fail)
    assert adapter.resolve('alice','SYNTH',refresh=True)['status']=='unavailable'
    assert adapter.listings.get('alice','NSE:SYNTH')==prior


def test_search_is_bounded_candidates_not_registered_identities(adapter,monkeypatch):
    enable(monkeypatch)
    rows=[{'symbol':'SYNTH.NS','exchange':'NSI','quoteType':'EQUITY','shortname':'Synthetic'},
          {'symbol':'OTHER.BO','exchange':'BSE','quoteType':'EQUITY'},
          {'symbol':'FUND.NS','exchange':'NSI','quoteType':'ETF'}]
    monkeypatch.setattr('quant_brain.markets.nse.yf.Search',lambda *a,**k: SimpleNamespace(quotes=rows))
    result=adapter.search('alice','Synthetic',refresh=True)
    assert [x['listing_id'] for x in result['result']['listings']]==['NSE:SYNTH']
    assert result['result']['coverage']=='bounded_yahoo_search_candidates'
    assert adapter.listings.get('alice','NSE:SYNTH') is None


def test_unknown_currency_is_not_inferred_from_exchange(adapter,monkeypatch):
    data=metadata();data.pop('currency');enable(monkeypatch,data)
    assert adapter.resolve('alice','SYNTH')['result']['listing']['currency'] is None


def test_local_batch_is_atomic_and_cannot_forge_provider_verification(adapter):
    first=dict(exchange='NSE',symbol='ONE',entity_id='IN:ONE',security_type='EQUITY')
    with pytest.raises(ValueError):
        adapter.listings.register_local('alice',[first,{**first,'symbol':'TWO','identity_basis':'yahoo_metadata'}])
    assert adapter.listings.search('alice','NSE')['listings']==[]
    prior=local(adapter)
    with pytest.raises(ValueError):
        adapter.listings.register_local('alice',[first,dict(exchange='NSE',symbol='SYNTH',entity_id='IN:OTHER',security_type='EQUITY')])
    assert adapter.listings.get('alice','NSE:ONE') is None
    assert adapter.listings.get('alice','NSE:SYNTH')==prior


def test_local_registration_cannot_downgrade_provider_identity(adapter,monkeypatch):
    enable(monkeypatch)
    prior=adapter.resolve('alice','SYNTH')['result']['listing']
    with pytest.raises(ValueError,match='overwrite'):
        local(adapter)
    assert adapter.listings.get('alice','NSE:SYNTH')==prior


@pytest.mark.parametrize('kwargs',[{'limit':True},{'limit':101},{'offset':-1},{'refresh':1}])
def test_invalid_search_bounds(adapter,kwargs):
    assert adapter.search('alice',**kwargs)['error']['code']=='invalid_input'


class _FakeTicker:
    """Synthetic yfinance Ticker: full profile withheld (as Yahoo does for cloud hosts)."""
    def __init__(self, info, fast):
        self._info, self.fast_info = info, fast

    def get_info(self):
        if isinstance(self._info, Exception):
            raise self._info
        return self._info


@pytest.mark.parametrize('info', [{}, {'quoteType': 'EQUITY'}, RuntimeError('blocked')])
def test_metadata_falls_back_to_quote_metadata_when_profile_is_withheld(monkeypatch, info):
    from quant_brain.markets import us
    fast = {'exchange': 'NSI', 'quoteType': 'EQUITY', 'currency': 'INR'}
    monkeypatch.setattr('quant_brain.core.optional_yahoo.yf', SimpleNamespace(Ticker=lambda s: _FakeTicker(info, fast)))
    monkeypatch.setenv('QUANT_YFINANCE_ENABLED', '1')
    got = us._yahoo_metadata('SYNTH.NS')
    assert got == {'symbol': 'SYNTH.NS', 'exchange': 'NSI', 'quoteType': 'EQUITY', 'currency': 'INR',
                   'metadata_source': 'yahoo_quote_metadata'}


def test_metadata_prefers_full_profile_and_refuses_empty_quote_metadata(monkeypatch):
    from quant_brain.markets import us
    monkeypatch.setenv('QUANT_YFINANCE_ENABLED', '1')
    monkeypatch.setattr('quant_brain.core.optional_yahoo.yf', SimpleNamespace(Ticker=lambda s: _FakeTicker(metadata(longName='Synthetic Co'), {})))
    assert us._yahoo_metadata('SYNTH.NS')['longName'] == 'Synthetic Co'
    monkeypatch.setattr('quant_brain.core.optional_yahoo.yf', SimpleNamespace(Ticker=lambda s: _FakeTicker({}, {'exchange': None})))
    assert us._yahoo_metadata('SYNTH.NS') == {}


def test_quote_metadata_resolution_keeps_registered_name_and_records_source(adapter, monkeypatch):
    local(adapter)
    enable(monkeypatch, data={**metadata(), 'metadata_source': 'yahoo_quote_metadata'})
    result = adapter.resolve('alice', 'SYNTH', refresh=True)
    listing = result['result']['listing']
    assert result['status'] == 'complete' and listing['provider_symbols'] == {'yahoo': 'SYNTH.NS'}
    assert listing['name'] == 'Synthetic Company' and listing['identity_basis'] == 'yahoo_quote_metadata'


def test_quote_metadata_resolution_uses_official_directory_name(adapter, monkeypatch):
    monkeypatch.setenv('QUANT_EXCHANGE_FETCH_ENABLED', '1')
    enable(monkeypatch, data={**metadata(), 'metadata_source': 'yahoo_quote_metadata'})
    monkeypatch.setattr('quant_brain.core.company_universe.CompanyUniverse.lookup_listed_companies',
                        lambda self, owner, market, query='', limit=50, **k: {'issuers': [
                            {'entity_id': 'IN:SYNTH', 'entity_name': 'Synthetic Industries Limited', 'tickers': ['SYNTH']},
                            {'entity_id': 'IN:SYNTHX', 'entity_name': 'Synthetic X Limited', 'tickers': ['SYNTHX']}]})
    listing = adapter.resolve('alice', 'SYNTH', refresh=True)['result']['listing']
    assert listing['name'] == 'Synthetic Industries Limited'


def test_a_listing_saved_under_its_bare_ticker_is_repaired_on_refresh(adapter, monkeypatch):
    monkeypatch.setenv('QUANT_EXCHANGE_FETCH_ENABLED', '1')
    enable(monkeypatch, data={**metadata(), 'metadata_source': 'yahoo_quote_metadata'})
    calls = {'n': 0}
    def directory(self, owner, market, query='', limit=50, offset=0, refresh=False):
        calls['n'] += 1
        if calls['n'] == 1:
            raise RuntimeError('directory unavailable')  # first resolve: no official name yet
        return {'issuers': [{'entity_id': 'IN:SYNTH', 'entity_name': 'Synthetic Industries Limited', 'tickers': ['SYNTH']}],
                'next_offset': None, 'source': {'cache_age_seconds': 0}}
    monkeypatch.setattr('quant_brain.core.company_universe.CompanyUniverse.lookup_listed_companies', directory)
    import quant_brain.markets.nse as nse
    first = adapter.resolve('alice', 'SYNTH', refresh=True)['result']['listing']
    assert first['name'] == 'SYNTH'
    nse._NAME_LOOKUP_FAILED.clear()  # the back-off window has passed
    repaired = adapter.resolve('alice', 'SYNTH', refresh=True)['result']['listing']
    assert repaired['name'] == 'Synthetic Industries Limited'
