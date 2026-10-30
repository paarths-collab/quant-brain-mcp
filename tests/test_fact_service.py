"""FactService acceptance cases over stored facts, fake providers and a real ResearchStore."""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from quant_brain.core.fact_provider import FactProviderCache, FactRequest, ProviderResult
from quant_brain.core.fact_service import FactService
from quant_brain.core.fact_store import FactStore
from quant_brain.core.financial_facts import (
    BasisMismatch,
    FinancialFact,
    FxRequired,
    InsufficientEvidence,
    NotAvailableAsOf,
    ProviderAuthFailed,
    ProviderRateLimited,
    ProviderUnavailable,
    SourceSnapshot,
)
from quant_brain.core.research_evaluation import evaluate_report
from quant_brain.core.research_store import ResearchStore
from quant_brain.core.research_workflow import Claim, Evidence, Findings, ResearchReport

UTC = timezone.utc
FY25 = (date(2024, 4, 1), date(2025, 3, 31))
FY24 = (date(2023, 4, 1), date(2024, 3, 31))
FILED = datetime(2025, 5, 10, tzinfo=UTC)


def snapshot(sid="s1"):
    return SourceSnapshot(id=sid, provider="fake", retrieved_at=datetime(2025, 5, 11, tzinfo=UTC), published_at=FILED)


def fact(fid, **kw):
    base = dict(
        id=fid, entity_id="TCS.NS", metric="revenue", value="100", scale="crore", kind="monetary",
        currency="INR", raw_value="100", raw_unit="INR crore", period_start=FY25[0], period_end=FY25[1],
        basis="consolidated", available_at=FILED, source_id="s1", source_locator="p1",
    )
    base.update(kw)
    return FinancialFact(**base)


class FakeProvider:
    def __init__(self, *outcomes):
        self.outcomes, self.calls = list(outcomes), 0

    def fetch(self, request):
        self.calls += 1
        outcome = self.outcomes[min(self.calls, len(self.outcomes)) - 1]
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


@pytest.fixture
def research_store(tmp_path):
    return ResearchStore(tmp_path / "research.sqlite3")


@pytest.fixture
def service(tmp_path, research_store):
    return FactService(store=FactStore(tmp_path / "facts.sqlite3"), research_store=research_store)


def record(service, owner, *facts, job_id=None):
    service.store.add_snapshot(owner, snapshot())
    for item in facts:
        service.record_fact(owner, item, job_id=job_id)


# -- record / get -------------------------------------------------------------------

def test_record_fact_requires_provenance_and_defaults_to_unverified(service):
    with pytest.raises(InsufficientEvidence, match="snapshot"):
        service.record_fact("alice", fact("f1"))
    assert service.store.list_facts("alice") == []
    stored = service.record_fact("alice", fact("f1").model_dump(mode="json"), snapshot=snapshot())
    assert stored.extraction_status == "unverified"
    service.record_fact("alice", fact("f2"))  # snapshot is now stored, so it need not be supplied again
    with pytest.raises(InsufficientEvidence):
        service.record_fact("bob", fact("f3"))  # snapshots are owner-scoped too
    with pytest.raises(ValueError, match="not the source"):
        service.record_fact("alice", fact("f4"), snapshot=snapshot("other"))
    with pytest.raises(ValueError):  # floats are refused by the model, not coerced
        service.record_fact("alice", {**fact("f5").model_dump(mode="json"), "value": 1.5}, snapshot=snapshot())
    with pytest.raises(ValueError, match="immutable"):
        service.record_fact("alice", fact("f1", value="101", raw_value="101"))


def test_get_fact_returns_fact_snapshot_and_normalized_value(service):
    record(service, "alice", fact("f1", value="2.5", raw_value="2.5", scale="crore"),
           fact("gone", value=None, missing_reason="not disclosed", raw_value=""),
           fact("zero", value="0", raw_value="0"))
    view = service.get_fact("alice", "f1")
    assert view["fact"]["value"] == "2.5" and view["snapshot"]["id"] == "s1"
    assert view["normalized_value"] == "25000000" and view["missing_reason"] is None
    assert service.get_fact("alice", "zero")["normalized_value"] == "0"
    missing = service.get_fact("alice", "gone")
    assert missing["normalized_value"] is None and missing["missing_reason"] == "not disclosed"


