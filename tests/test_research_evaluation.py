from datetime import datetime, timezone

import pytest

from quant_brain.core.research_evaluation import evaluate_report
from quant_brain.core.research_workflow import Claim, Evidence, Findings, ResearchReport


def report():
    now = datetime.now(timezone.utc)
    web = Evidence(id="e1", url="https://example.com/filing", title="Filing", published_at=now,
                   retrieved_at=now, source_type="filing", excerpt="Revenue was 100")
    tool = Evidence(id="e2", url="urn:tool:quant_internal:analyze_statistics", title="Statistics",
                    retrieved_at=now, source_type="market_data", excerpt="Return was 5%")
    fact = Claim(id="c1", text="Revenue was 100", evidence_ids=["e1"], kind="fact")
    calculation = Claim(id="c2", text="Return was 5%", evidence_ids=["e2"],
                        kind="calculation", method="(end/start)-1")
    finding = Findings(summary="done", evidence=[web, tool], claims=[fact, calculation])
    return ResearchReport(
        question="Evaluate", tickers=["TEST.NS"], created_at=now, depth="quick",
        summary="done", outcome="supported", confidence="moderate",
        claims=[fact, calculation], evidence=[web, tool], verified_claim_ids=["c1"],
        assumptions=[], warnings=[], disagreements=[], agent_findings={"company": finding},
        invocation_count=4, source_retrievals={"e1": {"status": "retrieved"}},
        execution_trace=[{"role": "quant", "tool_events": [
            {"type": "mcpToolCall", "status": "completed", "has_error": False},
            {"type": "mcpToolCall", "status": "failed", "has_error": True},
            {"type": "webSearch"},
        ]}], execution_status="partial_failure",
    )


def test_automatic_metrics_have_explicit_denominators():
    result = evaluate_report(report(), latency_ms=1234.567, estimated_cost_usd=.01234567)
    metrics = result["automatic"]
    assert metrics["citation_coverage"] == 1.0
    assert metrics["verified_claim_coverage"] == .5
    assert metrics["calculation_method_coverage"] == 1.0
    assert metrics["publication_date_coverage"] == 1.0
    assert metrics["retrieved_source_coverage"] == 1.0
    assert metrics["tool_call_success_rate"] == .5
    assert result["operations"] == {"latency_ms": 1234.57, "estimated_cost_usd": .012346}


def test_independent_labels_score_only_annotated_claims():
    result = evaluate_report(report(), labels={
        "expected_outcome": "mixed",
        "claim_support": {"c1": True, "unknown": False},
        "calculation_correctness": {"c2": False},
    })
    judged = result["adjudicated"]
    assert judged["claim_support_accuracy"] == 1.0
    assert judged["claim_support_sample_size"] == 1
    assert judged["calculation_accuracy"] == 0.0
    assert judged["calculation_sample_size"] == 1
    assert judged["outcome_match"] is False


def test_empty_categories_are_unknown_not_fake_perfect_scores():
    parsed = report().model_copy(update={
        "claims": [], "evidence": [], "verified_claim_ids": [],
        "source_retrievals": {}, "execution_trace": [], "agent_findings": {},
    })
    result = evaluate_report(parsed)
    assert result["automatic"]["citation_coverage"] is None
    assert result["automatic"]["tool_call_success_rate"] is None
    assert result["adjudicated"]["claim_support_accuracy"] is None


def _report_citing(retrievals, *, include_web=True):
    """Report citing one web source per entry (None = no retrieval record) plus tool evidence."""
    now = datetime.now(timezone.utc)
    entries = list(retrievals) if include_web else []
    sources = [
        Evidence(id=f"w{index}", url=f"https://example.com/source-{index}", title=f"Source {index}",
                 published_at=now, retrieved_at=now, source_type="news" if record is None else "filing",
                 excerpt="Revenue was 100")
        for index, record in enumerate(entries)
    ]
    tool = Evidence(id="t1", url="urn:tool:quant_internal:analyze_statistics", title="Statistics",
                    retrieved_at=now, source_type="market_data", excerpt="Return was 5%")
    claim = Claim(id="c1", text="Revenue was 100", kind="fact",
                  evidence_ids=[source.id for source in sources] + ["t1"])
    records = {f"w{index}": record for index, record in enumerate(entries) if record is not None}
    return ResearchReport(
        question="Evaluate", tickers=["TEST.NS"], created_at=now, depth="quick",
        summary="done", outcome="supported", confidence="moderate",
        claims=[claim], evidence=[*sources, tool], verified_claim_ids=["c1"],
        assumptions=[], warnings=[], disagreements=[],
        agent_findings={"company": Findings(summary="done", evidence=[*sources, tool], claims=[claim])},
        invocation_count=1, source_retrievals=records, execution_trace=[], execution_status="not_observed",
    )


