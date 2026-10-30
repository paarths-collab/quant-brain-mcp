import asyncio

import pytest

from quant_brain.core.research_workflow import run_research

EVIDENCE = {"id": "company_e1", "url": "https://example.com/results", "title": "Results", "retrieved_at": "2026-01-01T10:00:00Z", "source_type": "company", "excerpt": "Revenue increased"}
CLAIM = {"id": "company_c1", "text": "Revenue increased", "evidence_ids": ["company_e1"], "kind": "fact"}


class FakeRuntime:
    def __init__(self, corrections=0):
        self.roles = []
        self.corrections = corrections
        self.started = set()
        self.both = asyncio.Event()

    async def run(self, role, prompt):
        self.roles.append(role)
        result = {"summary": role}
        if role in ("company", "quant"):
            self.started.add(role)
            if len(self.started) == 2:
                self.both.set()
            await asyncio.wait_for(self.both.wait(), 1)
        if role == "company":
            result.update(evidence=[EVIDENCE], claims=[CLAIM])
        if role == "auditor":
            result.update(verified_claim_ids=["company_c1"], outcome="supported", needs_correction=self.corrections > 0)
            self.corrections -= 1
        if role == "synthesizer":
            result.update(claims=[CLAIM], outcome="supported", confidence="moderate")
        return result


def test_parallel_research_and_audited_report():
    async def run():
        runtime = FakeRuntime()
        events = []
        async def event(role, payload):
            events.append((role, payload["status"]))
        report = await run_research("Research this company", ["RELIANCE.NS"], runtime=runtime, on_event=event)
        assert report.outcome == "supported"
        assert report.verified_claim_ids == ["company_c1"]
        assert report.invocation_count == 6
        assert runtime.roles == ["lead", "company", "quant", "skeptic", "auditor", "synthesizer"]
        assert len(events) == 12
    asyncio.run(run())


@pytest.mark.parametrize("depth,calls", [("quick", 4), ("standard", 8), ("deep", 10)])
def test_corrections_bounded(depth, calls):
    async def run():
        report = await run_research("Investigate", depth=depth, runtime=FakeRuntime(corrections=20))
        assert report.invocation_count == calls
        assert report.outcome == "insufficient_evidence"
        assert report.confidence == "low"
    asyncio.run(run())


def test_unknown_citation_rejected():
    class Invalid(FakeRuntime):
        async def run(self, role, prompt):
            result = await super().run(role, prompt)
            if role == "synthesizer":
                result["claims"] = [{**CLAIM, "id": "new_claim", "evidence_ids": ["made_up"]}]
            return result
    with pytest.raises(ValueError, match="Unknown evidence"):
        asyncio.run(run_research("Investigate", runtime=Invalid()))


def test_synthesis_cannot_add_unaudited_claim():
    class Invalid(FakeRuntime):
        async def run(self, role, prompt):
            result = await super().run(role, prompt)
            if role == "synthesizer":
                result["claims"] = [{**CLAIM, "id": "new_claim"}]
            return result
    with pytest.raises(ValueError, match="unaudited"):
        asyncio.run(run_research("Investigate", runtime=Invalid()))


def test_runtime_failure_cancels_parallel_worker():
    class Broken:
        cancelled = False
        async def run(self, role, prompt):
            if role == "company":
                await asyncio.sleep(0)
                raise RuntimeError("provider unavailable")
            if role == "quant":
                try:
                    await asyncio.sleep(20)
                except asyncio.CancelledError:
                    self.cancelled = True
                    raise
            return {"summary": role}
    async def run():
        runtime = Broken()
        with pytest.raises(RuntimeError, match="unavailable"):
            await run_research("Investigate", runtime=runtime)
        assert runtime.cancelled
    asyncio.run(run())


def test_auditor_cannot_verify_unknown_claim():
    class Invalid(FakeRuntime):
        async def run(self, role, prompt):
            result = await super().run(role, prompt)
            if role == "auditor":
                result["verified_claim_ids"] = ["nonexistent"]
            return result
    with pytest.raises(ValueError, match="unknown prior"):
        asyncio.run(run_research("Investigate", runtime=Invalid()))