def test_get_fact_for_another_owner_or_unknown_id_is_insufficient_evidence(service):
    record(service, "alice", fact("f1"))
    for owner, fact_id in (("bob", "f1"), ("alice", "nope")):
        with pytest.raises(InsufficientEvidence, match="fact not found") as raised:
            service.get_fact(owner, fact_id)
        assert raised.value.code == "insufficient_evidence"


# -- acceptance cases through the service ----------------------------------------------

def test_crore_over_lakh_is_exact_and_echoes_raw_units(service):
    record(service, "alice",
           fact("a", value="50", raw_value="50", scale="lakh", raw_unit="INR lakh"),
           fact("b", metric="ebitda", value="1", raw_value="1", scale="crore", raw_unit="INR crore"))
    result = service.calculate_metric("alice", "ratio", ["a", "b"])
    assert Decimal(result["value"]) == Decimal("0.5")
    assert [(i["raw_value"], i["raw_unit"]) for i in result["inputs"]] == [("50", "INR lakh"), ("1", "INR crore")]
    assert [i["normalized_value"] for i in result["inputs"]] == ["5000000", "10000000"]
    assert isinstance(result["value"], str)


def test_standalone_vs_consolidated_is_refused(service):
    record(service, "alice", fact("a", basis="standalone"), fact("b", metric="ebitda"))
    with pytest.raises(BasisMismatch) as raised:
        service.calculate_metric("alice", "ratio", ["a", "b"])
    assert raised.value.code == "basis_mismatch" and set(raised.value.details["fact_ids"]) == {"a", "b"}
    assert service.store.list_calculations("alice") == []


def test_filing_after_as_of_is_excluded(service):
    late = fact("late", metric="ebitda", available_at=datetime(2025, 7, 1, tzinfo=UTC))
    record(service, "alice", fact("a"), late)
    as_of = datetime(2025, 6, 1, tzinfo=UTC)
    with pytest.raises(NotAvailableAsOf) as raised:
        service.calculate_metric("alice", "ratio", ["a", "late"], as_of=as_of)
    assert raised.value.code == "not_available_as_of" and raised.value.details["fact_ids"] == ["late"]
    assert service.calculate_metric("alice", "ratio", ["a", "late"], as_of=datetime(2025, 8, 1, tzinfo=UTC))


def test_confirmed_zero_stays_zero_missing_reduces_coverage_unknown_counts_missing(service):
    record(service, "alice", fact("zero", value="0", raw_value="0"), fact("ok"),
           fact("gone", value=None, missing_reason="not disclosed", raw_value=""))
    cover = service.coverage("alice", ["zero", "ok", "gone", "ghost"])
    assert (cover["total"], cover["with_value"], cover["missing"]) == (4, 2, 2)
    assert cover["coverage"] == "0.5"
    assert cover["missing_reasons"] == {"gone": "not disclosed", "ghost": "not found"}
    assert service.coverage("alice", ["zero"])["coverage"] == "1"
    assert service.coverage("alice", ["ok", "ok"])["total"] == 1  # duplicates counted once
    assert service.coverage("alice", [])["coverage"] is None
    assert service.coverage("bob", ["zero"])["missing_reasons"] == {"zero": "not found"}
    # A confirmed-zero numerator is a real answer; a missing value is refused, never read as 0.
    assert service.calculate_metric("alice", "ratio", ["zero", "ok"])["value"] == "0"
    with pytest.raises(InsufficientEvidence) as raised:
        service.calculate_metric("alice", "ratio", ["gone", "ok"])
    assert raised.value.details["missing_reasons"] == {"gone": "not disclosed"}


def test_calculate_metric_unknown_or_foreign_fact_ids_refused(service):
    record(service, "alice", fact("a"), fact("b", metric="ebitda"))
    with pytest.raises(InsufficientEvidence, match="fact not found") as raised:
        service.calculate_metric("alice", "ratio", ["a", "ghost"])
    assert raised.value.details["fact_ids"] == ["ghost"]
    with pytest.raises(InsufficientEvidence):
        service.calculate_metric("bob", "ratio", ["a", "b"])


