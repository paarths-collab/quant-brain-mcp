"""Revenue completeness, discovery bounds, provenance and cutoff regressions."""
import json
import sys
from types import SimpleNamespace

import pytest

from quant_brain.core.filing_pdf_worker import discover, statement_titles
from quant_brain.core.filing_service import FilingService, inspect_filings
from tests.test_filing_workflow import india_doc, india_comparison, pdf_page


def component_page(rows=None):
    page=pdf_page()
    rows=rows if rows is not None else [
        ("Revenue from Operations",None,None),
        ("Revenue from Sale of Products","120","100"),
        ("Revenue from Sale of Services","10","8"),
        ("Other Operating Revenue","2","1"),
        ("Other Income","99","77"),
        ("Total Income (I)","231","186")]
    page["text"]="\n".join(page["text"].splitlines()[:5]+[
        label.ljust(42)+(new or "").center(20)+(old or "").center(20) for label,new,old in rows])
    return page


def test_derived_revenue_saved_with_all_component_locations(monkeypatch,tmp_path):
    monkeypatch.setattr("quant_brain.core.filing_parser._pdf_pages",lambda *_:[component_page()])
    service=FilingService(tmp_path/"facts.sqlite3")
    out=service.analyze("owner",[india_doc()],[india_comparison()])
    facts={f["id"]:f for f in out["facts"]}
    revenue=[f for f in facts.values() if f["metric"]=="revenue"]
    assert sorted(f["value"] for f in revenue)==["109","132"]
    derivations=out["report"]["run_metadata"]["derivations"]
    assert len(derivations)==2 and "derived sum" in out["answers"][0]["answer"]
    for fact in revenue:
        derivation=derivations[fact["id"]]
        assert derivation["result"]==fact["value"] and len(derivation["input_fact_ids"])==3
        assert all(facts[i]["source_locator"].startswith("pdf:page=1;line=") for i in derivation["input_fact_ids"])
        assert fact["source_locator"].startswith("derived:") and fact["extraction_status"]=="unverified"
    assert service.store.get_run("owner",out["job_id"])["report"]["run_metadata"]["derivations"]==derivations
    assert service.store.get_run("another-owner",out["job_id"]) is None


@pytest.mark.parametrize("failure",["missing","dash","duplicate","unknown","unclosed"])
def test_incomplete_revenue_never_sums_or_uses_total_income(monkeypatch,failure):
    rows=[("Revenue from Operations",None,None),("Revenue from Sale of Products","120","100"),
          ("Revenue from Sale of Services","10","8"),("Other Operating Revenue","2","1"),
          ("Other Income","99","77"),("Total Income (I)","231","186")]
    if failure=="missing":rows.pop(2)
    if failure=="dash":rows[2]=("Revenue from Sale of Services","—","—")
    if failure=="duplicate":rows.insert(2,rows[1])
    if failure=="unknown":rows.insert(2,("Additional Revenue","5","4"))
    if failure=="unclosed":rows=rows[:4]
    monkeypatch.setattr("quant_brain.core.filing_parser._pdf_pages",lambda *_:[component_page(rows)])
    out=inspect_filings([india_doc()],[india_comparison()])
    assert not any(f["metric"]=="revenue" for f in out["facts"])
    assert out["answers"][0]["status"]=="refused" and not out["calculations"]


def test_reported_total_takes_precedence(monkeypatch):
    rows=[("Revenue from Operations","140","110"),("Revenue from Sale of Products","120","100"),
          ("Revenue from Sale of Services","10","8"),("Other Operating Revenue","2","1"),("Other Income","99","77")]
    monkeypatch.setattr("quant_brain.core.filing_parser._pdf_pages",lambda *_:[component_page(rows)])
    out=inspect_filings([india_doc()],[india_comparison()])
    assert sorted(f["value"] for f in out["facts"] if f["metric"]=="revenue")==["110","140"]
    assert not out["report"]["run_metadata"]["derivations"]


