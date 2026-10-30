"""Synthetic parser/contract regressions; real documents are tested separately and never vendored."""
import asyncio
import base64
import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from quant_brain.core.filing_parser import parse_filing
from quant_brain.core.filing_service import FilingService, FilingRunStore, inspect_filings
from quant_brain.core.financial_facts import InsufficientEvidence
from quant_brain.core.fact_service import FactService
from quant_brain.core.fact_store import FactStore


def sec_data(*, newest=120, duplicate=False):
    records=[dict(start="2023-01-01",end="2023-12-31",val=100,accn="0000000001-25-000001",form="10-K",filed="2025-02-01"),
             dict(start="2024-01-01",end="2024-12-31",val=newest,accn="0000000001-25-000001",form="10-K",filed="2025-02-01"),
             dict(start="2024-01-01",end="2024-12-31",val=999,accn="0000000001-26-000002",form="10-K/A",filed="2026-02-01")]
    if duplicate: records.append({**records[1],"val":130})
    return json.dumps(dict(cik=1,entityName="Demo Corp",facts={"us-gaap":{"Revenues":{"units":{"USD":records}}}})).encode()


def document(body=None,**changes):
    return dict(market="US",entity_id="US:0000000001",entity_name="Demo Corp",
                accession="0000000001-25-000001",content_base64=base64.b64encode(body or sec_data()).decode(),**changes)


def comparison(operation="compare_periods",**changes):
    return dict(operation=operation,inputs=[dict(document=0,metric="revenue",period_end="2023-12-31"),
                                           dict(document=0,metric="revenue",period_end="2024-12-31")],**changes)


def test_sec_accession_prevents_later_restatement_and_binds_source_location():
    result=inspect_filings([document()],[comparison()],as_of="2025-03-01T00:00:00Z")
    assert result["answers"][0]["status"]=="computed"
    assert {f["value"] for f in result["facts"]}=={"100","120"}
    assert {c["value"] for c in result["calculations"]}=={"20"}
    assert all("accession=0000000001-25-000001" in f["source_locator"] for f in result["facts"])
    assert result["snapshots"][0]["content_hash"]==hashlib.sha256(sec_data()).hexdigest()
    assert result["report"]["verification_basis"]=="deterministic_extraction"
    assert not result["report"]["verified_claim_ids"]


@pytest.mark.parametrize("as_of",["2025-01-31T23:59:59Z","2025-02-01T15:00:00Z"])
def test_as_of_excludes_values_from_answer_pack_and_database(tmp_path,as_of):
    service=FilingService(tmp_path/"facts.sqlite3")
    out=service.analyze("owner",[document()],[comparison()],as_of=as_of)
    assert out["answers"][0]["code"]=="not_available_as_of"
    assert out["facts"]==[] and out["calculations"]==[] and out["report"]["claims"]==[]
    assert service.store.list_facts("owner")==[]
    assert out["report"]["source_retrievals"]=={}


def test_conflicting_values_are_refused():
    out=inspect_filings([document(sec_data(duplicate=True))],[comparison()])
    assert out["answers"][0]["status"]=="refused"
    assert out["answers"][0]["code"]=="insufficient_evidence"


@pytest.mark.parametrize("changes",[{"entity_id":"US:0000000002"},{"entity_name":"Wrong Corp"},{"accession":None}])
def test_wrong_identity_or_missing_accession_refused(changes):
    doc=document();doc.update(changes)
    out=inspect_filings([doc],[comparison()])
    assert out["answers"][0]["code"]=="insufficient_evidence" and not out["facts"]


def test_missing_metric_refuses_without_a_guessed_answer():
    request=comparison();request["inputs"][1]["metric"]="invented_metric"
    out=inspect_filings([document()],[request])
    assert out["answers"][0]["status"]=="refused" and not out["calculations"]


def test_repeated_import_is_immutable_and_owner_scoped(tmp_path):
    service=FilingService(tmp_path/"facts.sqlite3")
    a=service.analyze("alice",[document()],[comparison()])
    b=service.analyze("alice",[document()],[comparison()])
    assert a["job_id"]!=b["job_id"]
    assert len(service.store.list_facts("alice"))==2
    assert service.store.get_run("bob",a["job_id"]) is None
    facts=FactService(FactStore(service.store.path))
    assert facts.get_run_evidence("alice",a["job_id"])["report_available"]
    with pytest.raises(InsufficientEvidence):facts.get_run_evidence("bob",a["job_id"])