def test_calculate_metric_saves_once_and_is_idempotent(service):
    record(service, "alice", fact("a"), fact("b", metric="ebitda", value="50", raw_value="50"))
    first = service.calculate_metric("alice", "ratio", ["a", "b"], job_id="j1")
    second = service.calculate_metric("alice", "ratio", ["a", "b"], job_id="j1")
    assert first == second and first["value"] == "2"
    saved = service.store.list_calculations("alice")
    assert [c.id for c in saved] == [first["id"]]
    assert service.store.get_calculation("alice", first["id"]).value == "2"
    service.calculate_metric("alice", "difference", ["a", "b"], save=False)
    assert len(service.store.list_calculations("alice")) == 1


def test_calculate_metric_policy_dict_enables_fx(service):
    record(service, "alice", fact("a"), fact("usd", metric="ebitda", currency="USD", raw_unit="USD crore"))
    with pytest.raises(FxRequired):
        service.calculate_metric("alice", "ratio", ["a", "usd"])
    policy = {"fx_rates": {"USD->INR": "83.5"}, "fx_rate_source": "RBI reference",
              "fx_rate_as_of": datetime(2025, 5, 1, tzinfo=UTC)}
    result = service.calculate_metric("alice", "ratio", ["a", "usd"], policy=policy)
    assert result["conversion_policy"]["fx_rates"] == {"USD->INR": "83.5"}
    assert Decimal(result["value"]).quantize(Decimal("0.0000001")) == Decimal("0.0119760")  # 1 / 83.5


def test_compare_periods_returns_and_saves_both(service):
    record(service, "alice",
           fact("old", value="80", raw_value="80", period_start=FY24[0], period_end=FY24[1]),
           fact("new", value="100", raw_value="100"))
    result = service.compare_periods("alice", "old", "new", job_id="j1")
    assert result["pct_change"]["value"] == "25" and result["difference"]["value"] == "200000000"  # 20 crore, in ones
    assert len(service.store.list_calculations("alice", job_id="j1")) == 2
    service.compare_periods("alice", "old", "new", job_id="j1")
    assert len(service.store.list_calculations("alice")) == 2
    with pytest.raises(InsufficientEvidence):
        service.compare_periods("alice", "old", "ghost")


# -- fetch_fact -----------------------------------------------------------------------

def request():
    return FactRequest(entity_id="TCS.NS", metric="revenue", period_start=FY25[0], period_end=FY25[1])


def make_service(tmp_path, provider, research_store=None):
    return FactService(store=FactStore(tmp_path / "facts.sqlite3"), provider=provider,
                       cache=FactProviderCache(), research_store=research_store)


def test_fetch_fact_success_stores_fact_and_snapshot(tmp_path):
    provider = FakeProvider(ProviderResult.found([fact("f1")], [snapshot()]))
    service = make_service(tmp_path, provider)
    got = service.fetch_fact("alice", request(), job_id="j1")
    assert [f.id for f in got] == ["f1"]
    assert service.store.get_fact("alice", "f1") == got[0]
    assert service.store.get_snapshot("alice", "s1") is not None
    assert [f.id for f in service.store.list_facts("alice", job_id="j1")] == ["f1"]
    assert service.fetch_fact("alice", request())  # served from cache, idempotent store
    assert provider.calls == 1 and len(service.store.list_facts("alice")) == 1
    assert service.store.get_fact("bob", "f1") is None


def test_fetch_fact_confirmed_empty_stores_nothing(tmp_path):
    provider = FakeProvider(ProviderResult.confirmed_empty("company has not filed"))
    service = make_service(tmp_path, provider)
    with pytest.raises(InsufficientEvidence, match="provider confirmed no data") as raised:
        service.fetch_fact("alice", request())
    assert raised.value.code == "insufficient_evidence"
    assert raised.value.details["reason"] == "company has not filed"
    assert service.store.list_facts("alice") == []


