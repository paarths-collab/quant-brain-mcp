"""Regression cases from external accuracy, exposure and storage review."""
import hashlib
import json
import socket
import os
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace
import pytest
from quant_brain.core.filing_fetch import allowed_filing_url,fetch_filing_result
from quant_brain.core.filing_retrieval import RetrievalService,ArchiveCapacityError
from quant_brain.core.financial_facts import SourceSnapshot

URL='https://www.apple.com/report.pdf'

def test_exact_hosts_and_default_exchange_permission(monkeypatch):
    from quant_brain.core.source_permissions import SourcePermissionRequired
    assert not allowed_filing_url('https://community.apple.com/a.pdf')
    assert not allowed_filing_url('https://investor.apple.com/a.pdf')
    monkeypatch.delenv('QUANT_EXCHANGE_FETCH_ENABLED',raising=False)
    monkeypatch.setattr('quant_brain.core.filing_fetch.public_addresses',lambda *_:pytest.fail('No DNS without source permission'))
    with pytest.raises(SourcePermissionRequired):
        fetch_filing_result('https://nsearchives.nseindia.com/report.pdf')


def test_permission_checked_again_on_redirect(monkeypatch):
    from quant_brain.core.source_permissions import SourcePermissionRequired
    monkeypatch.delenv('QUANT_EXCHANGE_FETCH_ENABLED',raising=False)
    calls=[]
    monkeypatch.setattr('quant_brain.core.filing_fetch.public_addresses',lambda host:calls.append(host) or [(2,1,6,'',('8.8.8.8',443))])
    class Connection:
        sock=None
        def __init__(self,*a):pass
        def request(self,*a,**k):pass
        def getresponse(self):return SimpleNamespace(status=302,getheader=lambda k,default='':'https://nsearchives.nseindia.com/report.pdf')
        def close(self):pass
    monkeypatch.setattr('quant_brain.core.filing_fetch._PinnedHTTPS',Connection)
    with pytest.raises(SourcePermissionRequired):fetch_filing_result(URL)
    assert calls==['www.apple.com']


def test_old_host_archives_remain_readable_without_fetch(tmp_path,monkeypatch):
    import quant_brain.core.filing_fetch as fetch
    old='https://investor.apple.com/report.pdf'
    service=RetrievalService(tmp_path/'db')
    with monkeypatch.context() as m:
        m.setattr(fetch,'HOSTS',fetch.HOSTS|{'investor.apple.com'})
        key=service.archive('owner','entity',b'historical source',old)
    monkeypatch.setattr(fetch,'public_addresses',lambda *_:pytest.fail('Reading an archive must not resolve DNS'))
    assert not allowed_filing_url(old)
    assert service.read('owner','entity',key)[0]==b'historical source'


def test_retention_never_replaces_official_cache_with_upload(tmp_path,monkeypatch):
    service=RetrievalService(tmp_path/'db');service.MAX_ARCHIVES=2
    old=(datetime.now(timezone.utc)-timedelta(days=3)).isoformat()
    key=service.archive('owner','entity',b'official',URL,old)
    service.archive('owner','entity',b'uploaded',URL,origin='uploaded_filing')
    with pytest.raises(ArchiveCapacityError):service.archive('owner','entity',b'other',URL+'x')
    assert service.read('owner','entity',key)[0]==b'official'


def test_retention_removes_only_old_unreferenced_versions(tmp_path):
    service=RetrievalService(tmp_path/'db');service.MAX_ARCHIVES=2
    def ago(days):return (datetime.now(timezone.utc)-timedelta(days=days)).isoformat()
    key=service.archive('owner','entity',b'old',URL,ago(4))
    retained=service.archive('owner','entity',b'newer',URL,ago(3))
    current=service.archive('owner','entity',b'current',URL)
    with pytest.raises(KeyError):service.read('owner','entity',key)
    assert service.read('owner','entity',retained)[0]==b'newer'
    assert service.read('owner','entity',current)[0]==b'current'