def pdf_page(basis="Consolidated",currency="INR",values=("120","100")):
    # Fixed columns model actual layout extraction, including a note reference before values.
    lines=["Demo Corp",f"{basis} Statement of Profit and Loss","For the year ended 31st March, 2025",f"({currency} in crore)",
           "Notes".ljust(42)+"2024-25".center(20)+"2023-24".center(20),
           "Revenue from Operations".ljust(42)+values[0].center(20)+values[1].center(20)]
    return dict(page=1,text="\n".join(lines),font_currencies=[])


def india_doc():
    return dict(market="IN",entity_id="IN:DEMO",entity_name="Demo Corp",
                content_base64=base64.b64encode(b"%PDF-synthetic-test").decode(),available_at="2025-05-01T00:00:00Z")


def india_comparison():
    c=comparison(); c["inputs"][0]["period_end"]="2024-03-31";c["inputs"][1]["period_end"]="2025-03-31"
    return c


def test_pdf_units_dates_basis_and_locations(monkeypatch):
    monkeypatch.setattr("quant_brain.core.filing_parser._pdf_pages",lambda *_:[pdf_page()])
    out=inspect_filings([india_doc()],[india_comparison()])
    assert {f["scale"] for f in out["facts"]}=={"crore"}
    assert {f["currency"] for f in out["facts"]}=={"INR"}
    assert {f["basis"] for f in out["facts"]}=={"consolidated"}
    assert all("pdf:page=1;line=" in f["source_locator"] for f in out["facts"])
    assert {c["value"] for c in out["calculations"]}=={"20","200000000"}


def test_pdf_dash_is_not_zero(monkeypatch):
    monkeypatch.setattr("quant_brain.core.filing_parser._pdf_pages",lambda *_:[pdf_page(values=("120","—"))])
    out=inspect_filings([india_doc()],[india_comparison()])
    assert out["answers"][0]["code"]=="insufficient_evidence"
    assert next(f for f in out["facts"] if f["value"] is None)["missing_reason"]


@pytest.mark.parametrize("page",[pdf_page(currency=""),pdf_page(basis=""),dict(page=1,text="Demo Corp scanned image",font_currencies=[])])
def test_pdf_ambiguous_currency_basis_or_scan_refused(monkeypatch,page):
    monkeypatch.setattr("quant_brain.core.filing_parser._pdf_pages",lambda *_:[page])
    out=inspect_filings([india_doc()],[india_comparison()])
    assert out["answers"][0]["code"]=="insufficient_evidence" and not out["calculations"]


def test_pdf_unknown_publication_date_refuses_by_default(monkeypatch):
    monkeypatch.setattr("quant_brain.core.filing_parser._pdf_pages",lambda *_:[pdf_page()])
    d=india_doc();d.pop("available_at")
    out=inspect_filings([d],[india_comparison()])
    assert out["answers"][0]["code"]=="not_available_as_of" and not out["facts"]


def test_basis_mismatch_stops_only_affected_comparison(monkeypatch):
    pages=iter([[pdf_page("Standalone")],[pdf_page("Consolidated")]])
    monkeypatch.setattr("quant_brain.core.filing_parser._pdf_pages",lambda *_:next(pages))
    d=india_doc();d2={**d,"content_base64":base64.b64encode(b"%PDF-other-synthetic").decode()}
    bad=india_comparison();bad["inputs"][0]["document"]=1
    out=inspect_filings([d,d2],[bad,india_comparison()])
    assert out["answers"][0]["code"]=="basis_mismatch"
    assert out["answers"][1]["status"]=="computed"


def inline_body(extra="",sign="",value="120"):
    return f'''<html><ix:nonNumeric name="dei:EntityRegistrantName">Demo Corp</ix:nonNumeric>
      <xbrli:context id="a"><xbrli:entity><xbrli:identifier>1</xbrli:identifier>{extra}</xbrli:entity>
      <xbrli:period><xbrli:startDate>2024-01-01</xbrli:startDate><xbrli:endDate>2024-12-31</xbrli:endDate></xbrli:period></xbrli:context>
      <xbrli:unit id="usd"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>
      <ix:nonFraction name="us-gaap:Revenues" contextRef="a" unitRef="usd" scale="6" {sign}>{value}</ix:nonFraction></html>'''.encode()


def test_inline_xbrl_scale_sign_and_context():
    out=parse_filing(inline_body(sign='sign="-"'),market="US",entity_id="US:0000000001",entity_name="Demo Corp")
    assert out.facts[0].value==Decimal(-120) and out.facts[0].scale=="million"
    assert out.facts[0].period_start.isoformat()=="2024-01-01"
    assert "context=a" in out.facts[0].source_locator


