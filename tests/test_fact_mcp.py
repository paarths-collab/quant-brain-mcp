"""MCP fact tools: gating, ownership, typed refusals and bounded inputs (no network)."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

import pytest
from mcp.server.fastmcp.exceptions import ToolError

import quant_brain.mcp.server as server
from quant_brain.core import fact_runtime
from quant_brain.core.fact_service import FactService
from quant_brain.core.fact_store import FactStore
from quant_brain.core.http_security import authenticated_owner
from quant_brain.core.research_store import ResearchStore
from quant_brain.core.research_workflow import Claim, Evidence, Findings, ResearchReport

FACT_TOOLS = ("record_fact", "get_fact", "compare_periods", "calculate_metric", "get_run_evidence")
FILED = "2025-05-10T00:00:00+00:00"


def snapshot(sid="s1"):
    return {"id": sid, "provider": "manual", "retrieved_at": "2025-05-11T00:00:00+00:00", "published_at": FILED}


def fact_dict(fid, **kw):
    base = dict(
        id=fid, entity_id="TCS.NS", metric="revenue", value="100", scale="crore", kind="monetary",
        currency="INR", raw_value="100", raw_unit="₹ crore", period_start="2024-04-01", period_end="2025-03-31",
        basis="consolidated", available_at=FILED, source_id="s1", source_locator="annual report p.12",
    )
    base.update(kw)
    return base


@pytest.fixture
def service(tmp_path, monkeypatch):
    svc = FactService(store=FactStore(tmp_path / "facts.sqlite3"), research_store=ResearchStore(tmp_path / "research.sqlite3"))
    monkeypatch.setattr(fact_runtime, "get_fact_service", lambda: svc)
    return svc


def call(name, args, owner="alice"):
    """Invoke a tool through the real MCP dispatch path as `owner`; returns the parsed JSON dict."""
    async def run():
        token = authenticated_owner.set(owner) if owner else None
        try:
            content = await server.mcp.call_tool(name, args)
        finally:
            if token is not None:
                authenticated_owner.reset(token)
        return json.loads(content[0].text)
    return asyncio.run(run())


def record(fid="f1", owner="alice", snap=True, **kw):
    return call("record_fact", {"fact": fact_dict(fid, **kw), **({"snapshot": snapshot()} if snap else {})}, owner)


def metric_pair(owner="alice", **second):
    assert "error" not in record("a", owner)
    assert "error" not in record("b", owner, snap=False, metric="ebitda", **second)


# -- gating and ownership -------------------------------------------------------------------

def test_tools_are_disabled_by_explicit_thesis_flag(monkeypatch):
    monkeypatch.setenv("QUANT_THESIS_ENABLED", "0")
    monkeypatch.delenv("QUANT_RESEARCH_ENABLED", raising=False)
    monkeypatch.setattr(fact_runtime, "_service", None)
    calls = {
        "record_fact": {"fact": fact_dict("f1"), "snapshot": snapshot()},
        "get_fact": {"fact_id": "f1"},
        "compare_periods": {"old_fact_id": "a", "new_fact_id": "b"},
        "calculate_metric": {"operation": "ratio", "fact_ids": ["a", "b"]},
        "get_run_evidence": {"job_id": "j"},
    }
    for name, args in calls.items():
        result = call(name, args)
        assert set(result) == {"error"} and "disabled" in result["error"], name
    assert fact_runtime._service is None


def test_tools_require_an_authenticated_owner(service):
    calls = {
        "record_fact": {"fact": fact_dict("f1"), "snapshot": snapshot()},
        "get_fact": {"fact_id": "f1"},
        "compare_periods": {"old_fact_id": "a", "new_fact_id": "b"},
        "calculate_metric": {"operation": "ratio", "fact_ids": ["a", "b"]},
        "get_run_evidence": {"job_id": "j"},
    }
    for name, args in calls.items():
        assert call(name, args, owner=None) == {"error": "Authentication required for fact tools"}, name
    assert service.store.list_facts("alice") == []


def test_fact_tools_are_registered_and_not_on_the_internal_surface():
    from quant_brain.core.research_tools import ALLOWED_TOOLS
    from quant_brain.mcp.internal import internal_mcp

    public = {tool.name for tool in asyncio.run(server.mcp.list_tools())}
    internal = {tool.name for tool in asyncio.run(internal_mcp.list_tools())}
    assert set(FACT_TOOLS) <= public
    assert not set(FACT_TOOLS) & set(ALLOWED_TOOLS)
    assert not set(FACT_TOOLS) & internal and internal == set(ALLOWED_TOOLS)


# -- record_fact / get_fact -----------------------------------------------------------------

def test_record_and_get_fact_round_trip_keeps_raw_value_and_unit(service):
    recorded = record("f1", value="2.5", raw_value="2.5")
    assert recorded["recorded"] is True and recorded["fact"]["extraction_status"] == "unverified"
    got = call("get_fact", {"fact_id": "f1"})
    fact = got["fact"]
    assert (fact["raw_value"], fact["raw_unit"], fact["scale"], fact["currency"]) == ("2.5", "₹ crore", "crore", "INR")
    assert (fact["period_start"], fact["period_end"], fact["basis"]) == ("2024-04-01", "2025-03-31", "consolidated")
    assert fact["source_locator"] == "annual report p.12" and fact["available_at"].startswith("2025-05-10")
    assert got["snapshot"]["id"] == "s1"
    assert got["normalized_value"] == "25000000" and got["missing_reason"] is None
    hundred = record("f2", snap=False)
    assert (hundred["fact"]["raw_value"], hundred["fact"]["raw_unit"]) == ("100", "₹ crore")


def test_record_fact_cannot_claim_verification(service):
    result = call("record_fact", {"fact": fact_dict("f1", extraction_status="verified"), "snapshot": snapshot()})
    assert set(result) == {"error"} and "unverified" in result["error"]
    assert service.store.list_facts("alice") == []


def test_record_fact_requires_a_snapshot_and_rejects_float_values(service):
    result = record("f1", snap=False)
    assert result["code"] == "insufficient_evidence" and result["details"]["source_id"] == "s1"
    assert service.store.list_facts("alice") == []
    floaty = call("record_fact", {"fact": fact_dict("f1", value=1.5), "snapshot": snapshot()})
    assert set(floaty) == {"error"} and "value" in floaty["error"]
    assert service.store.list_facts("alice") == []


def test_malformed_fact_gives_a_clean_validation_error(service):
    bad = fact_dict("f1")
    del bad["raw_unit"]
    bad["scale"] = "gazillion"
    result = call("record_fact", {"fact": bad, "snapshot": snapshot()})
    assert set(result) == {"error"}
    assert result["error"].startswith("Invalid fact:") and "scale" in result["error"] and "raw_unit" in result["error"]
    for noise in ("Traceback", "pydantic", "errors.pydantic.dev", "File \""):
        assert noise not in result["error"]
    naive = call("record_fact", {"fact": fact_dict("f1", available_at="2025-05-10T00:00:00"), "snapshot": snapshot()})
    assert "available_at" in naive["error"] and "Traceback" not in naive["error"]
    assert call("record_fact", {"fact": fact_dict("f1"), "snapshot": snapshot("other")})["error"].find("not the source") >= 0
    assert service.store.list_facts("alice") == []


def test_record_fact_input_bounds(service):
    assert "longer than" in call("record_fact", {"fact": fact_dict("f1", source_locator="x" * 5000), "snapshot": snapshot()})["error"]
    wide = {f"k{i}": "v" for i in range(500)}
    assert "too large" in call("record_fact", {"fact": {**fact_dict("f1"), **wide}, "snapshot": snapshot()})["error"]
    assert "at most 200" in call("get_fact", {"fact_id": "x" * 201})["error"]
    assert "at most 200" in call("record_fact", {"fact": fact_dict("f1"), "snapshot": snapshot(), "job_id": "j" * 201})["error"]
    assert service.store.list_facts("alice") == []


def test_confirmed_zero_stays_zero_and_missing_value_stays_missing(service):
    record("zero", value="0", raw_value="0")
    record("gone", snap=False, value=None, raw_value="", missing_reason="not disclosed")
    zero = call("get_fact", {"fact_id": "zero"})
    assert zero["normalized_value"] == "0" and zero["fact"]["value"] == "0"
    gone = call("get_fact", {"fact_id": "gone"})
    assert gone["normalized_value"] is None and gone["fact"]["value"] is None
    assert gone["missing_reason"] == "not disclosed"
    record("ok", snap=False, metric="ebitda")
    assert call("calculate_metric", {"operation": "ratio", "fact_ids": ["zero", "ok"]})["value"] == "0"
    refused = call("calculate_metric", {"operation": "ratio", "fact_ids": ["gone", "ok"]})
    assert refused["code"] == "insufficient_evidence" and "value" not in refused
    assert refused["details"]["missing_reasons"] == {"gone": "not disclosed"}


def test_other_owners_fact_looks_like_an_unknown_fact(service):
    record("f1")
    foreign = call("get_fact", {"fact_id": "f1"}, owner="bob")
    unknown = call("get_fact", {"fact_id": "nope"}, owner="alice")
    assert foreign["code"] == unknown["code"] == "insufficient_evidence"
    assert foreign["error"] == unknown["error"] == "fact not found"
    metric_pair()
    refused = call("calculate_metric", {"operation": "ratio", "fact_ids": ["a", "b"]}, owner="bob")
    assert refused["code"] == "insufficient_evidence" and "value" not in refused
    assert service.store.list_calculations("bob") == []


# -- calculate_metric -----------------------------------------------------------------------

def test_crore_over_lakh_is_half_and_echoes_original_units(service):
    record("a", value="100", raw_value="100", raw_unit="₹ crore", scale="crore")
    record("b", snap=False, metric="ebitda", value="20000", raw_value="20,000", raw_unit="₹ lakh", scale="lakh")
    result = call("calculate_metric", {"operation": "ratio", "fact_ids": ["a", "b"]})
    assert result["value"] == "0.5" and isinstance(result["value"], str)
    assert [(i["raw_value"], i["raw_unit"]) for i in result["inputs"]] == [("100", "₹ crore"), ("20,000", "₹ lakh")]
    assert [i["normalized_value"] for i in result["inputs"]] == ["1000000000", "2000000000"]
    assert [c.id for c in service.store.list_calculations("alice")] == [result["id"]]
    call("calculate_metric", {"operation": "difference", "fact_ids": ["a", "b"], "save": False})
    assert len(service.store.list_calculations("alice")) == 1


def test_standalone_vs_consolidated_is_refused_and_nothing_is_saved(service):
    record("a", basis="standalone")
    record("b", snap=False, metric="ebitda")
    result = call("calculate_metric", {"operation": "ratio", "fact_ids": ["a", "b"]})
    assert result["code"] == "basis_mismatch" and set(result["details"]["fact_ids"]) == {"a", "b"}
    assert "value" not in result and "traceback" not in result["error"].lower()
    assert service.store.list_calculations("alice") == []


def test_filing_available_after_as_of_is_refused(service):
    record("a")
    record("late", snap=False, metric="ebitda", available_at="2025-07-01T00:00:00+00:00")
    args = {"operation": "ratio", "fact_ids": ["a", "late"]}
    refused = call("calculate_metric", {**args, "as_of": "2025-06-01T00:00:00+00:00"})
    assert refused["code"] == "not_available_as_of" and refused["details"]["fact_ids"] == ["late"]
    assert service.store.list_calculations("alice") == []
    assert call("calculate_metric", {**args, "as_of": "2025-08-01T00:00:00Z"})["value"] == "1"
    assert call("calculate_metric", {**args, "as_of": "2025-08-01T05:30:00+05:30"})["value"] == "1"


def test_currency_mismatch_needs_explicit_fx_rates(service):
    record("a")
    record("usd", snap=False, metric="ebitda", currency="USD", raw_unit="$ crore")
    args = {"operation": "ratio", "fact_ids": ["a", "usd"]}
    assert call("calculate_metric", args)["code"] == "fx_required"
    fx = {"fx_rates": {"USD->INR": "80"}, "fx_rate_source": "RBI reference", "fx_rate_as_of": "2025-05-01T00:00:00+00:00"}
    result = call("calculate_metric", {**args, **fx})
    assert result["value"] == "0.0125" and result["conversion_policy"]["fx_rates"] == {"USD->INR": "80"}
    incomplete = call("calculate_metric", {**args, "fx_rates": {"USD->INR": "80"}})
    assert set(incomplete) == {"error"} and "fx_rate_source" in incomplete["error"]
    naive_fx = call("calculate_metric", {**args, **fx, "fx_rate_as_of": "2025-05-01T00:00:00"})
    assert "fx_rate_as_of" in naive_fx["error"] and "offset" in naive_fx["error"]


def test_fx_inputs_are_bounded(service):
    record("a")
    record("usd", snap=False, metric="ebitda", currency="USD", raw_unit="$ crore")
    args = {"operation": "ratio", "fact_ids": ["a", "usd"], "fx_rate_source": "s", "fx_rate_as_of": FILED}
    many = {f"C{i:02d}->INR": "1" for i in range(50)}
    assert "at most" in call("calculate_metric", {**args, "fx_rates": many})["error"]
    assert "decimal strings" in call("calculate_metric", {**args, "fx_rates": {"USD->INR": "9" * 100}})["error"]
    zero_rate = call("calculate_metric", {**args, "fx_rates": {"USD->INR": "0"}})
    assert set(zero_rate) == {"error"} and "positive" in zero_rate["error"]


def test_naive_or_malformed_as_of_is_a_clean_error(service):
    metric_pair()
    for bad in ("2025-06-01T00:00:00", "2025-06-01", "yesterday", "x" * 100):
        result = call("calculate_metric", {"operation": "ratio", "fact_ids": ["a", "b"], "as_of": bad})
        assert set(result) == {"error"} and "as_of" in result["error"], bad
        result = call("compare_periods", {"old_fact_id": "a", "new_fact_id": "b", "as_of": bad})
        assert set(result) == {"error"} and "as_of" in result["error"], bad
    assert service.store.list_calculations("alice") == []


def test_wrong_fact_id_count_and_unknown_operation_are_clean_errors(service):
    metric_pair()
    for ids in (["a"], ["a", "b", "a"], []):
        result = call("calculate_metric", {"operation": "ratio", "fact_ids": ids})
        assert result == {"error": "fact_ids must contain exactly two fact ids"}, ids
    assert "non-empty" in call("calculate_metric", {"operation": "ratio", "fact_ids": ["a", ""]})["error"]
    assert "at most 200" in call("calculate_metric", {"operation": "ratio", "fact_ids": ["a", "x" * 300]})["error"]
    # The MCP schema rejects an unknown operation before the tool runs; called directly it is a soft error.
    with pytest.raises(ToolError, match="operation"):
        call("calculate_metric", {"operation": "average", "fact_ids": ["a", "b"]})
    token = authenticated_owner.set("alice")
    try:
        direct = server.calculate_metric("average", ["a", "b"])
    finally:
        authenticated_owner.reset(token)
    assert direct == {"error": "operation must be one of: ratio, difference, pct_change"}
    assert service.store.list_calculations("alice") == []


# -- compare_periods ------------------------------------------------------------------------

def test_compare_periods_consecutive_fiscal_years(service):
    record("old", value="80", raw_value="80", period_start="2023-04-01", period_end="2024-03-31")
    record("new", snap=False)
    result = call("compare_periods", {"old_fact_id": "old", "new_fact_id": "new"})
    assert set(result) == {"pct_change", "difference"}
    assert result["pct_change"]["value"] == "25"
    assert result["difference"]["value"] == "200000000"  # INR 20 crore in base units
    assert result["pct_change"]["inputs"][0]["raw_value"] == "80" and result["pct_change"]["inputs"][1]["raw_unit"] == "₹ crore"
    assert len(service.store.list_calculations("alice")) == 2
    call("compare_periods", {"old_fact_id": "old", "new_fact_id": "new", "save": False})
    assert len(service.store.list_calculations("alice")) == 2


def test_compare_periods_quarter_vs_year_is_period_mismatch(service):
    record("year")
    record("quarter", snap=False, period_start="2025-01-01", period_end="2025-03-31")
    result = call("compare_periods", {"old_fact_id": "quarter", "new_fact_id": "year"})
    assert result["code"] == "period_mismatch" and "value" not in result
    assert set(result["details"]["fact_ids"]) == {"quarter", "year"}
    assert service.store.list_calculations("alice") == []


# -- get_run_evidence -----------------------------------------------------------------------

def research_report():
    now = datetime.now(timezone.utc)
    web = Evidence(id="e1", url="https://example.com/filing", title="Filing", published_at=now,
                   retrieved_at=now, source_type="filing", excerpt="Revenue was 100")
    failed = Evidence(id="e2", url="https://example.com/news", title="News", retrieved_at=now,
                      source_type="news", excerpt="Revenue rose")
    claims = [Claim(id="c1", text="Revenue was 100", evidence_ids=["e1"], kind="fact"),
              Claim(id="c2", text="Revenue rose", evidence_ids=["e2"], kind="fact")]
    return ResearchReport(
        question="Evaluate", tickers=["TCS.NS"], created_at=now, depth="quick", summary="done",
        outcome="supported", confidence="moderate", claims=claims, evidence=[web, failed],
        verified_claim_ids=["c1"], assumptions=[], warnings=["model review only"], disagreements=[],
        agent_findings={"company": Findings(summary="done", evidence=[web], claims=[claims[0]])},
        invocation_count=4,
        source_retrievals={"e1": {"status": "retrieved"}, "e2": {"status": "failed", "reason": "timeout"}},
        execution_trace=[{"role": "quant", "tool_events": []}], execution_status="partial_failure",
    )


def new_job(service, owner="alice", complete=True):
    store = service.research_store
    job = store.create(owner, "Evaluate TCS", ["TCS.NS"], "quick")
    if complete:
        store.update(owner, job["id"], status="completed", stage="completed", report=research_report().model_dump(mode="json"))
    else:
        store.update(owner, job["id"], status="running", stage="quant")
    return job["id"]


def test_run_evidence_for_completed_job(service):
    job_id = new_job(service)
    call("record_fact", {"fact": fact_dict("a"), "snapshot": snapshot(), "job_id": job_id})
    call("record_fact", {"fact": fact_dict("b", metric="ebitda", value="50", raw_value="50"), "job_id": job_id})
    calc = call("calculate_metric", {"operation": "ratio", "fact_ids": ["a", "b"], "job_id": job_id})
    out = call("get_run_evidence", {"job_id": job_id})
    assert (out["job_id"], out["status"], out["report_available"]) == (job_id, "completed", True)
    assert [e["id"] for e in out["evidence"]] == ["e1", "e2"]
    assert out["retrieval_counts"]["retrieved"] == 1 and out["retrieval_counts"]["failed"] == 1
    assert out["source_retrievals"]["e2"]["reason"] == "timeout"
    assert [c["id"] for c in out["claims"]] == ["c1", "c2"]
    assert out["verified_claim_ids"] == ["c1"] and out["verification_basis"] == "model_review"
    assert out["execution_trace"] == [{"role": "quant", "tool_events": []}]
    assert [f["fact"]["id"] for f in out["facts"]] == ["a", "b"]
    assert out["facts"][0]["fact"]["raw_unit"] == "₹ crore" and out["facts"][0]["fact"]["extraction_status"] == "unverified"
    assert [c["id"] for c in out["calculations"]] == [calc["id"]]
    assert out["fact_coverage"]["total"] == 2 and out["fact_coverage"]["with_value"] == 2


def test_run_evidence_for_running_job_has_null_report_sections(service):
    job_id = new_job(service, complete=False)
    out = call("get_run_evidence", {"job_id": job_id})
    assert (out["status"], out["stage"], out["report_available"]) == ("running", "quant", False)
    for key in ("evidence", "source_retrievals", "retrieval_counts", "claims", "verified_claim_ids",
                "verification_basis", "execution_trace", "warnings"):
        assert out[key] is None, key
    assert out["facts"] == [] and out["calculations"] == []


def test_run_evidence_for_another_owners_job_is_not_found(service):
    job_id = new_job(service)
    foreign = call("get_run_evidence", {"job_id": job_id}, owner="bob")
    unknown = call("get_run_evidence", {"job_id": "no-such-job"}, owner="bob")
    assert foreign == unknown
    assert foreign["code"] == "insufficient_evidence" and foreign["error"] == "research job not found"
    assert "evidence" not in foreign and "claims" not in foreign


# -- further refusals through the tools -----------------------------------------------------

def test_unit_mismatch_and_entity_mismatch_codes(service):
    record("a")
    record("count", snap=False, metric="employees", kind="count", currency=None, scale="ones", raw_unit="people")
    refused = call("calculate_metric", {"operation": "ratio", "fact_ids": ["a", "count"]})
    assert refused["code"] == "unit_mismatch" and "value" not in refused
    assert set(refused["details"]["fact_ids"]) == {"a", "count"}
    record("other", snap=False, entity_id="INFY.NS", metric="ebitda")
    refused = call("calculate_metric", {"operation": "ratio", "fact_ids": ["a", "other"]})
    assert refused["code"] == "entity_mismatch" and "value" not in refused
    assert service.store.list_calculations("alice") == []


def test_out_of_range_timestamps_are_clean_errors(service):
    metric_pair()
    extreme = "9999-12-31T23:59:59-23:59"
    results = [
        call("calculate_metric", {"operation": "ratio", "fact_ids": ["a", "b"], "as_of": extreme}),
        call("compare_periods", {"old_fact_id": "a", "new_fact_id": "b", "as_of": extreme}),
        call("calculate_metric", {"operation": "ratio", "fact_ids": ["a", "b"], "fx_rates": {"USD->INR": "80"},
                                  "fx_rate_source": "s", "fx_rate_as_of": extreme}),
    ]
    for result in results:
        assert set(result) == {"error"} and "out of supported range" in result["error"], result
    assert "as_of" in results[0]["error"] and "fx_rate_as_of" in results[2]["error"]
    assert service.store.list_calculations("alice") == []


# -- storage failures never leak paths or exception text ---------------------------------------

def test_unwritable_database_gives_a_generic_error_without_paths(tmp_path, monkeypatch):
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("x")
    db = blocker / "secret-dir" / "facts.sqlite3"
    monkeypatch.setenv("QUANT_RESEARCH_ENABLED", "1")
    monkeypatch.setenv("QUANT_RESEARCH_DB", str(db))
    monkeypatch.setattr(fact_runtime, "_service", None)
    for name, args in {
        "record_fact": {"fact": fact_dict("f1"), "snapshot": snapshot()},
        "get_fact": {"fact_id": "f1"},
        "calculate_metric": {"operation": "ratio", "fact_ids": ["a", "b"]},
    }.items():
        result = call(name, args)
        assert set(result) == {"error"}, name
        for leak in (str(tmp_path), "secret-dir", "sqlite3", "Errno", "Traceback"):
            assert leak not in result["error"], (name, leak)
    assert not db.exists()


def test_unexpected_exceptions_are_not_echoed(service, monkeypatch):
    def explode(*_args, **_kwargs):
        raise RuntimeError("SYNTHETIC_SECRET_MARKER at SYNTHETIC_PATH_MARKER")
    monkeypatch.setattr(service, "get_fact", explode)
    result = call("get_fact", {"fact_id": "f1"})
    assert result == {"error": "Fact storage is unavailable; no data was returned"}


# -- job_id is a label, not an authorization ---------------------------------------------------

def test_job_id_is_an_unverified_label_and_never_leaks_across_owners(service):
    # A nonexistent job id is accepted as a label and creates no research job.
    first = call("record_fact", {"fact": fact_dict("a"), "snapshot": snapshot(), "job_id": "made-up-label"})
    assert first["recorded"] is True and service.research_store.get("alice", "made-up-label") is None
    alice_job = new_job(service)
    # Bob labels his own data with Alice's real job id.
    call("record_fact", {"fact": fact_dict("bob-fact"), "snapshot": snapshot(), "job_id": alice_job}, owner="bob")
    call("record_fact", {"fact": fact_dict("bob-b", metric="ebitda"), "job_id": alice_job}, owner="bob")
    bob_calc = call("calculate_metric", {"operation": "ratio", "fact_ids": ["bob-fact", "bob-b"], "job_id": alice_job}, owner="bob")
    assert bob_calc["value"] == "1"
    # Alice sees none of it, and Bob cannot read Alice's job through the label.
    alice_view = call("get_run_evidence", {"job_id": alice_job})
    assert alice_view["facts"] == [] and alice_view["calculations"] == []
    assert call("get_run_evidence", {"job_id": alice_job}, owner="bob")["code"] == "insufficient_evidence"
    assert call("get_fact", {"fact_id": "bob-fact"})["code"] == "insufficient_evidence"
    # Alice's own fact under the same label is separate from Bob's.
    call("record_fact", {"fact": fact_dict("alice-fact"), "snapshot": snapshot(), "job_id": alice_job})
    assert [f["fact"]["id"] for f in call("get_run_evidence", {"job_id": alice_job})["facts"]] == ["alice-fact"]


# -- concurrency ----------------------------------------------------------------------------

def test_concurrent_records_all_succeed_and_duplicates_are_idempotent(service):
    from concurrent.futures import ThreadPoolExecutor

    def run(fn, *args, **kwargs):
        token = authenticated_owner.set("alice")
        try:
            return fn(*args, **kwargs)
        finally:
            authenticated_owner.reset(token)

    assert "error" not in run(server.record_fact, fact_dict("seed"), snapshot())
    with ThreadPoolExecutor(max_workers=10) as pool:
        distinct = list(pool.map(lambda i: run(server.record_fact, fact_dict(f"f{i}"), snapshot()), range(10)))
        same = list(pool.map(lambda _i: run(server.record_fact, fact_dict("dup", value="7", raw_value="7")), range(10)))
    assert all(result.get("recorded") is True for result in distinct), distinct
    assert all(result.get("recorded") is True for result in same), same
    assert len(service.store.list_facts("alice")) == 12  # seed + 10 distinct + one "dup"
    # A conflicting rewrite of an existing id is still refused under concurrency.
    clash = run(server.record_fact, fact_dict("dup", value="8", raw_value="8"))
    assert set(clash) == {"error"} and "immutable" in clash["error"]