def test_auditor_cannot_upgrade_insufficient_synthesis():
    class Insufficient(FakeRuntime):
        async def run(self, role, prompt):
            result = await super().run(role, prompt)
            if role == "auditor":
                result.update(outcome="mixed", confidence="high")
            if role == "synthesizer":
                result.update(outcome="insufficient_evidence", confidence="high")
            return result
    report = asyncio.run(run_research("Investigate", runtime=Insufficient()))
    assert report.outcome == "insufficient_evidence"
    assert report.confidence == "low"


def test_report_discloses_model_review_provenance():
    report = asyncio.run(run_research("Investigate", runtime=FakeRuntime()))
    assert report.verification_basis == "model_review"
    assert any("not been independently attested" in warning for warning in report.warnings)


def test_correction_prompt_has_distinct_call_namespace():
    class Capture(FakeRuntime):
        prompts = []
        async def run(self, role, prompt):
            self.prompts.append(prompt)
            return await super().run(role, prompt)
    runtime = Capture(corrections=1)
    asyncio.run(run_research("Investigate", runtime=runtime))
    assert any("CALL ID: company." in prompt for prompt in runtime.prompts)
    assert any("CALL ID: quant." in prompt for prompt in runtime.prompts)
    assert any("CALL ID: correction_1." in prompt for prompt in runtime.prompts)


def test_conflicting_parallel_claim_ids_fail_closed():
    class Collision(FakeRuntime):
        async def run(self, role, prompt):
            result = await super().run(role, prompt)
            if role == "quant":
                result.update(evidence=[EVIDENCE], claims=[{**CLAIM, "text": "Revenue declined"}])
            return result
    with pytest.raises(ValueError, match="Conflicting claim ID"):
        asyncio.run(run_research("Investigate", runtime=Collision()))


def test_analyst_self_checks_do_not_replace_auditor():
    class SelfChecked(FakeRuntime):
        async def run(self, role, prompt):
            result = await super().run(role, prompt)
            if role == "company":
                result["verified_claim_ids"] = [CLAIM["id"]]
            if role == "auditor":
                result["verified_claim_ids"] = []
            return result
    report = asyncio.run(run_research("Investigate", runtime=SelfChecked()))
    assert report.verified_claim_ids == []
    assert report.outcome == "insufficient_evidence"


def test_allowlisted_tool_evidence_is_preserved_without_fake_web_url():
    from quant_brain.core.research_workflow import Evidence
    tool_uri = "urn:tool:quant_internal:get_quote"
    evidence = Evidence.model_validate({**EVIDENCE, "url": tool_uri, "source_type": "market_data"})
    assert evidence.model_dump(mode="json")["url"] == tool_uri


@pytest.mark.parametrize("url", [
    "urn:tool:quant_internal:start_research",
    "urn:tool:quant_internal:execute_trade",
    "urn:tool:other:get_quote",
    "file:///etc/passwd",
    "javascript:alert(1)",
])
def test_tool_evidence_rejects_unknown_tools_and_unsafe_urls(url):
    from quant_brain.core.research_workflow import Evidence
    with pytest.raises(ValueError):
        Evidence.model_validate({**EVIDENCE, "url": url})


def test_report_preserves_runtime_owned_execution_trace():
    runtime = FakeRuntime()
    runtime.executions = [{"role": "quant", "tool_events": [
        {"type": "mcpToolCall", "server": "quant_internal", "tool": "get_quote", "status": "completed", "has_error": False},
        {"type": "webSearch"},
    ]}]
    report = asyncio.run(run_research("Investigate", runtime=runtime))
    assert report.execution_trace == runtime.executions
    assert report.verification_basis == "model_review"


def test_report_trace_defaults_empty_without_runtime_metadata():
    report = asyncio.run(run_research("Investigate", runtime=FakeRuntime()))
    assert report.execution_trace == []


def test_model_cannot_supply_execution_trace():
    class Fabricated(FakeRuntime):
        async def run(self, role, prompt):
            result = await super().run(role, prompt)
            if role == "company":
                result["execution_trace"] = [{"role": "company", "tool_events": [{"type": "webSearch"}]}]
            return result
    with pytest.raises(ValueError, match="execution_trace"):
        asyncio.run(run_research("Investigate", runtime=Fabricated()))


