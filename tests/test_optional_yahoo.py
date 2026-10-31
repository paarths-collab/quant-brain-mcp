"""Optional provider boundaries and local MCP registration without yfinance."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import pytest
from quant_brain.core import optional_yahoo


def test_default_provider_refuses_without_import_or_network(monkeypatch):
    monkeypatch.delenv('QUANT_YFINANCE_ENABLED', raising=False)
    monkeypatch.setattr(optional_yahoo.importlib,'import_module',lambda *a: pytest.fail('Imported disabled provider'))
    for method,args in [('Ticker',('SYNTH.NS',)),('download',('SYNTH.NS',)),('Search',('Synthetic',))]:
        with pytest.raises(optional_yahoo.YahooUnavailable) as error:
            getattr(optional_yahoo.yf,method)(*args)
        assert error.value.code=='provider_disabled'


def test_opt_in_with_missing_dependency_has_explicit_error(monkeypatch):
    monkeypatch.setenv('QUANT_YFINANCE_ENABLED','1')
    def absent(*args): raise ImportError('synthetic missing optional dependency')
    monkeypatch.setattr(optional_yahoo.importlib,'import_module',absent)
    with pytest.raises(optional_yahoo.YahooUnavailable) as error:
        optional_yahoo.yf.Ticker('SYNTH.NS')
    assert error.value.code=='provider_not_installed'


def test_registered_local_catalog_permissions_and_owner_partition(tmp_path,monkeypatch):
    from quant_brain.mcp import server
    from quant_brain.core import thesis_runtime
    from quant_brain.core.fact_store import FactStore
    from quant_brain.core.http_security import authenticated_owner
    from quant_brain.core.tool_policy import annotations_for
    store=FactStore(tmp_path/'local.sqlite')
    monkeypatch.setattr(thesis_runtime,'get_thesis_service',lambda:SimpleNamespace(store=store))
    monkeypatch.delenv('QUANT_YFINANCE_ENABLED',raising=False)
    item={'exchange':'NSE','symbol':'SYNTH','entity_id':'IN:SYNTH','security_type':'EQUITY'}
    def call(owner):
        token=authenticated_owner.set(owner)
        try:
            return server.register_listings([item])
        finally:
            authenticated_owner.reset(token)
    monkeypatch.setenv('QUANT_READ_ONLY','1')
    assert call('alice')['code']=='read_only_mode'
    assert not store.path.exists()
    monkeypatch.delenv('QUANT_READ_ONLY')
    result=call('alice')
    assert result['verification_status']=='unverified' and result['network_used'] is False
    from quant_brain.markets.nse import NSEAdapter
    assert NSEAdapter(store.path).search('bob')['result']['listings']==[]
    assert NSEAdapter(store.path).resolve('alice','SYNTH')['result']['listing']['entity_id']=='IN:SYNTH'
    ann=annotations_for('register_listings')
    assert not ann.readOnlyHint and ann.destructiveHint and not ann.openWorldHint


def test_server_and_local_registration_do_not_import_yfinance(tmp_path):
    # Import blocker also catches accidental imports when optional tests install Yahoo.
    script=r'''
import importlib.abc,importlib.util,sys,asyncio,json
original_find_spec=importlib.util.find_spec
importlib.util.find_spec=lambda name,*a,**k: None if name=='yfinance' or name.startswith('yfinance.') else original_find_spec(name,*a,**k)
class NoYahoo(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path=None,target=None):
  if fullname=='yfinance' or fullname.startswith('yfinance.'):
   raise ImportError('optional provider deliberately absent')
sys.meta_path.insert(0,NoYahoo())
from quant_brain.mcp.server import mcp
from quant_brain.core.http_security import authenticated_owner
async def run():
 names={x.name for x in await mcp.list_tools()}
 assert 'register_listings' in names and 'nse_resolve_company' in names
 token=authenticated_owner.set('offline-check')
 try:
  result=await mcp.call_tool('register_listings',{'listings':[{'exchange':'NSE','symbol':'SYNTH','entity_id':'IN:SYNTH','security_type':'EQUITY'}]})
  assert 'user_supplied' in str(result)
  result=await mcp.call_tool('nse_resolve_company',{'query':'SYNTH'})
  assert 'local_catalog_only' in str(result)
 finally: authenticated_owner.reset(token)
 assert 'yfinance' not in sys.modules
asyncio.run(run())
'''
    env={**os.environ,'QUANT_RESEARCH_DB':str(tmp_path/'research.sqlite'),'QUANT_YFINANCE_ENABLED':'0',
         'QUANT_THESIS_ENABLED':'1','QUANT_TELEMETRY_ENABLED':'0','QUANT_READ_ONLY':'0',
         'PYTHONPATH':str(Path(__file__).parents[1]/'src')}
    result=subprocess.run([sys.executable,'-c',script],env=env,cwd=tmp_path,capture_output=True,text=True,timeout=45)
    assert result.returncode==0,result.stderr[-3000:]