@pytest.mark.parametrize("error, code", [
    (ProviderAuthFailed("credential revoked"), "provider_auth_failed"),
    (ProviderRateLimited("429"), "provider_rate_limited"),
    (ProviderUnavailable("timeout"), "provider_unavailable"),
])
def test_fetch_fact_failure_is_typed_and_stores_nothing(tmp_path, error, code):
    provider = FakeProvider(error)
    service = make_service(tmp_path, provider)
    for _ in range(2):
        with pytest.raises(type(error)) as raised:
            service.fetch_fact("alice", request())
        assert raised.value.code == code
    assert provider.calls == 1  # second call came from the cached failure
    assert service.store.list_facts("alice") == []
    assert service.store.get_snapshot("alice", "s1") is None


def test_fetch_fact_atomic_when_one_fact_conflicts(tmp_path):
    existing = fact("b", value="1", raw_value="1")
    provider = FakeProvider(ProviderResult.found([fact("a"), fact("b", value="2", raw_value="2")], [snapshot()]))
    service = make_service(tmp_path, provider)
    service.store.add_fact("alice", existing, job_id="j0")
    with pytest.raises(ValueError, match="immutable"):
        service.fetch_fact("alice", request(), job_id="j1")
    assert service.store.get_fact("alice", "a") is None  # nothing from the failed result survived
    assert service.store.get_snapshot("alice", "s1") is None
    assert service.store.list_facts("alice", job_id="j1") == []
    assert service.store.get_fact("alice", "b") == existing


def test_fetch_as_of_filters_facts_not_provably_public(tmp_path):
    as_of = datetime(2025, 6, 1, tzinfo=UTC)
    req = FactRequest("TCS.NS", "revenue", *FY25, as_of=as_of)
    early = fact("early")
    late = fact("late", available_at=datetime(2025, 7, 1, tzinfo=UTC))
    unknown = fact("unknown", available_at=None)
    provider = FakeProvider(ProviderResult.found([early, late, unknown], [snapshot()]))
    service = make_service(tmp_path, provider)
    got = service.fetch_fact("alice", req)
    assert [f.id for f in got] == ["early"]
    assert [f.id for f in service.store.list_facts("alice")] == ["early"]


def test_fetch_as_of_with_nothing_available_raises_and_is_not_a_cached_failure(tmp_path):
    as_of = datetime(2025, 6, 1, tzinfo=UTC)
    req = FactRequest("TCS.NS", "revenue", *FY25, as_of=as_of)
    late = fact("late", available_at=datetime(2025, 7, 1, tzinfo=UTC))
    unknown = fact("unknown", available_at=None)
    provider = FakeProvider(ProviderResult.found([late, unknown], [snapshot()]))
    service = make_service(tmp_path, provider)
    for _ in range(2):
        with pytest.raises(NotAvailableAsOf) as raised:
            service.fetch_fact("alice", req)
    assert raised.value.code == "not_available_as_of"
    assert raised.value.details["available_after_as_of"] == ["late"]
    assert raised.value.details["available_at_unknown"] == ["unknown"]
    assert provider.calls == 1  # the second call used the cached *found* result, not a cached failure
    assert not service.cache.get(req).is_empty
    assert service.store.list_facts("alice") == [] and service.store.get_snapshot("alice", "s1") is None


def test_fetch_without_as_of_stores_facts_with_unknown_availability(tmp_path):
    provider = FakeProvider(ProviderResult.found([fact("unknown", available_at=None)], [snapshot()]))
    service = make_service(tmp_path, provider)
    assert [f.id for f in service.fetch_fact("alice", request())] == ["unknown"]


def test_fetch_fact_without_provider(service):
    with pytest.raises(ProviderUnavailable, match="no fact provider configured") as raised:
        service.fetch_fact("alice", request())
    assert raised.value.code == "provider_unavailable"


# -- get_run_evidence -----------------------------------------------------------------