def test_failed_runtime_call_caps_quality_and_discloses_partial_execution():
    class Optimistic(FakeRuntime):
        async def run(self, role, prompt):
            result = await super().run(role, prompt)
            if role in ("auditor", "synthesizer"):
                result["confidence"] = "high"
            return result
    runtime = Optimistic()
    runtime.executions = [{"role": "quant", "tool_events": [
        {"type": "mcpToolCall", "tool": "analyze_momentum", "status": "failed", "has_error": True},
    ]}]
    report = asyncio.run(run_research("Investigate", runtime=runtime))
    assert report.execution_status == "partial_failure"
    assert report.confidence == "low"
    assert report.outcome == "mixed"
    assert report.summary.startswith("Partial research")
    assert any("not an all-pass" in warning for warning in report.warnings)


def test_retrieval_failures_reach_auditor_and_cap_report(monkeypatch):
    import quant_brain.core.research_workflow as workflow
    async def retrieve(evidence, cache):
        return {"company_e1": {"status": "failed", "reason": "Source HTTP 403"}}
    monkeypatch.setattr(workflow, "retrieve_sources", retrieve)
    class Capture(FakeRuntime):
        audit_prompt = None
        async def run(self, role, prompt):
            if role == "auditor":
                self.audit_prompt = prompt
            return await super().run(role, prompt)
    runtime = Capture()
    report = asyncio.run(run_research("Investigate", runtime=runtime))
    assert "Source HTTP 403" in runtime.audit_prompt
    assert report.source_retrievals["company_e1"]["status"] == "failed"
    assert report.outcome == "mixed"
    assert report.confidence == "low"
    assert report.execution_status == "not_observed"


def test_missing_publication_dates_and_unfetched_sources_prevent_high_confidence():
    class Optimistic(FakeRuntime):
        async def run(self, role, prompt):
            result = await super().run(role, prompt)
            if role in ("auditor", "synthesizer"):
                result["confidence"] = "high"
            return result
    report = asyncio.run(run_research("Investigate", runtime=Optimistic()))
    assert report.confidence == "moderate"
    assert any("Publication dates are unknown" in warning for warning in report.warnings)
    assert report.source_retrievals["company_e1"]["status"] == "not_attempted"


class _DatedHighConfidence(FakeRuntime):
    source_type = "company"

    async def run(self, role, prompt):
        result = await super().run(role, prompt)
        if role == "company":
            result["evidence"] = [{**EVIDENCE, "source_type": self.source_type, "published_at": "2026-01-01T09:00:00Z"}]
        if role in ("auditor", "synthesizer"):
            result["confidence"] = "high"
        return result


def test_cited_web_source_without_retrieval_record_prevents_high_confidence(monkeypatch):
    import quant_brain.core.research_workflow as workflow
    async def retrieve(evidence, cache):
        return {e.id: {"status": "retrieved"} for e in evidence if e.source_type == "company"}
    monkeypatch.setattr(workflow, "retrieve_sources", retrieve)
    control = asyncio.run(run_research("Investigate", runtime=_DatedHighConfidence()))
    assert control.confidence == "high"
    assert not any("lacks server-retrieved text" in warning for warning in control.warnings)

    runtime = _DatedHighConfidence()
    runtime.source_type = "news"
    report = asyncio.run(run_research("Investigate", runtime=runtime))
    assert report.source_retrievals == {}
    assert report.confidence == "moderate"
    assert report.outcome == "supported"
    assert any("lacks server-retrieved text: company_e1" in warning for warning in report.warnings)
    # No retrieval record is a weaker state than a failed retrieval.
    assert not any("Server source retrieval failed" in warning for warning in report.warnings)
    assert not report.summary.startswith("Partial research")
    assert report.summary.startswith("Research outcome: supported; confidence: moderate.")


def test_cited_tool_urn_without_retrieval_record_does_not_prevent_high_confidence(monkeypatch):
    import quant_brain.core.research_workflow as workflow
    async def retrieve(evidence, cache):
        return {e.id: {"status": "retrieved"} for e in evidence if e.source_type == "company"}
    monkeypatch.setattr(workflow, "retrieve_sources", retrieve)
    tool = {**EVIDENCE, "id": "quant_e1", "url": "urn:tool:quant_internal:get_quote",
            "source_type": "market_data", "published_at": "2026-01-01T09:00:00Z"}
    tool_claim = {**CLAIM, "id": "company_c1", "evidence_ids": ["company_e1", "quant_e1"]}

    class WithToolEvidence(_DatedHighConfidence):
        async def run(self, role, prompt):
            result = await super().run(role, prompt)
            if role == "company":
                result["evidence"] = [*result["evidence"], tool]
                result["claims"] = [tool_claim]
            if role == "synthesizer":
                result["claims"] = [tool_claim]
            return result
    report = asyncio.run(run_research("Investigate", runtime=WithToolEvidence()))
    assert "quant_e1" not in report.source_retrievals
    assert report.confidence == "high"
    assert not any("lacks server-retrieved text" in warning for warning in report.warnings)


