"""Question planning, instant/per-share dimensions and broader statement coverage."""
import asyncio
import base64
import json
from datetime import date
from decimal import Decimal

import pytest

from quant_brain.core.filing_parser import parse_filing
from quant_brain.core.filing_service import FilingService, inspect_filings
from quant_brain.core.financial_facts import FinancialFact, InsufficientEvidence, PeriodMismatch, UnitMismatch
from quant_brain.core.fact_engine import calculate

ACCN="0000000001-25-000001"

def rich_data():
    concepts={}
    for tag,values,unit in [
        ("Revenues",[100,120],"USD"),("NetIncomeLoss",[20,30],"USD"),
        ("GrossProfit",[40,50],"USD"),("OperatingIncomeLoss",[25,35],"USD"),
        ("NetCashProvidedByUsedInOperatingActivities",[70,80],"USD"),
        ("ResearchAndDevelopmentExpense",[5,6],"USD"),
        ("EarningsPerShareBasic",[1.2,1.5],"USD/shares"),
        ("EarningsPerShareDiluted",[1.1,1.4],"USD/shares"),
        ("Assets",[200,250],"USD"),
    ]:
        records=[]
        for year,value in zip([2023,2024],values):
            r=dict(end=f"{year}-12-31",val=value,accn=ACCN,form="10-K",filed="2025-02-01",fy=2024,fp="FY")
            if tag!="Assets":r["start"]=f"{year}-01-01"
            records.append(r)
        concepts[tag]={"units":{unit:records}}
    return json.dumps(dict(cik=1,entityName="Demo Corp",facts={"us-gaap":concepts})).encode()

def doc(**changes):
    d=dict(market="US",entity_id="US:0000000001",entity_name="Demo Corp",accession=ACCN,content_base64=base64.b64encode(rich_data()).decode())
    d.update(changes);return d

def question(text,**kw):return inspect_filings([doc()],question=text,as_of=kw.pop("as_of","2026-01-01T00:00:00Z"),**kw)


def test_annual_planner_does_not_substitute_newly_supported_quarters():
    data=json.loads(rich_data())
    for concept in data['facts']['us-gaap'].values():
        for records in concept['units'].values():
            for record in records:
                record['filed']='2025-08-01'
    records=data['facts']['us-gaap']['Revenues']['units']['USD']
    records.extend([dict(start='2024-10-01',end='2024-12-31',val=35,accn=ACCN,form='10-Q',filed='2025-08-01'),
                    dict(start='2025-04-01',end='2025-06-30',val=55,accn=ACCN,form='10-Q',filed='2025-08-01')])
    document=doc(content_base64=base64.b64encode(json.dumps(data).encode()).decode())
    result=inspect_filings([document],question='How did annual revenue change?',as_of='2026-01-01T00:00:00Z')
    assert result['answers'][0]['status']=='computed'
    assert next(c for c in result['calculations'] if c['operation']=='pct_change')['value']=='20'
    data['facts']['us-gaap']={'Revenues':{'units':{'USD':records[-2:]}}}
    document=doc(content_base64=base64.b64encode(json.dumps(data).encode()).decode())
    result=inspect_filings([document],question='How did annual revenue change?',as_of='2026-01-01T00:00:00Z')
    assert result['answers'][0]['status']=='refused' and not result['calculations']

@pytest.mark.parametrize("metric",["total_assets","operating_cash_flow","gross_profit","research_and_development","basic_eps","diluted_eps"])
def test_question_growth_for_new_metrics(metric):
    r=question(f"How did {metric} change from FY2023 to FY2024?")
    assert r["answers"][0]["status"]=="computed"
    assert r["report"]["run_metadata"]["question_plan"]["comparisons"][0]["inputs"][0]["metric"]==metric
    assert len(r["calculations"])==2

def test_instant_and_per_share_semantics_and_escaped_pointer():
    r=parse_filing(rich_data(),market="US",entity_id="US:0000000001",entity_name="Demo Corp",accession=ACCN)
    asset=next(f for f in r.facts if f.metric=="total_assets")
    assert asset.period_type=="instant" and asset.period_start==asset.period_end
    eps=next(f for f in r.facts if f.metric=="basic_eps")
    assert eps.kind=="per_share" and eps.raw_unit=="USD/share" and eps.scale=="ones"
    assert "/USD~1shares/" in eps.source_locator
    obj=json.loads(rich_data());node=obj
    for key in eps.source_locator.removeprefix("json:").split(";")[0].strip("/").split("/"):
        key=key.replace("~1","/").replace("~0","~");node=node[int(key)] if isinstance(node,list) else node[key]
    assert str(node["val"])==str(eps.value)