def test_inline_excludes_dimensional_segment_facts():
    with pytest.raises(InsufficientEvidence):
        parse_filing(inline_body(extra="<xbrli:segment><xbrldi:explicitMember>Segment</xbrldi:explicitMember></xbrli:segment>"),
                     market="US",entity_id="US:0000000001",entity_name="Demo Corp")


@pytest.mark.parametrize("url",["http://www.sec.gov/a","https://127.0.0.1/a","https://www.sec.gov.evil.test/a","https://www.sec.gov/a?token=secret","https://user:pass@www.sec.gov/a"])
def test_fetch_rejects_unsafe_urls_before_network(url):
    from quant_brain.core.filing_fetch import fetch_filing
    with pytest.raises(ValueError):fetch_filing(url)


def test_document_limits_and_local_paths_cannot_enter_mcp():
    for doc in [{**document(),"path":"/private/file"},{**document(),"url":"https://www.sec.gov/file"},{**document(),"content_base64":"invalid"}]:
        with pytest.raises(ValueError):inspect_filings([doc],[comparison()])


def test_failed_save_rolls_back_facts_and_run(tmp_path,monkeypatch):
    store=FilingRunStore(tmp_path/"facts.sqlite3")
    monkeypatch.setattr(store,"MAX_CALCULATIONS",0)
    service=FilingService();service.store=store
    with pytest.raises(ValueError):service.analyze("alice",[document()],[comparison()])
    assert store.list_facts("alice")==[]
    with store._connection() as c:
        table=c.execute("SELECT 1 FROM sqlite_master WHERE name='filing_runs'").fetchone()
        assert table is None or c.execute("SELECT COUNT(*) FROM filing_runs").fetchone()[0]==0


def test_mcp_auth_read_only_and_persisted_paths(tmp_path,monkeypatch):
    import quant_brain.mcp.server as server
    from quant_brain.core.http_security import authenticated_owner
    monkeypatch.setenv("QUANT_RESEARCH_ENABLED","1")
    from quant_brain.core.fact_service import FactService
    monkeypatch.setattr("quant_brain.core.fact_runtime.get_fact_service",lambda:FactService(FactStore(tmp_path/"fact.sqlite3")))
    token=authenticated_owner.set(None)
    try:assert "error" in server.inspect_filing(document(),[comparison()])
    finally:authenticated_owner.reset(token)
    token=authenticated_owner.set("alice")
    try:
        read=server.inspect_filing(document(),[comparison()])
        assert read["answers"][0]["status"]=="computed" and not (tmp_path/"fact.sqlite3").exists()
        saved=server.analyze_filings([document()],[comparison()])
        assert saved["job_id"].startswith("filing-")
        assert server.get_run_evidence(saved["job_id"])["report_available"]
    finally:authenticated_owner.reset(token)


def test_failed_document_does_not_hide_other_comparisons(monkeypatch):
    from quant_brain.core.financial_facts import ProviderUnavailable
    monkeypatch.setattr("quant_brain.core.filing_fetch.fetch_filing",lambda _:(_ for _ in ()).throw(ProviderUnavailable("official source unavailable")))
    bad=document();bad.pop("content_base64");bad["url"]="https://data.sec.gov/unavailable.json"
    failed=comparison();failed["inputs"][0]["document"]=1
    result=inspect_filings([document(),bad],[comparison(),failed])
    assert result["answers"][0]["status"]=="computed"
    assert result["answers"][1]["code"]=="provider_unavailable"
    assert result["report"]["run_metadata"]["comparison_coverage"]=={"requested":2,"computed":1,"refused":1}


def test_duplicate_json_keys_are_not_silently_accepted():
    body=sec_data().replace(b'"val": 120',b'"val": 120, "val": 999')
    result=inspect_filings([document(body)],[comparison()])
    assert result['facts']==[]
    assert result['answers'][0]['status']=='refused'
    assert any('malformed_filing' in warning for warning in result['report']['warnings'])


def test_zero_is_preserved_but_percentage_change_refuses(monkeypatch):
    monkeypatch.setattr("quant_brain.core.filing_parser._pdf_pages",lambda *_:[pdf_page(values=("120","0"))])
    result=inspect_filings([india_doc()],[india_comparison()])
    assert result["answers"][0]["code"]=="insufficient_evidence"
    assert any(f["value"]=="0" and f["missing_reason"] is None for f in result["facts"])


