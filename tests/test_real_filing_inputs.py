"""Opt-in integration tests against actual official documents downloaded separately.

Set QUANT_REAL_FILINGS_DIR to a directory with the three documented input files.
No network, credentials, personal fixtures or redistributed filing PDFs in Git.
Expected raw values were checked against the rendered Indian statement and SEC
records independently of this parser. This is a bounded integration test, not
an accuracy benchmark across companies or layouts.
"""
import base64
import json
import os
from datetime import datetime, timezone
from decimal import Decimal, localcontext
from pathlib import Path

import pytest

from quant_brain.core.filing_service import FilingService
from quant_brain.core.fact_service import FactService
from quant_brain.core.fact_store import FactStore
from scripts.ops.export_evidence_pack import build_pack, verify_pack

INPUTS=os.environ.get("QUANT_REAL_FILINGS_DIR")
pytestmark=pytest.mark.skipif(not INPUTS,reason="set QUANT_REAL_FILINGS_DIR to run real official-document checks")


def doc(country,standalone=False):
    if country=="IN":
        filename="india-standalone.pdf" if standalone else "india-consolidated.pdf"
        return dict(market="IN",entity_id="IN:RELIANCE",entity_name="Reliance Industries Limited",
                    pages=[9] if standalone else [8],available_at="2025-08-07T00:00:00+05:30",
                    source_url="https://www.ril.com/ar2024-25/pdf/"+("Standalone" if standalone else "Consolidated")+"-Financial-Statements.pdf",
                    content_base64=base64.b64encode((Path(INPUTS)/filename).read_bytes()).decode())
    return dict(market="US",entity_id="US:0000320193",entity_name="Apple Inc.",accession="0000320193-24-000123",
                source_url="https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json",
                content_base64=base64.b64encode((Path(INPUTS)/"us-companyfacts.json").read_bytes()).decode())


def request(country,metric="revenue"):
    old,new=("2024-03-31","2025-03-31") if country=="IN" else ("2023-09-30","2024-09-28")
    return dict(operation="compare_periods",inputs=[dict(document=0,metric=metric,period_end=old),dict(document=0,metric=metric,period_end=new)])


@pytest.mark.parametrize("country,expected",[("IN",{"revenue":("914472","980136"),"net_income":("79020","81309")}),
                                            ("US",{"revenue":("383285000000","391035000000"),"net_income":("96995000000","93736000000")})])
def test_real_sources_to_answers_and_verifiable_pack(tmp_path,country,expected):
    service=FilingService(tmp_path/"run.sqlite3")
    result=service.analyze("local-validation",[doc(country)],[request(country,m) for m in expected],as_of="2026-01-01T00:00:00Z")
    assert all(a["status"]=="computed" for a in result["answers"])
    facts={f["id"]:f for f in result["facts"]}
    calculations={c["id"]:c for c in result["calculations"]}
    for answer,(metric,values) in zip(result["answers"],expected.items()):
        selected=[facts[fid] for fid in answer["fact_ids"]]
        assert [f["value"] for f in selected]==list(values)
        with localcontext() as context:
            context.prec=80
            growth=(Decimal(values[1])-Decimal(values[0]))/abs(Decimal(values[0]))*100
            calc=calculations[answer["calculation_ids"][0]]
            assert Decimal(calc["value"])==growth
        for f in selected:
            assert f["source_locator"] and f["extraction_status"]=="unverified"
        if country=="US":
            source=json.loads((Path(INPUTS)/"us-companyfacts.json").read_bytes())
            for f in selected:
                pointer=f["source_locator"].split(";",1)[0].removeprefix("json:")
                node=source
                for key in pointer.strip("/").split("/"): node=node[int(key)] if isinstance(node,list) else node[key]
                assert str(node["val"])==f["value"] and node["accn"]=="0000320193-24-000123"
    if country=="US":assert any("53-week" in w for c in result["calculations"] for w in c["warnings"])
    evidence=FactService(FactStore(service.store.path)).get_run_evidence("local-validation",result["job_id"])
    pack=build_pack(evidence,datetime.now(timezone.utc))
    assert verify_pack(pack)
    assert len(pack["calculations"])==4


def test_real_standalone_consolidated_and_historical_refusals(tmp_path):
    service=FilingService(tmp_path/"run.sqlite3")
    comparison=request("IN");comparison["inputs"][1]["document"]=1
    result=service.analyze("local-validation",[doc("IN"),doc("IN",True)],[comparison],as_of="2026-01-01T00:00:00Z")
    assert result["answers"][0]["code"]=="basis_mismatch" and result["calculations"]==[]
    historical=service.analyze("local-validation",[doc("US")],[request("US")],as_of="2024-10-01T00:00:00Z")
    assert historical["answers"][0]["code"]=="not_available_as_of"
    assert historical["facts"]==[] and historical["report"]["evidence"]==[]


@pytest.mark.parametrize("country,metric,values,page",[
    ("IN","revenue",("914472","980136"),8),
    ("IN","net_income",("79020","81309"),8),
    ("IN","profit_after_tax",("78633","80787"),8),
    ("IN","total_assets",("1755986","1950121"),7),
    ("IN","operating_cash_flow",("158788","178703"),10),
    ("IN","basic_eps",("51.45","51.47"),8),
    ("US","revenue",("383285000000","391035000000"),None),
    ("US","net_income",("96995000000","93736000000"),None),
    ("US","operating_income",("114301000000","123216000000"),None),
    ("US","total_assets",("352583000000","364980000000"),None),
    ("US","operating_cash_flow",("110543000000","118254000000"),None),
    ("US","research_and_development",("29915000000","31370000000"),None),
    ("US","gross_profit",("169148000000","180683000000"),None),
    ("US","diluted_eps",("6.13","6.08"),None),
])
def test_real_document_plus_question_all_metric_pairs(country,metric,values,page):
    from quant_brain.core.filing_service import inspect_filings
    d=doc(country)
    if page:d["pages"]=[page]
    years="FY2024 to FY2025" if country=="IN" else "FY2023 to FY2024"
    r=inspect_filings([d],question=f"How did {metric} change from {years}?",as_of="2026-01-01T00:00:00Z")
    assert r["answers"][0]["status"]=="computed",r["answers"]
    facts={f["id"]:f for f in r["facts"]};selected=[facts[i] for i in r["answers"][0]["fact_ids"]]
    assert [f["value"] for f in selected]==list(values)
    if metric=="total_assets":assert all(f["period_type"]=="instant" for f in selected)
    if metric.endswith("eps"):assert all(f["kind"]=="per_share" and f["scale"]=="ones" for f in selected)
    with localcontext() as context:
        context.prec=80;old,new=map(Decimal,values);expected=(new-old)/abs(old)*100
        growth=next(c for c in r["calculations"] if c["operation"]=="pct_change")
        assert Decimal(growth["value"])==expected



def test_real_full_annual_report_extracts_statements_within_bounded_worker():
    from quant_brain.core.filing_service import inspect_filings
    d=doc("IN");d.pop("pages",None)
    r=inspect_filings([d],question="How did revenue change from FY2024 to FY2025?",as_of="2026-01-01T00:00:00Z")
    assert r["answers"][0]["status"]=="computed",r["answers"]
    c=next(c for c in r["calculations"] if c["operation"]=="pct_change")
    assert [i["raw_value"].replace(",","") for i in c["inputs"]]==["914472","980136"]