def test_dimension_guards_for_per_share_and_snapshot_flows():
    facts=parse_filing(rich_data(),market="US",entity_id="US:0000000001",entity_name="Demo Corp",accession=ACCN).facts
    end=date(2024,12,31)
    get=lambda metric:next(f for f in facts if f.metric==metric and f.period_end==end)
    with pytest.raises(UnitMismatch):calculate("ratio",[get("net_income"),get("basic_eps")])
    with pytest.raises(PeriodMismatch):calculate("ratio",[get("net_income"),get("total_assets")])
    with pytest.raises(ValueError):FinancialFact.model_validate({**get("total_assets").model_dump(),"period_start":date(2024,1,1)})
    with pytest.raises(ValueError):FinancialFact.model_validate({**get("basic_eps").model_dump(),"scale":"crore"})

def test_lookup_and_margin_expose_exact_source_and_plan():
    r=question("What was gross profit in FY2024?")
    assert r["answers"][0]["operation"]=="lookup" and not r["calculations"]
    assert r["report"]["claims"][0]["kind"]=="fact"
    assert next(iter(r["report"]["claim_states"].values()))["state"]=="source_extracted"
    r=question("What was the net margin in FY2024?")
    assert r["answers"][0]["status"]=="computed" and r["calculations"][0]["value"]=="0.25"

def test_single_target_year_selects_preceding_period_and_multiple_metrics():
    r=question("How did revenue change in FY2024?")
    assert next(c for c in r["calculations"] if c["operation"]=="pct_change")["value"]=="20"
    r=question("Compare revenue and operating cash flow for FY2023 versus FY2024")
    assert len(r["answers"])==2 and all(a["status"]=="computed" for a in r["answers"])


def test_compare_metrics_in_one_year_is_not_rewritten_as_growth():
    r=question("Compare revenue and net income in FY2024")
    assert len(r["answers"])==2 and all(a.get("operation")=="lookup" for a in r["answers"])
    assert not r["calculations"]


def test_difference_between_two_years_keeps_new_minus_old_convention():
    r=question("What is the difference between FY2023 and FY2024 revenue?")
    assert r["answers"][0]["status"]=="computed"
    assert next(c for c in r["calculations"] if c["operation"]=="difference")["value"]=="20"

@pytest.mark.parametrize("text",["What is EPS in FY2024?","What was profit margin in 2024?","Forecast next year's revenue","Why is the company good?","Do not use revenue; use earnings","How did revenue change from 2028 to 2029?"])
def test_ambiguous_unsupported_or_absent_questions_request_clarification(text):
    r=question(text)
    assert r["answers"][0]["status"]=="refused" and not r["calculations"]
    assert r["report"]["run_metadata"]["question_plan"]["status"]=="needs_clarification"

def test_as_of_from_question_is_enforced_and_conflict_cannot_be_ignored():
    r=inspect_filings([doc()],question="As of 2024-01-01, what was revenue in FY2023?")
    assert r["answers"][0]["code"]=="not_available_as_of" and not r["facts"] and not r["report"]["evidence"]
    with pytest.raises(InsufficientEvidence):question("As of 2024-01-01, what was revenue in FY2023?")

def test_causes_not_invented_from_numeric_growth():
    r=question("Why did revenue grow from FY2023 to FY2024?")
    assert r["answers"][0]["status"]=="computed"
    assert any("do not establish business causes" in w for w in r["report"]["warnings"])
    assert r["report"]["outcome"]=="mixed"


@pytest.mark.parametrize("text",[
    "What was revenue in Q1 FY2024?", "What was quarterly revenue in FY2024?",
    "What will revenue be next year?", "What is revenue CAGR?",
    "What is trailing twelve month revenue?", "What was average revenue?",
    "What is the combined revenue?", "Convert revenue to INR",
    "Should I invest based on revenue growth?",
])
def test_unsupported_scope_never_substitutes_an_annual_historical_value(text):
    r=question(text)
    assert r["answers"][0]["status"]=="refused" and not r["calculations"]


