"""Neutral persisted report schemas, including historical model-review provenance.

Legacy defaults exist only to deserialize reports written before market metadata
was explicit. Deterministic producers must provide their market, currency,
timezone and verification basis explicitly.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator

# Historical evidence identifiers are a persisted-data contract, not an active
# execution allowlist. Keep these names stable when public tools change.
HISTORICAL_TOOL_NAMES = (
    "inspect_filing",
    "get_quote", "get_company_profile", "get_news", "build_trade_plan", "scan_watchlist",
    "analyze_momentum", "analyze_technical_levels", "analyze_trend", "analyze_volatility",
    "analyze_volume", "analyze_statistics", "generate_optimized_verdict",
    "backtest_macd_momentum", "backtest_macd_trend_follower", "backtest_mean_reversion_rsi_bb",
    "backtest_rsi_mean_reversion", "backtest_sma_crossover", "backtest_trend_crossover",
    "backtest_volatility_breakout", "find_sector_stock_pipeline_tool", "analyze_sector_intelligence_tool",
)
ToolEvidenceURI = Literal[tuple(f"urn:tool:quant_internal:{name}" for name in HISTORICAL_TOOL_NAMES)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Evidence(StrictModel):
    id: str = Field(min_length=1, max_length=100)
    url: HttpUrl | ToolEvidenceURI
    title: str = Field(min_length=1)
    published_at: datetime | None = None
    retrieved_at: datetime
    source_type: Literal["filing", "company", "market_data", "news", "official", "other"]
    excerpt: str = Field(min_length=1)


class Claim(StrictModel):
    id: str = Field(min_length=1, max_length=100)
    text: str = Field(min_length=1)
    evidence_ids: list[str] = Field(min_length=1)
    kind: Literal["fact", "calculation", "interpretation"]
    assumptions: list[str] = Field(default_factory=list)
    method: str | None = None

    @model_validator(mode="after")
    def calculation_method(self):
        if self.kind == "calculation" and not self.method:
            raise ValueError("Calculation claims require a reproducible method")
        return self


class Findings(StrictModel):
    summary: str
    plan: list[str] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    claims: list[Claim] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    disagreements: list[str] = Field(default_factory=list)
    verified_claim_ids: list[str] = Field(default_factory=list)
    needs_correction: bool = False
    outcome: Literal["supported", "mixed", "insufficient_evidence"] = "insufficient_evidence"
    confidence: Literal["low", "moderate", "high"] = "low"


MAX_INVOCATIONS = 10

ClaimStateName = Literal["model_reviewed_verified", "unverified", "downgraded_failed_source",
                         "downgraded_tool_failure", "downgraded_unretrieved_source", "withheld", "source_extracted", "source_extracted_calculated"]
RetrievalState = Literal["retrieved", "failed", "not_attempted", "no_record", "tool_evidence"]




class ClaimState(StrictModel):
    """Server-computed standing of one report claim. Never emitted by, or sent to, the model."""
    state: ClaimStateName
    reasons: list[str] = Field(default_factory=list)
    evidence_retrieval: dict[str, RetrievalState] = Field(default_factory=dict)


class ResearchReport(StrictModel):
    question: str
    tickers: list[str]
    market: Literal["NSE", "IN", "US", "MIXED"] = "NSE"
    currency: Literal["INR", "USD", "MIXED", "UNKNOWN"] = "INR"
    market_timezone: Literal["Asia/Kolkata", "America/New_York", "UTC"] = "Asia/Kolkata"
    created_at: datetime
    depth: Literal["quick", "standard", "deep"]
    summary: str
    outcome: Literal["supported", "mixed", "insufficient_evidence"]
    confidence: Literal["low", "moderate", "high"]
    claims: list[Claim]
    evidence: list[Evidence]
    verified_claim_ids: list[str]
    verification_basis: Literal["model_review", "deterministic_extraction"] = "model_review"
    execution_trace: list[dict] = Field(default_factory=list)
    execution_status: Literal["observed_calls_passed", "partial_failure", "not_observed"] = "not_observed"
    source_retrievals: dict[str, dict] = Field(default_factory=dict)
    assumptions: list[str]
    warnings: list[str]
    disagreements: list[str]
    agent_findings: dict[str, Findings]
    invocation_count: int = Field(le=MAX_INVOCATIONS)
    # Server-computed, optional so reports stored before these fields existed still validate.
    # None means unknown; as_of defaults to created_at (see report_provenance).
    as_of: datetime | None = None
    run_metadata: dict = Field(default_factory=dict)
    claim_states: dict[str, ClaimState] = Field(default_factory=dict)

    @model_validator(mode="after")
    def report_provenance(self):
        if self.as_of is None:
            created = self.created_at
            self.as_of = created if created.tzinfo is not None else created.replace(tzinfo=timezone.utc)
        elif self.as_of.tzinfo is None:
            raise ValueError("as_of must be timezone-aware")
        if self.claim_states:  # empty/absent stays valid for reports stored before claim states existed
            claims_by_id = {c.id: c for c in self.claims}
            if set(self.claim_states) - claims_by_id.keys():
                raise ValueError("Claim state for unknown claim")
            if set(claims_by_id) - set(self.claim_states):
                raise ValueError("claim_states must cover every claim in the report")
            verified = set(self.verified_claim_ids)
            for cid, state in self.claim_states.items():
                if set(state.evidence_retrieval) - set(claims_by_id[cid].evidence_ids):
                    raise ValueError("Claim state evidence_retrieval cites evidence the claim does not cite")
                if state.state == "model_reviewed_verified":
                    if cid not in verified:
                        raise ValueError("A claim outside verified_claim_ids cannot be model_reviewed_verified")
                    if "failed" in state.evidence_retrieval.values():
                        raise ValueError("A claim with failed evidence retrieval cannot be model_reviewed_verified")
        return self

    @model_validator(mode="after")
    def references(self):
        evidence_ids = {e.id for e in self.evidence}
        claim_ids = {c.id for c in self.claims}
        if len(evidence_ids) != len(self.evidence) or len(claim_ids) != len(self.claims):
            raise ValueError("Duplicate evidence or claim IDs")
        if any(set(c.evidence_ids) - evidence_ids for c in self.claims):
            raise ValueError("Unknown evidence citation")
        if set(self.verified_claim_ids) - claim_ids:
            raise ValueError("Unknown verified claim")
        return self