def test_derived_values_and_lineage_do_not_leak_before_publication(monkeypatch):
    monkeypatch.setattr("quant_brain.core.filing_parser._pdf_pages",lambda *_:[component_page()])
    out=inspect_filings([india_doc()],[india_comparison()],as_of="2024-01-01T00:00:00Z")
    assert out["answers"][0]["code"]=="not_available_as_of"
    assert not out["facts"] and not out["report"]["run_metadata"]["derivations"]
    assert not out["report"]["run_metadata"]["source_locators"]


def test_derived_lookup_is_labelled_as_calculation(monkeypatch):
    monkeypatch.setattr("quant_brain.core.filing_parser._pdf_pages",lambda *_:[component_page()])
    out=inspect_filings([india_doc()],question="What was revenue in FY2025?")
    assert out["answers"][0]["status"]=="computed"
    claim=out["report"]["claims"][0]
    assert claim["kind"]=="calculation" and claim["method"]=="revenue_components_v1"
    assert out["report"]["claim_states"][claim["id"]]["state"]=="source_extracted_calculated"


def test_pdf_expansion_does_not_expand_text_format_limit(monkeypatch):
    from quant_brain.core.filing_parser import parse_filing
    monkeypatch.setattr("quant_brain.core.filing_parser.MAX_BYTES",40)
    monkeypatch.setattr("quant_brain.core.filing_parser.MAX_TEXT_BYTES",20)
    monkeypatch.setattr("quant_brain.core.filing_parser._pdf_pages",lambda *_:[pdf_page()])
    args=dict(market="IN",entity_id="IN:DEMO",entity_name="Demo Corp")
    assert parse_filing(b"%PDF-"+b"x"*20,**args).facts
    with pytest.raises(ValueError,match="HTML and JSON"):
        parse_filing(b"{"+b"x"*25,**args)
    with pytest.raises(ValueError,match="40 MiB"):
        parse_filing(b"%PDF-"+b"x"*40,**args)


def fake_pdfium(monkeypatch,texts):
    class Page:
        def __init__(self,text):self.text=text
        def get_textpage(self):return self
        def get_text_bounded(self):return self.text
        def close(self):pass
    class PDF:
        def __init__(self,*_):pass
        def __len__(self):return len(texts)
        def __getitem__(self,i):return Page(texts[i])
        def close(self):pass
    monkeypatch.setitem(sys.modules,"pypdfium2",SimpleNamespace(PdfDocument=PDF))


def test_discovery_scans_all_lines_and_records_default_basis(monkeypatch):
    fake_pdfium(monkeypatch,["Cover"]*105+[
        "Standalone Statement of Profit and Loss",
        "Table rows\n"*40+"Consolidated Statement of Profit and Loss",
        "Notes to the Consolidated Financial Statements\nConsolidated Statement of Profit and Loss",
        "Consolidated Balance Sheet as at 31 March 2025",
        "Consolidated Statement of Income\nConvenience translation into USD"])
    selected,meta=discover(b"bytes")
    assert selected==[107,109] and meta["scanned_pages"]==110
    assert meta["selected_basis"]=="consolidated" and meta["basis_policy"].startswith("prefer")
    assert discover(b"bytes","standalone")[0]==[106]


@pytest.mark.parametrize("texts",[["blank"]*1001,["Consolidated Balance Sheet"]*101,["narrative balance sheet date"]])
def test_discovery_limits_refuse_without_partial_selection(monkeypatch,texts):
    fake_pdfium(monkeypatch,texts)
    with pytest.raises(ValueError):discover(b"bytes")


def test_primary_titles_do_not_accept_audit_prose():
    assert not statement_titles(["Consolidated Balance Sheet as and when they fall due", "statement of profit and loss using effective interest"])
    assert statement_titles(["Consolidated Balance Sheet (Contd.)"])


def test_question_and_document_basis_conflict_refuses(monkeypatch):
    doc={**india_doc(),"basis":"standalone"}
    out=inspect_filings([doc],question="What was consolidated revenue in FY2025?")
    assert out["answers"][0]["status"]=="refused" and not out["facts"]