def test_cited_source_without_retrieval_record_counts_against_coverage():
    result = evaluate_report(_report_citing([{"status": "retrieved"}, None]))
    metrics = result["automatic"]
    assert result["metric_version"] == "1.1"
    assert metrics["retrieved_source_coverage"] == .5
    assert metrics["attempted_source_success_rate"] == 1.0
    assert metrics["source_retrieval_counts"] == {
        "cited_web_sources": 2, "retrieved": 1, "failed": 0, "not_attempted": 0, "no_retrieval_record": 1,
    }


def test_failed_retrieval_lowers_both_coverage_and_attempted_success_rate():
    metrics = evaluate_report(_report_citing([{"status": "retrieved"}, {"status": "failed"}]))["automatic"]
    assert metrics["retrieved_source_coverage"] == .5
    assert metrics["attempted_source_success_rate"] == .5
    assert metrics["failed_source_citation_rate"] == .5
    assert metrics["source_retrieval_counts"] == {
        "cited_web_sources": 2, "retrieved": 1, "failed": 1, "not_attempted": 0, "no_retrieval_record": 0,
    }


def test_not_attempted_source_is_in_coverage_denominator_but_not_attempt_rate():
    metrics = evaluate_report(_report_citing([{"status": "retrieved"}, {"status": "not_attempted"}]))["automatic"]
    assert metrics["retrieved_source_coverage"] == .5
    assert metrics["attempted_source_success_rate"] == 1.0
    counts = metrics["source_retrieval_counts"]
    assert counts["not_attempted"] == 1 and counts["no_retrieval_record"] == 0


def test_all_cited_sources_without_records_is_zero_coverage_not_unknown():
    metrics = evaluate_report(_report_citing([None, None]))["automatic"]
    assert metrics["retrieved_source_coverage"] == 0.0
    assert metrics["attempted_source_success_rate"] is None
    assert metrics["source_retrieval_counts"]["no_retrieval_record"] == 2


def test_no_cited_web_sources_is_unknown_coverage():
    metrics = evaluate_report(_report_citing([], include_web=False))["automatic"]
    assert metrics["retrieved_source_coverage"] is None
    assert metrics["attempted_source_success_rate"] is None
    assert metrics["source_retrieval_counts"] == {
        "cited_web_sources": 0, "retrieved": 0, "failed": 0, "not_attempted": 0, "no_retrieval_record": 0,
    }


def test_source_retrieval_counts_sum_to_cited_web_sources():
    records = [{"status": "retrieved"}, {"status": "failed"}, {"status": "not_attempted"}, None]
    counts = evaluate_report(_report_citing(records))["automatic"]["source_retrieval_counts"]
    assert sum(value for key, value in counts.items() if key != "cited_web_sources") == counts["cited_web_sources"] == 4


@pytest.mark.parametrize("record", [{"status": "weird"}, {"reason": "no status key"}])
def test_unrecognised_or_missing_status_is_bucketed_as_not_attempted(record):
    metrics = evaluate_report(_report_citing([{"status": "retrieved"}, record]))["automatic"]
    counts = metrics["source_retrieval_counts"]
    assert counts == {"cited_web_sources": 2, "retrieved": 1, "failed": 0, "not_attempted": 1, "no_retrieval_record": 0}
    assert sum(value for key, value in counts.items() if key != "cited_web_sources") == counts["cited_web_sources"]
    assert metrics["retrieved_source_coverage"] == .5
    assert metrics["attempted_source_success_rate"] == 1.0


def test_source_cited_by_many_claims_counts_once_and_stray_records_are_ignored():
    parsed = _report_citing([{"status": "retrieved"}, None])
    extra = [Claim(id=f"x{index}", text="Revenue was 100", kind="fact", evidence_ids=["w0", "w1", "t1"])
             for index in range(3)]
    parsed = parsed.model_copy(update={
        "claims": [*parsed.claims, *extra],
        # Records for uncited evidence and for urn: tool evidence must not change the counts.
        "source_retrievals": {**parsed.source_retrievals, "t1": {"status": "failed"}, "unknown": {"status": "retrieved"}},
    })
    metrics = evaluate_report(parsed)["automatic"]
    assert metrics["source_retrieval_counts"] == {
        "cited_web_sources": 2, "retrieved": 1, "failed": 0, "not_attempted": 0, "no_retrieval_record": 1,
    }
    assert metrics["retrieved_source_coverage"] == .5
    assert metrics["failed_source_citation_rate"] == 0.0