def test_retention_preserves_source_bound_evidence(tmp_path):
    service=RetrievalService(tmp_path/'db');service.MAX_ARCHIVES=2
    old=(datetime.now(timezone.utc)-timedelta(days=4)).isoformat()
    key=service.archive('owner','entity',b'pinned',URL,old)
    service.store.add_snapshot('owner',SourceSnapshot(id='source-proof',provider='synthetic',retrieved_at=datetime.now(timezone.utc),content_hash=hashlib.sha256(b'pinned').hexdigest()))
    service.archive('owner','entity',b'newer',URL,(datetime.now(timezone.utc)-timedelta(days=3)).isoformat())
    with pytest.raises(ArchiveCapacityError):service.archive('owner','entity',b'current',URL)
    assert service.read('owner','entity',key)[0]==b'pinned'


def test_unrelated_sec_submissions_do_not_fill_archive(tmp_path,monkeypatch):
    from quant_brain.core.filing_monitor import FilingMonitor
    from tests.test_filing_monitor import companyfacts,A2,CUTOFF,ENTITY,OWNER
    monitor=FilingMonitor(tmp_path/'db');monitor.retrieval.MAX_ARCHIVES=2
    count=[0]
    def get(path):
        count[0]+=1
        return json.dumps({'cik':1,'noise':count[0],'filings':{'recent':{'form':['10-Q'],'accessionNumber':[A2],'filingDate':['2025-08-01']}}} if 'submissions' in path else companyfacts()).encode()
    monkeypatch.setattr('quant_brain.core.filing_monitor._sec_get',get)
    for _ in range(8):assert monitor.sync_company_filings(OWNER,ENTITY,CUTOFF)['imports']
    assert monitor.retrieval.usage(OWNER)['archives']==1


def test_storage_capacity_is_not_an_sec_outage(tmp_path,monkeypatch):
    from quant_brain.core.filing_monitor import FilingMonitor
    from tests.test_filing_monitor import companyfacts,A2,CUTOFF,ENTITY,OWNER
    monitor=FilingMonitor(tmp_path/'db');monitor.retrieval.MAX_ARCHIVES=1
    monitor.retrieval.archive(OWNER,'other',b'retained',URL,origin='uploaded_filing')
    monkeypatch.setattr('quant_brain.core.filing_monitor._sec_get',lambda path:json.dumps({'cik':1,'filings':{'recent':{'form':['10-Q'],'accessionNumber':[A2],'filingDate':['2025-08-01']}}} if 'submissions' in path else companyfacts()).encode())
    with pytest.raises(ArchiveCapacityError):monitor.sync_company_filings(OWNER,ENTITY,CUTOFF)
    attempt=monitor.get_filing_source_status(OWNER,ENTITY)['last_check']['attempts'][0]
    assert attempt['provider']=='local_storage' and attempt['code']=='archive_capacity_exceeded'


@pytest.mark.parametrize('address',['64:ff9b::7f00:1','64:ff9b::a00:1','64:ff9b:1::808:808'])
def test_nat64_private_destinations_rejected(monkeypatch,address):
    from quant_brain.core.research_evidence import public_addresses
    monkeypatch.setattr('quant_brain.core.research_evidence.subprocess.run',lambda *a,**k:SimpleNamespace(stdout=json.dumps([[socket.AF_INET6,1,6,'',[address,443,0,0]]])))
    with pytest.raises(ValueError,match='non-public'):public_addresses('www.apple.com')


def test_pdf_disable_rejects_preprocessing_before_fetch_or_spawn(tmp_path,monkeypatch):
    from quant_brain.core.document_processing import preprocess_pdf
    from quant_brain.core.filing_documents import FilingDocuments
    monkeypatch.setenv('QUANT_PDF_ENABLED','0')
    monkeypatch.setattr('quant_brain.core.document_processing.subprocess.Popen',lambda *a,**k:pytest.fail('Disabled native worker'))
    assert preprocess_pdf(b'%PDF-',repair=True)['code']=='pdf_processing_disabled'
    service=FilingDocuments(tmp_path/'db')
    monkeypatch.setattr(service.archive,'retrieve',lambda *a,**k:pytest.fail('Disabled download'))
    assert service.preprocess_filing('owner','IN:DEMO',source_url=URL,repair=True)['code']=='pdf_processing_disabled'