@pytest.mark.parametrize("refuse",[False,True])
def test_cli_local_document_to_exported_pack(tmp_path,refuse):
    from scripts.ops.analyze_filings import main
    from scripts.ops.export_evidence_pack import verify_pack
    (tmp_path/"filing.json").write_bytes(sec_data())
    d=document();d.pop("content_base64");d["path"]="filing.json"
    c=comparison()
    if refuse:c["inputs"][0]["metric"]="undisclosed_metric"
    manifest=tmp_path/"manifest.json"
    manifest.write_text(json.dumps({"documents":[d],"comparisons":[c]}))
    code=main(["--manifest",str(manifest),"--db",str(tmp_path/"db.sqlite3"),"--out-dir",str(tmp_path/"out")])
    assert code==(2 if refuse else 0)
    pack=json.loads((tmp_path/"out"/"evidence.json").read_text())
    assert verify_pack(pack) and (tmp_path/"out"/"evidence.md").exists()
    assert pack["run_metadata"]["comparisons"][0]["status"]==("refused" if refuse else "computed")


def test_filing_run_survives_legacy_worker_recovery(tmp_path):
    from quant_brain.core.research_store import ResearchStore
    db=tmp_path/"runs.sqlite3"
    service=FilingService(db)
    saved=service.analyze("alice",[document()],[comparison()])
    legacy=ResearchStore(db)
    orphan=legacy.create("alice","Legacy request",["DEMO.NS"],"quick")
    assert legacy.recover_interrupted()==1
    assert legacy.get("alice",orphan["id"])["status"]=="failed"
    assert service.store.get_run("alice",saved["job_id"])["status"]=="completed"


def test_rounded_answers_are_qualified_and_small_results_stay_nonzero():
    from quant_brain.core.filing_service import _display_result
    assert _display_result("0.000012345","percent").startswith("approximately 0.00001234")
    assert _display_result("7.1805369","percent")=="approximately 7.1805 percent"
    assert _display_result("1000000","USD ones")=="1,000,000 USD"


@pytest.mark.parametrize("as_of",[123,{},[]])
def test_invalid_as_of_is_refused_before_document_retrieval(as_of,monkeypatch):
    def unexpected(*_):raise AssertionError("no retrieval on invalid input")
    monkeypatch.setattr("quant_brain.core.filing_service.load_document",unexpected)
    with pytest.raises(ValueError):inspect_filings([document()],[comparison()],as_of=as_of)


def test_filing_tools_over_authenticated_mcp_http(tmp_path,monkeypatch):
    from starlette.testclient import TestClient
    from quant_brain.core.http_security import SecureMCPMiddleware
    import quant_brain.mcp.server as server
    db=tmp_path/"http.sqlite3"
    monkeypatch.setenv("QUANT_RESEARCH_ENABLED","1")
    monkeypatch.setattr("quant_brain.core.fact_runtime.get_fact_service",lambda:FactService(FactStore(db)))
    monkeypatch.setattr(server.mcp,"_session_manager",None)
    tokens={"alice":"a"*40,"bob":"b"*40}
    keys={owner:hashlib.sha256(token.encode()).hexdigest() for owner,token in tokens.items()}
    app=SecureMCPMiddleware(server.mcp.streamable_http_app(),keys=keys,requests_per_minute=200)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        counter=0
        def rpc(method,params,owner="alice"):
            nonlocal counter
            counter+=1
            response=client.post("/mcp",headers={"Authorization":"Bearer "+tokens[owner],
                "Accept":"application/json, text/event-stream","MCP-Protocol-Version":"2025-03-26"},
                json={"jsonrpc":"2.0","id":counter,"method":method,"params":params})
            assert response.status_code==200,response.text
            payload=(next(json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: "))
                     if response.headers.get("content-type","").startswith("text/event-stream") else response.json())
            assert "error" not in payload,payload
            return payload["result"]
        def call(name,args,owner="alice"):
            result=rpc("tools/call",{"name":name,"arguments":args},owner)
            assert not result.get("isError"),result
            return result.get("structuredContent") or json.loads(next(x["text"] for x in result["content"] if x["type"]=="text"))
        assert client.post("/mcp",json={}).status_code==401
        rpc("initialize",{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"filing-test","version":"1"}})
        read=call("inspect_filing",{"document":document(),"comparisons":[comparison()]})
        assert read["answers"][0]["status"]=="computed" and not db.exists()
        saved=call("analyze_filings",{"documents":[document()],"comparisons":[comparison()]})
        pack=call("get_run_evidence",{"job_id":saved["job_id"]})
        assert pack["report_available"] and len(pack["calculations"])==2
        assert call("get_run_evidence",{"job_id":saved["job_id"]},"bob")["code"]=="insufficient_evidence"