@pytest.mark.parametrize("limitation", ["correction", "tool_failure", "audit_confidence", "audit_outcome", "missing_source"])
def test_downgraded_summary_does_not_repeat_superseded_model_conclusion(monkeypatch, limitation):
    import quant_brain.core.research_workflow as workflow
    raw_summary = "SUPPORTED WITH HIGH CONFIDENCE: an unqualified bullish conclusion."
    async def retrieve(evidence, cache):
        status = "not_attempted" if limitation == "missing_source" else "retrieved"
        return {e.id: {"status": status} for e in evidence}
    monkeypatch.setattr(workflow, "retrieve_sources", retrieve)

    class Overconfident(FakeRuntime):
        async def run(self, role, prompt):
            result = await super().run(role, prompt)
            if role == "company":
                result["evidence"] = [{**EVIDENCE, "published_at": "2026-01-01T09:00:00Z"}]
            if role in ("auditor", "synthesizer"):
                result["confidence"] = "high"
            if role == "auditor":
                if limitation == "correction":
                    result["needs_correction"] = True
                if limitation == "audit_confidence":
                    result["confidence"] = "low"
                if limitation == "audit_outcome":
                    result["outcome"] = "mixed"
            if role == "synthesizer":
                result["summary"] = raw_summary
            return result
    runtime = Overconfident()
    if limitation == "tool_failure":
        runtime.executions = [{"tool_events": [{"type": "mcpToolCall", "status": "completed", "has_error": True}]}]
    report = asyncio.run(run_research("Investigate", depth="quick", runtime=runtime))
    assert raw_summary not in report.summary
    assert "confidence: " + report.confidence in report.summary
    assert report.agent_findings["synthesizer"].summary == raw_summary
    if limitation == "correction":
        assert report.summary.startswith("Insufficient evidence")
    elif limitation == "tool_failure":
        assert report.summary.startswith("Partial research")
    else:
        assert "outcome: " + report.outcome in report.summary


# -- ResearchRun metadata and per-claim states -----------------------------------------------

def _patch_retrieval(monkeypatch, records):
    import quant_brain.core.research_workflow as workflow

    async def retrieve(evidence, cache):
        return dict(records)
    monkeypatch.setattr(workflow, "retrieve_sources", retrieve)


class _TwoClaims(FakeRuntime):
    """company_c1 is audited; company_c2 (second source) is not in the auditor's verified list."""
    E2 = {**EVIDENCE, "id": "company_e2", "url": "https://example.com/other", "published_at": "2026-01-01T09:00:00Z"}
    C2 = {**CLAIM, "id": "company_c2", "evidence_ids": ["company_e2"]}

    async def run(self, role, prompt):
        result = await super().run(role, prompt)
        if role == "company":
            result["evidence"] = [{**EVIDENCE, "published_at": "2026-01-01T09:00:00Z"}, self.E2]
            result["claims"] = [CLAIM, self.C2]
        if role == "synthesizer":
            result["claims"] = [CLAIM, self.C2]
        return result


def test_claim_states_verified_and_unverified(monkeypatch):
    _patch_retrieval(monkeypatch, {"company_e1": {"status": "retrieved"}, "company_e2": {"status": "retrieved"}})
    report = asyncio.run(run_research("Investigate", runtime=_TwoClaims()))
    # The unverified claim forces the pre-existing insufficient_evidence downgrade; states only describe it.
    assert report.outcome == "insufficient_evidence"
    assert report.verified_claim_ids == ["company_c1"]
    verified, unverified = report.claim_states["company_c1"], report.claim_states["company_c2"]
    assert unverified.state == "unverified"
    assert unverified.evidence_retrieval == {"company_e2": "retrieved"}
    # A verified claim in a report whose outcome was withheld is not presented as supported.
    assert verified.state == "withheld"
    assert set(report.claim_states) == {"company_c1", "company_c2"}


