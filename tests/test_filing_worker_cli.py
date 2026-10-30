"""A scheduler must not mistake degraded source coverage for a healthy check."""
import pytest
from quant_brain.cli import filing_worker as monitor_filings


@pytest.mark.parametrize('status,code',[('checked',0),('failed',1),('degraded',1),('lease_lost',1)])
def test_single_poll_exit_status(monkeypatch,tmp_path,status,code):
    class Monitor:
        def __init__(self,path): pass
        def poll_filing_watches(self,owner,asof): return {'results':[{'status':status}]}
    monkeypatch.setattr(monitor_filings,'FilingMonitor',Monitor)
    monkeypatch.setattr('sys.argv',['monitor_filings','--owner','synthetic','--db',str(tmp_path/'state')])
    assert monitor_filings.main() == code