def research_report():
    now = datetime.now(UTC)
    web = Evidence(id="e1", url="https://example.com/filing", title="Filing", published_at=now,
                   retrieved_at=now, source_type="filing", excerpt="Revenue was 100")
    failed = Evidence(id="e2", url="https://example.com/news", title="News", retrieved_at=now,
                      source_type="news", excerpt="Revenue rose")
    tool = Evidence(id="e3", url="urn:tool:quant_internal:analyze_statistics", title="Statistics",
                    retrieved_at=now, source_type="market_data", excerpt="Return was 5%")
    claims = [
        Claim(id="c1", text="Revenue was 100", evidence_ids=["e1"], kind="fact"),
        Claim(id="c2", text="Revenue rose", evidence_ids=["e2"], kind="fact"),
        Claim(id="c3", text="Return was 5%", evidence_ids=["e3"], kind="calculation", method="(end/start)-1"),
    ]
    return ResearchReport(
        question="Evaluate", tickers=["TCS.NS"], created_at=now, depth="quick", summary="done",
        outcome="supported", confidence="moderate", claims=claims, evidence=[web, failed, tool],
        verified_claim_ids=["c1"], assumptions=[], warnings=["model review only"], disagreements=[],
        agent_findings={"company": Findings(summary="done", evidence=[web], claims=[claims[0]])},
        invocation_count=4,
        source_retrievals={"e1": {"status": "retrieved"}, "e2": {"status": "failed", "reason": "timeout"}},
        execution_trace=[{"role": "quant", "tool_events": [{"type": "mcpToolCall", "status": "completed"}]}],
        execution_status="partial_failure",
    )


def new_job(research_store, owner="alice", complete=True):
    job = research_store.create(owner, "Evaluate TCS", ["TCS.NS"], "quick")
    if complete:
        research_store.update(owner, job["id"], status="completed", stage="completed",
                              report=research_report().model_dump(mode="json"))
    else:
        research_store.update(owner, job["id"], status="running", stage="quant")
    return job["id"]


def test_run_evidence_for_completed_job(service, research_store):
    job_id = new_job(research_store)
    out = service.get_run_evidence("alice", job_id)
    report = research_report()
    assert (out["job_id"], out["status"], out["stage"]) == (job_id, "completed", "completed")
    assert out["question"] == "Evaluate TCS" and out["tickers"] == ["TCS.NS"]
    assert out["report_available"] is True
    assert [e["id"] for e in out["evidence"]] == ["e1", "e2", "e3"]
    assert out["evidence"][0]["url"] == "https://example.com/filing"
    assert set(out["evidence"][0]) == {"id", "title", "url", "source_type", "published_at", "retrieved_at"}
    assert out["retrieval_counts"] == evaluate_report(report)["automatic"]["source_retrieval_counts"]
    assert out["retrieval_counts"]["retrieved"] == 1 and out["retrieval_counts"]["failed"] == 1
    assert out["source_retrievals"]["e2"]["reason"] == "timeout"
    assert [c["id"] for c in out["claims"]] == ["c1", "c2", "c3"]
    assert out["claims"][2]["method"] == "(end/start)-1" and out["claims"][0]["evidence_ids"] == ["e1"]
    assert out["verified_claim_ids"] == ["c1"] and out["verification_basis"] == "model_review"
    assert out["execution_trace"] == report.execution_trace
    assert out["warnings"] == ["model review only"]
    assert out["facts"] == [] and out["calculations"] == []
    assert out["fact_coverage"]["coverage"] is None  # unknown, not a perfect score


def test_run_evidence_for_running_job_has_null_report_sections(service, research_store):
    job_id = new_job(research_store, complete=False)
    out = service.get_run_evidence("alice", job_id)
    assert (out["status"], out["stage"], out["report_available"]) == ("running", "quant", False)
    for key in ("evidence", "source_retrievals", "retrieval_counts", "claims", "verified_claim_ids",
                "verification_basis", "execution_trace", "warnings"):
        assert out[key] is None, key
    assert out["question"] == "Evaluate TCS" and out["facts"] == []


def test_run_evidence_for_failed_job_without_report(service, research_store):
    job = research_store.create("alice", "Q", ["TCS.NS"], "quick")
    research_store.update("alice", job["id"], status="failed", stage="failed", error="boom")
    out = service.get_run_evidence("alice", job["id"])
    assert out["status"] == "failed" and out["report_available"] is False and out["claims"] is None