@pytest.mark.skipif(os.name!='posix',reason='POSIX native process controls')
def test_pdf_monitor_kills_on_memory_breach(monkeypatch):
    from quant_brain.core import pdf_process as worker
    class Event:
        def __init__(self):self.flag=False
        def wait(self,*a):return False
        def set(self):self.flag=True
        def is_set(self):return self.flag
    class Thread:
        def __init__(self,target,**k):self.target=target
        def start(self):self.target()
        def join(self,**k):pass
    class Process:
        pid=123;returncode=-9
        def communicate(self,*a,**k):return b'',None
    killed=[]
    monkeypatch.setattr(worker.sys,'platform','darwin')
    monkeypatch.setattr(worker.threading,'Event',Event)
    monkeypatch.setattr(worker.threading,'Thread',Thread)
    monkeypatch.setattr(worker.subprocess,'run',lambda *a,**k:SimpleNamespace(stdout=b'123 9999999\n'))
    monkeypatch.setattr(worker.subprocess,'Popen',lambda *a,**k:Process())
    monkeypatch.setattr(worker.os,'killpg',lambda pid,sig:killed.append(pid))
    with pytest.raises(worker.PDFWorkerFailure,match='memory_limit'):worker.run_pdf_worker('worker.py',b'input','{}')
    assert killed==[123]


def test_pdf_stream_amplification_refused_before_native_scan(monkeypatch):
    from io import BytesIO
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject,NameObject
    from quant_brain.core.filing_pdf_worker import preflight
    writer=PdfWriter();page=writer.add_blank_page(20,20)
    stream=DecodedStreamObject();stream.set_data(b'0 0 m\n'*(2*1024*1024))
    page[NameObject('/Contents')]=writer._add_object(stream.flate_encode())
    out=BytesIO();writer.write(out)
    assert len(out.getvalue())<40*1024
    with pytest.raises(Exception,match='(?i)(maximum|limit|budget)'):preflight(out.getvalue())


def test_malformed_json_is_a_per_document_refusal():
    import base64
    from quant_brain.core.filing_service import inspect_filings
    from tests.test_filing_monitor import companyfacts,A1
    data=companyfacts();del data['facts']['us-gaap']['Revenues']['units']['USD'][0]['filed']
    document={'market':'US','entity_id':'US:0000000001','entity_name':'Demo Corp','accession':A1,'content_base64':base64.b64encode(json.dumps(data).encode()).decode()}
    result=inspect_filings([document],question='What was revenue in 2025?')
    assert any('malformed_filing' in w for w in result['report']['warnings'])
    assert result['facts']==[]


def test_local_removal_is_owner_scoped_and_refuses_active_watch(tmp_path):
    from quant_brain.core.filing_monitor import FilingMonitor
    from tests.test_filing_monitor import setup_thesis,OWNER,ENTITY
    from scripts.ops.manage_research import remove_record
    monitor=FilingMonitor(tmp_path/'db');_,thesis=setup_thesis(monitor)
    watch=monitor.watch_company_filings(OWNER,ENTITY,thesis)['id']
    with pytest.raises(ValueError):remove_record(tmp_path/'db','other','thesis',thesis)
    with monitor.store._connection() as db:
        db.execute('UPDATE desk_watches SET lease_until=? WHERE owner=? AND id=?',((datetime.now(timezone.utc)+timedelta(minutes=1)).isoformat(),OWNER,watch))
    with pytest.raises(ValueError,match='leases'):remove_record(tmp_path/'db',OWNER,'thesis',thesis)
    with monitor.store._connection() as db:db.execute('UPDATE desk_watches SET lease_until=NULL WHERE owner=?',(OWNER,))
    result=remove_record(tmp_path/'db',OWNER,'thesis',thesis)
    assert result['watches']==1 and result['theses']==1
    assert monitor.theses.list_theses(OWNER)['theses']==[]