def offset_doc(*,same_calendar_year=False,omit_focus=False):
    obj=json.loads(rich_data())
    for concept in obj["facts"]["us-gaap"].values():
        for records in concept["units"].values():
            for r in records:
                old=r["end"].startswith("2023")
                r["fy"]=2022 if same_calendar_year else 2024
                r["end"]=("2022-01-01" if old else "2022-12-31") if same_calendar_year else ("2024-01-31" if old else "2025-01-31")
                if "start" in r:r["start"]=("2021-01-03" if old else "2022-01-02") if same_calendar_year else ("2023-02-01" if old else "2024-02-01")
                if omit_focus:r.pop("fy")
    return doc(content_base64=base64.b64encode(json.dumps(obj).encode()).decode())


def test_named_fiscal_year_does_not_mean_calendar_end_year():
    r=inspect_filings([offset_doc()],question="What was revenue in FY2024?",as_of="2026-01-01T00:00:00Z")
    selected=next(f for f in r["facts"] if f["id"]==r["answers"][0]["fact_ids"][0])
    assert selected["value"]=="120" and selected["period_end"]=="2025-01-31" and selected["fiscal_year"]==2024
    r=inspect_filings([offset_doc()],question="How did revenue change from FY2023 to FY2024?",as_of="2026-01-01T00:00:00Z")
    assert next(c for c in r["calculations"] if c["operation"]=="pct_change")["value"]=="20"
    r=inspect_filings([offset_doc()],question="What was revenue in calendar year 2024?",as_of="2026-01-01T00:00:00Z")
    assert r["answers"][0]["status"]=="refused"


def test_fiscal_week_years_can_end_twice_in_one_calendar_year():
    r=inspect_filings([offset_doc(same_calendar_year=True)],question="Compare revenue from FY2021 to FY2022",as_of="2026-01-01T00:00:00Z")
    assert r["answers"][0]["status"]=="computed"
    calc=next(c for c in r["calculations"] if c["operation"]=="pct_change")
    assert calc["value"]=="20" and [i["fiscal_year"] for i in calc["inputs"]]==["2021","2022"]


def test_unknown_fiscal_label_requires_exact_dates():
    d=offset_doc(omit_focus=True)
    r=inspect_filings([d],question="What was revenue in FY2024?",as_of="2026-01-01T00:00:00Z")
    assert r["answers"][0]["status"]=="refused"
    r=inspect_filings([d],question="What was revenue on 2025-01-31?",as_of="2026-01-01T00:00:00Z")
    assert r["answers"][0]["status"]=="computed"


def test_calendar_year_supported_when_the_actual_period_matches():
    r=question("What was revenue in calendar year 2024?")
    assert r["answers"][0]["status"]=="computed"


def test_yoy_wording_requests_growth():
    r=question("What was revenue YoY in FY2024?")
    assert next(c for c in r["calculations"] if c["operation"]=="pct_change")["value"]=="20"

def test_us_document_identity_and_unique_named_filing_can_be_inferred():
    r=inspect_filings([{"content_base64":base64.b64encode(rich_data()).decode()}],question="Using the 2024 10-K, how did revenue change from FY2023 to FY2024?")
    assert r["answers"][0]["status"]=="computed" and r["report"]["tickers"]==["US:0000000001"]
    assert r["snapshots"][0]["document_id"]==ACCN
    r=inspect_filings([{"content_base64":base64.b64encode(rich_data()).decode()}],question="How did revenue grow?")
    assert r["answers"][0]["status"]=="refused" # never choose an unrequested filing vintage

def test_multi_issuer_question_keeps_calculations_within_each_entity():
    second=json.loads(rich_data());second["cik"]=2;second["entityName"]="Other Corp"
    d2=doc(entity_id="US:0000000002",entity_name="Other Corp",content_base64=base64.b64encode(json.dumps(second).encode()).decode())
    r=inspect_filings([doc(),d2],question="Compare revenue growth for Demo and Other",as_of="2026-01-01T00:00:00Z")
    assert len(r["answers"])==2 and all(a["status"]=="computed" for a in r["answers"])
    assert all(len({i["entity_id"] for i in c["inputs"]})==1 for c in r["calculations"])