def test_run_evidence_hides_other_owners_jobs_identically(service, research_store):
    job_id = new_job(research_store)
    with pytest.raises(InsufficientEvidence, match="research job not found") as foreign:
        service.get_run_evidence("bob", job_id)
    with pytest.raises(InsufficientEvidence) as unknown:
        service.get_run_evidence("bob", "no-such-job")
    assert foreign.value.to_dict() == unknown.value.to_dict()


def test_run_evidence_includes_linked_facts_and_calculations(service, research_store):
    job_id = new_job(research_store)
    other_job = new_job(research_store)
    record(service, "alice", fact("a", value="0", raw_value="0"),
           fact("b", metric="ebitda", value=None, missing_reason="not disclosed", raw_value=""), job_id=job_id)
    record(service, "alice", fact("c", metric="margin"), job_id=other_job)
    record(service, "alice", fact("d", metric="ebitda", value="50", raw_value="50"), job_id=job_id)
    calc = service.calculate_metric("alice", "ratio", ["a", "d"], job_id=job_id)
    service.calculate_metric("alice", "ratio", ["c", "d"], job_id=other_job)
    out = service.get_run_evidence("alice", job_id)
    assert [f["fact"]["id"] for f in out["facts"]] == ["a", "b", "d"]
    assert out["facts"][0]["normalized_value"] == "0" and out["facts"][1]["missing_reason"] == "not disclosed"
    assert out["facts"][0]["snapshot"]["id"] == "s1"
    assert [c["id"] for c in out["calculations"]] == [calc["id"]]
    assert out["fact_coverage"]["total"] == 3 and out["fact_coverage"]["with_value"] == 2
    assert out["fact_coverage"]["missing_reasons"] == {"b": "not disclosed"}


def test_run_evidence_facts_are_owner_scoped(service, research_store):
    job_id = new_job(research_store)
    record(service, "bob", fact("x"), job_id=job_id)  # bob links a fact to a job id he does not own
    assert service.get_run_evidence("alice", job_id)["facts"] == []


# -- job links, id handling, report guards -------------------------------------------

def test_fact_fetched_under_two_jobs_shows_in_both_run_evidence(tmp_path, research_store):
    provider = FakeProvider(ProviderResult.found([fact("f1")], [snapshot()]))
    service = make_service(tmp_path, provider, research_store)
    job1, job2 = new_job(research_store), new_job(research_store)
    service.fetch_fact("alice", request(), job_id=job1)
    service.fetch_fact("alice", request(), job_id=job2)
    for job_id in (job1, job2):
        out = service.get_run_evidence("alice", job_id)
        assert [f["fact"]["id"] for f in out["facts"]] == ["f1"]
        assert out["facts"][0]["snapshot"]["id"] == "s1"
    assert len(service.store.list_facts("alice")) == 1


def test_calculation_reused_in_two_jobs_shows_in_both_with_its_inputs(service, research_store):
    record(service, "alice", fact("a"), fact("b", metric="ebitda", value="50", raw_value="50"))
    job1, job2 = new_job(research_store), new_job(research_store)
    first = service.calculate_metric("alice", "ratio", ["a", "b"], job_id=job1)
    second = service.calculate_metric("alice", "ratio", ["a", "b"], job_id=job2)
    assert first["id"] == second["id"]
    for job_id in (job1, job2):
        out = service.get_run_evidence("alice", job_id)
        assert [c["id"] for c in out["calculations"]] == [first["id"]]
        assert [f["fact"]["id"] for f in out["facts"]] == ["a", "b"]  # inputs travel with the calculation
    other = new_job(research_store)
    assert service.get_run_evidence("alice", other)["calculations"] == []
    service.calculate_metric("alice", "difference", ["a", "b"], job_id=other, save=False)
    assert service.get_run_evidence("alice", other)["calculations"] == []  # nothing saved, nothing linked


def test_fact_recorded_without_job_is_linked_later(service, research_store):
    record(service, "alice", fact("a"))
    job_id = new_job(research_store)
    assert service.get_run_evidence("alice", job_id)["facts"] == []
    service.record_fact("alice", fact("a"), job_id=job_id)
    assert [f["fact"]["id"] for f in service.get_run_evidence("alice", job_id)["facts"]] == ["a"]