@pytest.mark.parametrize("limit",[0,-1,9*1024*1024,"100",True])
def test_http_upload_body_limit_cannot_be_unbounded(limit):
    from quant_brain.core.http_security import SecureMCPMiddleware
    with pytest.raises(ValueError):SecureMCPMiddleware(None,keys={},max_body_bytes=limit)


def test_public_entrypoint_accepts_filing_upload_larger_than_one_mib(tmp_path,monkeypatch):
    import quant_brain.mcp.server as server
    from starlette.testclient import TestClient
    from quant_brain.mcp.http import create_app
    monkeypatch.setattr(server.mcp,"_session_manager",None)
    monkeypatch.setenv("QUANT_RESEARCH_ENABLED","1")
    monkeypatch.setattr("quant_brain.core.fact_runtime.get_fact_service",lambda:FactService(FactStore(tmp_path/"upload.sqlite3")))
    token="a"*40
    monkeypatch.setattr("quant_brain.core.http_security.load_api_keys",lambda:{"alice":hashlib.sha256(token.encode()).hexdigest()})
    obj=json.loads(sec_data());obj["synthetic_padding"]="x"*900000
    d=document(json.dumps(obj).encode())
    headers={"Authorization":"Bearer "+token,"Accept":"application/json, text/event-stream","MCP-Protocol-Version":"2025-03-26"}
    with TestClient(create_app(), base_url="http://127.0.0.1") as client:
        initialized=client.post("/mcp",headers=headers,json={"jsonrpc":"2.0","id":0,"method":"initialize",
            "params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"upload-test","version":"1"}}})
        assert initialized.status_code==200
        response=client.post("/mcp",headers=headers,json={"jsonrpc":"2.0","id":1,"method":"tools/call",
            "params":{"name":"analyze_filings","arguments":{"documents":[d],"comparisons":[comparison()]}}})
        assert response.status_code==200,response.text[:200]
        payload=(next(json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: "))
                 if response.headers.get("content-type","").startswith("text/event-stream") else response.json())
        result=payload["result"]
        assert not result.get("isError"),result
        content=result.get("structuredContent") or json.loads(next(x["text"] for x in result["content"] if x["type"]=="text"))
        assert content["answers"][0]["status"]=="computed"


@pytest.mark.parametrize("chunked",[False,True])
def test_custom_upload_cap_still_rejects_oversized_requests(chunked):
    import httpx
    from starlette.responses import JSONResponse
    from quant_brain.core.http_security import SecureMCPMiddleware
    async def endpoint(scope,receive,send):await JSONResponse({"ok":True})(scope,receive,send)
    async def run():
        token="a"*40
        app=SecureMCPMiddleware(endpoint,keys={"alice":hashlib.sha256(token.encode()).hexdigest()},max_body_bytes=64)
        async def chunks():
            yield b"x"*40
            yield b"x"*40
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://test") as client:
            response=await client.post("/mcp",headers={"Authorization":"Bearer "+token},content=chunks() if chunked else b"x"*80)
        assert response.status_code==413
    asyncio.run(run())


@pytest.mark.parametrize("url_first",[False,True])
def test_upload_and_download_of_same_bytes_keep_distinct_provenance(tmp_path,monkeypatch,url_first):
    monkeypatch.setattr("quant_brain.core.filing_fetch.fetch_filing",lambda _:sec_data())
    upload={**document(),"source_url":"https://data.sec.gov/filing.json"}
    downloaded={k:v for k,v in upload.items() if k!="content_base64"}
    downloaded["url"]=downloaded.pop("source_url")
    service=FilingService(tmp_path/"runs.sqlite3")
    results=[service.analyze("alice",[d],[comparison()]) for d in ([downloaded,upload] if url_first else [upload,downloaded])]
    assert all(r["answers"][0]["status"]=="computed" for r in results)
    sources=[r["snapshots"][0] for r in results]
    assert sources[0]["id"]!=sources[1]["id"]
    assert sources[0]["content_hash"]==sources[1]["content_hash"]
    assert {s["provider"] for s in sources}=={"uploaded_filing","official_https_download"}