def test_question_plan_persists_and_is_owner_scoped(tmp_path):
    service=FilingService(tmp_path/"q.sqlite3")
    r=service.analyze("alice",[doc()],question="Compare revenue growth")
    assert service.store.get_run("bob",r["job_id"]) is None
    assert service.store.get_run("alice",r["job_id"])["report"]["run_metadata"]["question_plan"]["status"]=="planned"

def test_inline_snapshot_and_per_share_units():
    body=b'''<html><ix:nonNumeric name="dei:EntityRegistrantName">Demo Corp</ix:nonNumeric>
    <xbrli:context id="i"><xbrli:identifier>1</xbrli:identifier><xbrli:instant>2024-12-31</xbrli:instant></xbrli:context>
    <xbrli:context id="d"><xbrli:identifier>1</xbrli:identifier><xbrli:startDate>2024-01-01</xbrli:startDate><xbrli:endDate>2024-12-31</xbrli:endDate></xbrli:context>
    <xbrli:unit id="usd"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>
    <xbrli:unit id="eps"><xbrli:divide><xbrli:unitNumerator><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unitNumerator><xbrli:unitDenominator><xbrli:measure>xbrli:shares</xbrli:measure></xbrli:unitDenominator></xbrli:divide></xbrli:unit>
    <ix:nonFraction name="us-gaap:Assets" contextRef="i" unitRef="usd">250</ix:nonFraction>
    <ix:nonFraction name="us-gaap:EarningsPerShareDiluted" contextRef="d" unitRef="eps">1.4</ix:nonFraction></html>'''
    r=parse_filing(body,market="US",entity_id="US:0000000001",entity_name="Demo Corp")
    assert len(r.facts)==2
    assert next(f for f in r.facts if f.metric=="total_assets").period_type=="instant"
    assert next(f for f in r.facts if f.metric=="diluted_eps").kind=="per_share"

def test_mcp_document_plus_question_dispatch(tmp_path,monkeypatch):
    import quant_brain.mcp.server as server
    from quant_brain.core.fact_runtime import get_fact_service
    from quant_brain.core.fact_service import FactService
    from quant_brain.core.fact_store import FactStore
    from quant_brain.core.http_security import authenticated_owner
    monkeypatch.setattr("quant_brain.core.fact_runtime.get_fact_service",lambda:FactService(FactStore(tmp_path/"mcp.sqlite3")))
    async def run():
        token=authenticated_owner.set("alice")
        try:
            blocks=await server.mcp.call_tool("analyze_filings",{"documents":[doc()],"question":"How did revenue grow?"})
            return json.loads(blocks[0].text)
        finally:authenticated_owner.reset(token)
    r=asyncio.run(run());assert r["answers"][0]["status"]=="computed"


@pytest.mark.parametrize("text,value",[
    ("Subtract revenue from net income in FY2024.","-90"),
    ("Subtract net income from revenue in FY2024.","90"),
    ("What is net income minus revenue in FY2024?","-90"),
])
def test_question_subtraction_preserves_operand_direction(text,value):
    r=question(text)
    assert r["answers"][0]["status"]=="computed"
    assert next(c for c in r["calculations"] if c["operation"]=="difference")["value"]==value


@pytest.mark.parametrize("text",[
    "What is FY2023 revenue minus FY2024 revenue?",
    "What is revenue as a percentage of net income in FY2024?",
    "Subtract revenue divided by net income in FY2024.",
    "What is the growth of the ratio of revenue to net income in FY2024?",
    "How did net margin change in FY2024?",
])
def test_ambiguous_or_unsupported_arithmetic_is_not_a_different_answer(text):
    r=question(text)
    assert r["answers"][0]["status"]=="refused"
    assert r["report"]["run_metadata"]["question_plan"]["status"]=="needs_clarification"
    assert not r["calculations"]