def test_claim_state_model_reviewed_verified_when_audited_and_retrieved(monkeypatch):
    _patch_retrieval(monkeypatch, {"company_e1": {"status": "retrieved"}})
    report = asyncio.run(run_research("Investigate", runtime=_DatedHighConfidence()))
    state = report.claim_states["company_c1"]
    assert state.state == "model_reviewed_verified" and report.outcome == "supported"
    assert state.evidence_retrieval == {"company_e1": "retrieved"}
    assert any("not independently attested" in reason for reason in state.reasons)


def test_claim_state_failed_source_matches_existing_downgrade(monkeypatch):
    _patch_retrieval(monkeypatch, {"company_e1": {"status": "failed", "reason": "Source HTTP 403"}})
    report = asyncio.run(run_research("Investigate", runtime=FakeRuntime()))
    assert (report.outcome, report.confidence) == ("mixed", "low")  # unchanged behaviour
    state = report.claim_states["company_c1"]
    assert state.state == "downgraded_failed_source"
    assert state.evidence_retrieval == {"company_e1": "failed"}
    assert any("company_e1" in reason for reason in state.reasons)


def test_claim_state_no_record_is_unretrieved_not_failed(monkeypatch):
    _patch_retrieval(monkeypatch, {})
    runtime = _DatedHighConfidence()
    runtime.source_type = "news"
    report = asyncio.run(run_research("Investigate", runtime=runtime))
    state = report.claim_states["company_c1"]
    assert state.state == "downgraded_unretrieved_source"
    assert state.evidence_retrieval == {"company_e1": "no_record"}
    assert report.outcome == "supported"


def test_claim_state_tool_evidence_and_not_attempted(monkeypatch):
    _patch_retrieval(monkeypatch, {"company_e1": {"status": "not_attempted"}})
    tool = {**EVIDENCE, "id": "quant_e1", "url": "urn:tool:quant_internal:get_quote", "source_type": "market_data"}
    both = {**CLAIM, "evidence_ids": ["company_e1", "quant_e1"]}

    class WithTool(FakeRuntime):
        async def run(self, role, prompt):
            result = await super().run(role, prompt)
            if role == "company":
                result["evidence"] = [EVIDENCE, tool]
                result["claims"] = [both]
            if role == "synthesizer":
                result["claims"] = [both]
            return result
    report = asyncio.run(run_research("Investigate", runtime=WithTool()))
    assert report.claim_states["company_c1"].evidence_retrieval == {
        "company_e1": "not_attempted", "quant_e1": "tool_evidence"}


def test_claim_states_never_mark_unverified_claim_verified(monkeypatch):
    from quant_brain.core.research_workflow import ClaimState
    _patch_retrieval(monkeypatch, {})
    report = asyncio.run(run_research("Investigate", runtime=FakeRuntime()))
    payload = report.model_dump(mode="json")
    payload["verified_claim_ids"] = []
    payload["claim_states"]["company_c1"] = ClaimState(state="model_reviewed_verified").model_dump(mode="json")
    with pytest.raises(ValueError, match="verified"):
        type(report).model_validate(payload)
    payload["claim_states"] = {"ghost": {"state": "unverified"}}
    with pytest.raises(ValueError, match="unknown claim"):
        type(report).model_validate(payload)


def test_run_metadata_records_only_server_known_facts(monkeypatch):
    from quant_brain.core.research_tools import ALLOWED_TOOLS
    _patch_retrieval(monkeypatch, {})
    runtime = FakeRuntime()
    report = asyncio.run(run_research("Investigate", runtime=runtime, depth="quick"))
    meta = report.run_metadata
    assert meta["workflow"]["depth"] == "quick" and sorted(meta["workflow"]["roles"]) == sorted(runtime.roles)
    assert (meta["invocation_count"], meta["max_invocations"]) == (report.invocation_count, 10)
    assert meta["tool_allowlist_size"] == len(ALLOWED_TOOLS)
    assert meta["runtime"] == {"kind": "unknown", "model": None}
    assert meta["cost_usd"] is None and meta["cost_basis"] == "not_measured"
    assert "code_version" not in meta
    assert any("does not filter web pages" in line and "fact engine" in line for line in meta["not_checked"])
    assert report.as_of == report.created_at and report.as_of.tzinfo is not None