def test_extraction_assertions_survive_saved_snapshot(tmp_path,monkeypatch):
    from quant_brain.core.filing_parser import parse_filing
    from tests.test_filing_workflow import pdf_page
    from quant_brain.core.fact_store import FactStore
    monkeypatch.setattr('quant_brain.core.filing_parser._pdf_pages',lambda *a:[pdf_page(currency='')])
    args=dict(market='IN',entity_id='IN:DEMO',entity_name='Demo Corp',currency_hint='INR')
    parsed=parse_filing(b'%PDF-synthetic',**args,_identity_inferred=True)
    store=FactStore(tmp_path/'db');store.add_snapshot('owner',parsed.snapshot)
    policy=store.get_snapshot('owner',parsed.snapshot.id).rights_policy
    assert 'document_inferred_not_registry_verified' in policy
    assert 'currency_hint=INR (caller assertion' in policy
    assert 'currency supplied by caller' in policy
    assert parse_filing(b'%PDF-synthetic',**args).snapshot.id!=parsed.snapshot.id


def test_cross_document_eps_does_not_infer_split_consistency():
    from quant_brain.core.filing_service import inspect_filings
    from tests.test_filing_workflow import sec_data,document
    body=sec_data().replace(b'Revenues',b'EarningsPerShareBasic').replace(b'"USD"',b'"USD/shares"')
    comparison={'operation':'compare_periods','inputs':[{'document':0,'metric':'basic_eps','period_end':'2023-12-31'},{'document':1,'metric':'basic_eps','period_end':'2024-12-31'}]}
    result=inspect_filings([document(body),document(body+b' ')],[comparison])
    assert result['answers'][0]['status']=='refused'
    assert 'split/bonus' in result['answers'][0]['reason']


def test_page_specific_provenance_has_distinct_source_identity(tmp_path,monkeypatch):
    from quant_brain.core.filing_monitor import FilingMonitor
    from tests.test_filing_workflow import india_doc,pdf_page
    def page(body,pages,*args):
        result=pdf_page(values=('120','100') if pages==[1] else ('130','90'))
        result['page']=pages[0]
        result['text']=result['text'].replace('Consolidated Statement','Unaudited Consolidated Statement')
        return [result]
    monkeypatch.setattr('quant_brain.core.filing_parser._pdf_pages',page)
    monitor=FilingMonitor(tmp_path/'db')
    first=monitor.ingest_company_filings('owner',[{**india_doc(),'pages':[1]}],'2026-01-01T00:00:00Z')['imports'][0]
    second=monitor.ingest_company_filings('owner',[{**india_doc(),'pages':[2]}],'2026-01-01T00:00:00Z')['imports'][0]
    assert first['snapshot']['id']!=second['snapshot']['id']
    assert len(monitor.store.list_facts('owner'))==4


def test_parser_upgrade_is_not_suppressed_as_an_old_duplicate(tmp_path,monkeypatch):
    from quant_brain.core.filing_monitor import FilingMonitor
    from tests.test_filing_workflow import document
    import quant_brain.core.filing_parser as parser
    monitor=FilingMonitor(tmp_path/'db')
    with monkeypatch.context() as context:
        context.setattr(parser,'PARSER_VERSION','synthetic-previous')
        first=monitor.ingest_company_filings('owner',[document()],'2025-06-01T00:00:00Z')['imports'][0]
    second=monitor.ingest_company_filings('owner',[document()],'2025-06-01T00:00:00Z')['imports'][0]
    assert not second['duplicate'] and set(first['fact_ids']).isdisjoint(second['fact_ids'])
    assert monitor.ingest_company_filings('owner',[document()],'2025-06-01T00:00:00Z')['imports'][0]['duplicate']


@pytest.mark.parametrize('token',['− 10','10 −','‑10','‒10','―10'])
def test_other_typeset_minuses_never_become_positive(monkeypatch,token):
    from quant_brain.core.filing_parser import parse_filing
    from tests.test_filing_workflow import pdf_page
    monkeypatch.setattr('quant_brain.core.filing_parser._pdf_pages',lambda *a:[pdf_page(values=(token,'100'))])
    parsed=parse_filing(b'%PDF-synthetic',market='IN',entity_id='IN:DEMO',entity_name='Demo Corp')
    assert all(f.value!=10 for f in parsed.facts if f.period_end.isoformat()=='2025-03-31')