def test_earnings_review_checks_cash_conversion_and_preserves_evidence(tmp_path):
    from quant_brain.core.earnings_review import review_document_earnings
    from quant_brain.core.fact_service import FactService
    from quant_brain.core.fact_store import FactStore
    from scripts.ops.export_evidence_pack import build_pack, verify_pack
    from datetime import datetime,timezone
    d=doc();raw=json.loads(rich_data());raw["facts"]["us-gaap"]["NetCashProvidedByUsedInOperatingActivities"]["units"]["USD"][1]["val"]=15
    d["content_base64"]=base64.b64encode(json.dumps(raw).encode()).decode()
    r=FilingService(tmp_path/"review.sqlite3").review_earnings("alice",d,"non_financial",as_of="2026-01-01T00:00:00Z")
    review=r["earnings_review"];assert review["coverage_status"]=="complete"
    codes={f["code"] for f in review["flags"]}
    assert {"profit_up_cash_flow_down","cash_below_reported_profit","cash_conversion_declined"}<=codes
    assert all(f["fact_ids"] and f["calculation_ids"] for f in review["flags"])
    service=FactService(FactStore(tmp_path/"review.sqlite3"));e=service.get_run_evidence("alice",r["job_id"])
    assert e["run_metadata"]["earnings_review"]==review
    assert verify_pack(build_pack(e,datetime.now(timezone.utc)))
    with pytest.raises(InsufficientEvidence):service.get_run_evidence("bob",r["job_id"])


@pytest.mark.parametrize("profile",["financial","unknown",""])
def test_earnings_review_needs_an_applicable_explicit_sector(profile):
    from quant_brain.core.earnings_review import review_document_earnings
    with pytest.raises((InsufficientEvidence,ValueError)):
        review_document_earnings(doc(),profile,"2026-01-01T00:00:00Z")


def test_earnings_review_asof_refusal_does_not_expose_future_values():
    from quant_brain.core.earnings_review import review_document_earnings
    from quant_brain.core.financial_facts import NotAvailableAsOf
    with pytest.raises(NotAvailableAsOf):review_document_earnings(doc(),"non_financial","2024-01-01T00:00:00Z")


def test_earnings_review_missing_revenue_is_partial_not_a_health_clearance():
    from quant_brain.core.earnings_review import review_document_earnings
    d=doc();raw=json.loads(rich_data());del raw["facts"]["us-gaap"]["Revenues"];d["content_base64"]=base64.b64encode(json.dumps(raw).encode()).decode()
    r=review_document_earnings(d,"non_financial","2026-01-01T00:00:00Z")
    assert r["earnings_review"]["coverage_status"]=="partial"
    assert r["earnings_review"]["missing_metrics"]==["revenue"]
    assert r["report"]["outcome"]=="mixed"


def test_earnings_review_zero_profit_keeps_denominator_refusal_visible():
    from quant_brain.core.earnings_review import review_document_earnings
    d=doc();raw=json.loads(rich_data());raw["facts"]["us-gaap"]["NetIncomeLoss"]["units"]["USD"][1]["val"]=0;d["content_base64"]=base64.b64encode(json.dumps(raw).encode()).decode()
    r=review_document_earnings(d,"non_financial","2026-01-01T00:00:00Z")
    assert r["earnings_review"]["coverage_status"]=="partial"
    assert any(a["status"]=="refused" for a in r["answers"])
    assert not any(f["code"]=="cash_below_reported_profit" for f in r["earnings_review"]["flags"])


def test_pdf_numeric_date_columns_do_not_take_repeated_title_year(monkeypatch):
    from quant_brain.core.filing_service import inspect_filings
    lines=["Demo Corp Consolidated    Balance    Sheet","As at 31st March 2025        As at 31st March 2025","(INR in crore)",
           "Notes".ljust(42)+"31.03.2025".center(20)+"31.03.2024".center(20),
           "Total Assets".ljust(42)+"250".center(20)+"200".center(20)]
    monkeypatch.setattr("quant_brain.core.filing_parser._pdf_pages",lambda *_:[dict(page=1,text="\n".join(lines),font_currencies=[])])
    d=dict(market="IN",entity_id="IN:DEMO",entity_name="Demo Corp",content_base64=base64.b64encode(b"%PDF-demo").decode(),available_at="2025-05-01T00:00:00Z")
    r=inspect_filings([d],question="How did total assets change from FY2024 to FY2025?",as_of="2026-01-01T00:00:00Z")
    assert r["answers"][0]["status"]=="computed"
    assert next(c for c in r["calculations"] if c["operation"]=="pct_change")["value"]=="25"