def test_run_metadata_reports_model_a_runtime_exposes():
    class CodexResearchRuntime(FakeRuntime):
        model = "gpt-test"
    report = asyncio.run(run_research("Investigate", runtime=CodexResearchRuntime()))
    assert report.run_metadata["runtime"] == {"kind": "codex", "model": "gpt-test"}


def test_report_stored_before_run_record_fields_still_parses(monkeypatch):
    from quant_brain.core.research_workflow import ResearchReport
    _patch_retrieval(monkeypatch, {})
    payload = asyncio.run(run_research("Investigate", runtime=FakeRuntime())).model_dump(mode="json")
    for key in ("as_of", "run_metadata", "claim_states"):
        del payload[key]
    old = ResearchReport.model_validate(payload)
    assert old.run_metadata == {} and old.claim_states == {}
    assert old.as_of == old.created_at
    with pytest.raises(ValueError):  # the strict model still refuses unknown fields
        ResearchReport.model_validate({**payload, "surprise": 1})
    naive = {**payload, "as_of": "2026-01-01T00:00:00"}
    with pytest.raises(ValueError, match="timezone-aware"):
        ResearchReport.model_validate(naive)


def test_model_facing_schema_has_no_server_computed_fields():
    from quant_brain.core.research_runtime import _strict_schema
    from quant_brain.core.research_workflow import ROLES, schema_for_role
    server_fields = {"as_of", "run_metadata", "claim_states", "state", "reasons", "evidence_retrieval"}
    for role in ROLES:
        schema = schema_for_role(role)
        assert set(schema["$defs"]["Claim"]["properties"]) == {"id", "text", "evidence_ids", "kind", "assumptions", "method"}
        assert set(schema["properties"]) == {
            "summary", "plan", "evidence", "claims", "assumptions", "warnings", "disagreements",
            "verified_claim_ids", "needs_correction", "outcome", "confidence"}
        strict = _strict_schema(schema)
        assert "ClaimState" not in strict["$defs"] and "ClaimState" not in str(strict)
        assert not server_fields & set(strict["properties"])
        assert strict["$defs"]["Claim"]["additionalProperties"] is False


# -- tool-failure state, tightened validation, runtime model name ---------------------------

class _ToolCalc(FakeRuntime):
    """A calculation claim citing only a quant tool URN; the runtime reports a failed MCP call."""
    TOOL = {**EVIDENCE, "id": "quant_e1", "url": "urn:tool:quant_internal:get_quote", "source_type": "market_data",
            "published_at": "2026-01-01T09:00:00Z"}
    CALC = {"id": "quant_c1", "text": "Quote was 100", "evidence_ids": ["quant_e1"], "kind": "calculation", "method": "m"}
    extra_evidence: list = []
    extra_cited: list = []

    def __init__(self, status="failed", has_error=True):
        super().__init__()
        self.executions = [{"role": "quant", "tool_events": [
            {"type": "mcpToolCall", "server": "quant_internal", "tool": "get_quote",
             "status": status, "has_error": has_error}]}]

    async def run(self, role, prompt):
        result = await super().run(role, prompt)
        claim = {**self.CALC, "evidence_ids": ["quant_e1", *self.extra_cited]}
        if role == "company":
            result["evidence"] = [self.TOOL, *self.extra_evidence]
            result["claims"] = [claim]
        if role == "auditor":
            result["verified_claim_ids"] = ["quant_c1"]
        if role == "synthesizer":
            result["claims"] = [claim]
        return result


def test_claim_citing_failed_tool_call_is_downgraded(monkeypatch):
    _patch_retrieval(monkeypatch, {})
    report = asyncio.run(run_research("Investigate", runtime=_ToolCalc()))
    assert report.execution_status == "partial_failure"
    state = report.claim_states["quant_c1"]
    assert state.state == "downgraded_tool_failure"
    assert state.evidence_retrieval == {"quant_e1": "tool_evidence"}
    assert any("get_quote" in reason for reason in state.reasons)


def test_claim_citing_completed_tool_call_stays_verified(monkeypatch):
    _patch_retrieval(monkeypatch, {})
    report = asyncio.run(run_research("Investigate", runtime=_ToolCalc("completed", False)))
    assert report.claim_states["quant_c1"].state == "model_reviewed_verified"