def test_ids_are_stripped_and_empty_ids_have_clear_errors(service):
    record(service, "alice", fact("f1"), fact("f2", metric="ebitda"))
    assert service.get_fact("alice", " f1 ")["fact"]["id"] == "f1"
    assert service.coverage("alice", [" f1 ", "f1", "f2"])["total"] == 2
    assert service.calculate_metric("alice", "ratio", [" f1 ", "f2\n"])["value"] == "1"
    for bad in ("", "  ", None):
        with pytest.raises(ValueError, match="non-empty"):
            service.get_fact("alice", bad)
        with pytest.raises(ValueError, match="non-empty"):
            service.coverage("alice", ["f1", bad])


def test_run_evidence_with_invalid_stored_report_is_a_typed_error(service, research_store):
    job = research_store.create("alice", "Q", ["TCS.NS"], "quick")
    research_store.update("alice", job["id"], status="completed", stage="completed", report={"bogus": 1})
    with pytest.raises(InsufficientEvidence, match="stored report is invalid") as raised:
        service.get_run_evidence("alice", job["id"])
    assert raised.value.code == "insufficient_evidence"


@pytest.mark.parametrize("status, stage", [("running", "quant"), ("failed", "failed")])
def test_run_evidence_ignores_a_stored_report_unless_job_is_completed(service, research_store, status, stage):
    job = research_store.create("alice", "Q", ["TCS.NS"], "quick")
    research_store.update("alice", job["id"], status=status, stage=stage,
                          report=research_report().model_dump(mode="json"))
    assert research_store.get("alice", job["id"])["report"] is not None  # a report really is stored
    out = service.get_run_evidence("alice", job["id"])
    assert out["status"] == status and out["report_available"] is False
    for key in ("evidence", "source_retrievals", "retrieval_counts", "claims", "verified_claim_ids",
                "verification_basis", "execution_trace", "warnings"):
        assert out[key] is None, key


# -- run record and claim states in run evidence --------------------------------------------

def test_run_evidence_exposes_run_record_fields_for_completed_job(service, research_store):
    from quant_brain.core.research_workflow import ClaimState
    report = research_report()
    report = report.model_copy(update={
        "as_of": report.created_at,
        "run_metadata": {"workflow": {"depth": "quick", "roles": ["lead"]}, "cost_usd": None,
                         "cost_basis": "not_measured"},
        "claim_states": {"c1": ClaimState(state="model_reviewed_verified", reasons=["ok"],
                                          evidence_retrieval={"e1": "retrieved"}),
                         "c2": ClaimState(state="unverified"), "c3": ClaimState(state="unverified")},
    })
    job = research_store.create("alice", "Evaluate TCS", ["TCS.NS"], "quick")
    research_store.update("alice", job["id"], status="completed", stage="completed",
                          report=report.model_dump(mode="json"))
    out = service.get_run_evidence("alice", job["id"])
    assert out["as_of"] == report.model_dump(mode="json")["as_of"]
    assert out["run_metadata"]["cost_basis"] == "not_measured" and out["run_metadata"]["cost_usd"] is None
    assert out["claim_states"]["c1"] == {"state": "model_reviewed_verified", "reasons": ["ok"],
                                         "evidence_retrieval": {"e1": "retrieved"}}
    assert out["claim_states"]["c2"]["state"] == "unverified"


def test_run_evidence_for_older_stored_report_defaults_new_fields(service, research_store):
    out = service.get_run_evidence("alice", new_job(research_store))  # report built without run-record fields
    assert out["run_metadata"] == {} and out["claim_states"] == {}
    assert out["as_of"] is not None  # defaults to the report's created_at


@pytest.mark.parametrize("status,stage", [("running", "quant"), ("failed", "failed"), ("cancelled", "cancelled")])
def test_run_record_fields_are_null_unless_job_is_completed(service, research_store, status, stage):
    job = research_store.create("alice", "Q", ["TCS.NS"], "quick")
    research_store.update("alice", job["id"], status=status, stage=stage,
                          report=research_report().model_dump(mode="json"))
    out = service.get_run_evidence("alice", job["id"])
    for key in ("as_of", "run_metadata", "claim_states"):
        assert out[key] is None, key