def test_claim_citing_failed_source_and_failed_tool_has_both_reasons(monkeypatch):
    _patch_retrieval(monkeypatch, {"company_e1": {"status": "failed", "reason": "Source HTTP 403"}})
    runtime = _ToolCalc()
    runtime.extra_evidence = [{**EVIDENCE, "published_at": "2026-01-01T09:00:00Z"}]
    runtime.extra_cited = ["company_e1"]
    report = asyncio.run(run_research("Investigate", runtime=runtime))
    state = report.claim_states["quant_c1"]
    assert state.state == "downgraded_failed_source"
    assert state.evidence_retrieval == {"quant_e1": "tool_evidence", "company_e1": "failed"}
    assert any("company_e1" in r for r in state.reasons) and any("get_quote" in r for r in state.reasons)


def _report_payload(monkeypatch):
    _patch_retrieval(monkeypatch, {"company_e1": {"status": "retrieved"}})
    report = asyncio.run(run_research("Investigate", runtime=_DatedHighConfidence()))
    assert report.claim_states["company_c1"].state == "model_reviewed_verified"
    return report.model_dump(mode="json")


def test_validator_rejects_verified_state_with_failed_retrieval(monkeypatch):
    from quant_brain.core.research_workflow import ResearchReport
    payload = _report_payload(monkeypatch)
    payload["claim_states"]["company_c1"]["evidence_retrieval"] = {"company_e1": "failed"}
    with pytest.raises(ValueError, match="failed evidence retrieval"):
        ResearchReport.model_validate(payload)


def test_validator_rejects_retrieval_keys_the_claim_does_not_cite(monkeypatch):
    from quant_brain.core.research_workflow import ResearchReport
    payload = _report_payload(monkeypatch)
    payload["claim_states"]["company_c1"]["evidence_retrieval"] = {"company_e1": "retrieved", "other": "retrieved"}
    with pytest.raises(ValueError, match="does not cite"):
        ResearchReport.model_validate(payload)


def test_validator_requires_claim_states_to_cover_every_claim_when_present(monkeypatch):
    from quant_brain.core.research_workflow import ResearchReport
    payload = _report_payload(monkeypatch)
    extra = {**CLAIM, "id": "company_c9"}
    payload["claims"].append(extra)
    with pytest.raises(ValueError, match="cover every claim"):
        ResearchReport.model_validate(payload)
    payload["claim_states"] = {}  # absent/empty stays valid (reports stored before claim states)
    assert ResearchReport.model_validate(payload).claim_states == {}


def test_validator_allows_as_of_before_created_at(monkeypatch):
    from quant_brain.core.research_workflow import ResearchReport
    payload = _report_payload(monkeypatch)
    payload["as_of"] = "2020-01-01T00:00:00+00:00"
    assert ResearchReport.model_validate(payload).as_of.year == 2020


@pytest.mark.parametrize("model,expected", [
    ("gpt-5.1-codex:high", "gpt-5.1-codex:high"), ("org/model@v1+x_2", "org/model@v1+x_2"), ("model;rm", None), ("has space", None),
    ("line\nbreak", None), ("x" * 100, "x" * 100), ("x" * 101, None), ("", None), (7, None), (None, None)])
def test_runtime_model_name_is_capped_and_restricted(model, expected):
    from quant_brain.core.research_workflow import _runtime_info

    class ScriptedRuntime:
        pass
    runtime = ScriptedRuntime()
    runtime.model = model
    assert _runtime_info(runtime) == {"kind": "scripted", "model": expected}


def test_real_codex_runtime_maps_to_codex_kind_and_model(monkeypatch, tmp_path):
    from quant_brain.core.research_runtime import CodexResearchRuntime
    from quant_brain.core.research_workflow import _runtime_info
    monkeypatch.setenv("QUANT_CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.setenv("QUANT_INTERNAL_TOKEN", "test-only-placeholder")
    monkeypatch.setenv("QUANT_CODEX_MODEL", "gpt-test-1")
    runtime = CodexResearchRuntime(sdk_factory=lambda config: None)
    assert _runtime_info(runtime) == {"kind": "codex", "model": "gpt-test-1"}
    monkeypatch.delenv("QUANT_CODEX_MODEL")
    assert _runtime_info(CodexResearchRuntime(sdk_factory=lambda config: None)) == {"kind": "codex", "model": None}
