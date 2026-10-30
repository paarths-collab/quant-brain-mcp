"""Service layer over the fact contract: record, fetch, calculate and expose run evidence.

Contract violations raise typed FactContractError (the MCP layer wraps them later).
Malformed input (an invalid fact dict, a conflicting re-record, a bound exceeded) raises
ValueError. Nothing is ever stored or fabricated when a provider fails or answers empty.
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Context, Decimal
from typing import Any

from quant_brain.core import fact_engine
from quant_brain.core.fact_provider import FactProvider, FactProviderCache, FactRequest, fetch_with_cache
from quant_brain.core.fact_store import FactStore
from quant_brain.core.financial_facts import (
    ConversionPolicy,
    FinancialFact,
    InsufficientEvidence,
    NotAvailableAsOf,
    ProviderUnavailable,
    SourceSnapshot,
)


def _decimal_str(value: Decimal) -> str:
    return "0" if value == 0 else format(value.normalize(Context(prec=50)), "f")


def _clean_id(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("fact id must be a non-empty string")
    return value.strip()


def _placeholder(fact_id: str) -> FinancialFact:
    """A missing-by-definition fact so unknown ids count against coverage instead of vanishing."""
    return FinancialFact(
        id=fact_id, entity_id="unknown", metric="unknown", value=None, missing_reason="not found",
        scale="ones", kind="count", raw_value="", raw_unit="n/a",
        period_start=date(1970, 1, 1), period_end=date(1970, 1, 1), basis="unspecified",
        source_id="none", source_locator="none",
    )


class FactService:
    def __init__(self, store: FactStore | None = None, provider: FactProvider | None = None,
                 cache: FactProviderCache | None = None, research_store=None):
        self.store = store or FactStore()
        self.provider = provider
        self.cache = cache or (FactProviderCache() if provider is not None else None)
        self._research_store = research_store

    @property
    def research_store(self):
        if self._research_store is None:
            from quant_brain.core.research_store import ResearchStore
            self._research_store = ResearchStore()
        return self._research_store

    # -- facts ------------------------------------------------------------------------

    def record_fact(self, owner: str, fact: dict | FinancialFact,
                    snapshot: dict | SourceSnapshot | None = None, job_id: str | None = None) -> FinancialFact:
        """Validate and store a fact. Its source snapshot must be supplied or already stored.

        A fact without provenance is not accepted: a missing snapshot raises
        InsufficientEvidence. The extraction_status is kept as given (default unverified).
        """
        fact = fact if isinstance(fact, FinancialFact) else FinancialFact.model_validate(fact)
        if snapshot is not None:
            snapshot = snapshot if isinstance(snapshot, SourceSnapshot) else SourceSnapshot.model_validate(snapshot)
            if snapshot.id != fact.source_id:
                raise ValueError(f"snapshot {snapshot.id!r} is not the source {fact.source_id!r} cited by fact {fact.id!r}")
            self.store.add_snapshot(owner, snapshot, job_id)
        elif self.store.get_snapshot(owner, fact.source_id) is None:
            raise InsufficientEvidence(
                f"source snapshot {fact.source_id!r} not found; supply it with the fact",
                {"fact_ids": [fact.id], "source_id": fact.source_id},
            )
        self.store.add_fact(owner, fact, job_id)
        return fact

    def _fact_view(self, owner: str, fact: FinancialFact) -> dict[str, Any]:
        snapshot = self.store.get_snapshot(owner, fact.source_id)
        return {
            "fact": fact.model_dump(mode="json"),
            "snapshot": None if snapshot is None else snapshot.model_dump(mode="json"),
            "normalized_value": None if fact.value is None else _decimal_str(fact_engine.normalize(fact)),
            "missing_reason": fact.missing_reason,
        }

    def get_fact(self, owner: str, fact_id: str) -> dict[str, Any]:
        return self._fact_view(owner, self._load(owner, [fact_id])[0])

    def _load(self, owner: str, fact_ids: list[str]) -> list[FinancialFact]:
        facts, unknown = [], []
        for fact_id in map(_clean_id, fact_ids):
            fact = self.store.get_fact(owner, fact_id)
            if fact is None:
                unknown.append(fact_id)
            else:
                facts.append(fact)
        if unknown:
            raise InsufficientEvidence("fact not found", {"fact_ids": unknown})
        return facts

    def fetch_fact(self, owner: str, request: FactRequest, job_id: str | None = None) -> list[FinancialFact]:
        """Fetch through provider + cache and store what was found (one fact per matching period).

        Confirmed empty -> InsufficientEvidence("provider confirmed no data"); provider failure
        -> the typed Provider* error re-raised. Nothing is stored in either case.
        """
        if self.provider is None or self.cache is None:
            raise ProviderUnavailable("no fact provider configured")
        result = fetch_with_cache(self.provider, self.cache, request)
        if result.is_empty:
            raise InsufficientEvidence(
                "provider confirmed no data",
                {"reason": result.empty_reason, "entity_id": request.entity_id, "metric": request.metric},
            )
        facts = list(result.facts)
        if request.as_of is not None:
            # A fact not provably public by as_of must not be stored under this request.
            unknown = [f.id for f in facts if f.available_at is None]
            late = [f.id for f in facts if f.available_at is not None and f.available_at > request.as_of]
            if unknown or late:
                facts = [f for f in facts if f.id not in unknown and f.id not in late]
                if not facts:
                    raise NotAvailableAsOf(
                        "no returned fact can be shown to be publicly available as of the requested time",
                        {"as_of": request.as_of, "fact_ids": unknown + late,
                         "available_at_unknown": unknown, "available_after_as_of": late},
                    )
        cited = {fact.source_id for fact in facts}
        snapshots = [snapshot for snapshot in result.snapshots if snapshot.id in cited]
        # One transaction: either every snapshot, fact and job link is stored, or none is.
        self.store.add_batch(owner, snapshots, facts, job_id)
        return facts

    # -- calculations -----------------------------------------------------------------

    @staticmethod
    def _policy(policy: ConversionPolicy | dict | None) -> ConversionPolicy | None:
        if policy is None or isinstance(policy, ConversionPolicy):
            return policy
        return ConversionPolicy.model_validate(policy)

    def _link_inputs(self, owner: str, job_id: str | None, facts: list[FinancialFact]) -> None:
        """A saved calculation brings its input facts and their sources into the job's evidence."""
        if job_id is not None:
            self.store.link(owner, job_id, facts=[f.id for f in facts], snapshots=[f.source_id for f in facts
                            if self.store.get_snapshot(owner, f.source_id) is not None])

    def calculate_metric(self, owner: str, operation: str, fact_ids: list[str], *,
                         as_of: datetime | None = None, policy: ConversionPolicy | dict | None = None,
                         job_id: str | None = None, save: bool = True) -> dict[str, Any]:
        facts = self._load(owner, list(fact_ids))
        calculation = fact_engine.calculate(operation, facts, as_of=as_of, policy=self._policy(policy))
        if save:
            self.store.save_calculation(owner, calculation, job_id)
            self._link_inputs(owner, job_id, facts)
        return calculation.model_dump(mode="json")

    def compare_periods(self, owner: str, old_fact_id: str, new_fact_id: str, *,
                        as_of: datetime | None = None, policy: ConversionPolicy | dict | None = None,
                        job_id: str | None = None, save: bool = True) -> dict[str, Any]:
        old, new = self._load(owner, [old_fact_id, new_fact_id])
        results = fact_engine.compare_periods(old, new, as_of=as_of, policy=self._policy(policy))
        if save:
            for calculation in results.values():
                self.store.save_calculation(owner, calculation, job_id)
            self._link_inputs(owner, job_id, [old, new])
        return {name: calculation.model_dump(mode="json") for name, calculation in results.items()}

    def coverage(self, owner: str, fact_ids: list[str]) -> dict[str, Any]:
        """Coverage over the ids given (duplicates counted once); unknown ids are missing, "not found"."""
        facts = []
        for fact_id in dict.fromkeys(map(_clean_id, fact_ids)):
            fact = self.store.get_fact(owner, fact_id)
            facts.append(fact if fact is not None else _placeholder(fact_id))
        return fact_engine.fact_coverage(facts)

    # -- run evidence -----------------------------------------------------------------

    def get_run_evidence(self, owner: str, job_id: str) -> dict[str, Any]:
        """Evidence behind one research job. Report-derived sections are None until a report exists."""
        if job_id.startswith("filing-"):
            from quant_brain.core.filing_service import FilingRunStore
            job = FilingRunStore(self.store.path).get_run(owner, job_id)
        else:
            job = self.research_store.get(owner, job_id)
        if job is None:  # identical for unknown ids and other owners' jobs
            raise InsufficientEvidence("research job not found")
        facts = self.store.list_facts(owner, job_id=job_id)
        calculations = self.store.list_calculations(owner, job_id=job_id)
        out: dict[str, Any] = {
            "job_id": job_id, "status": job["status"], "stage": job["stage"],
            "question": job["question"], "tickers": job["tickers"],
            "report_available": False,
            "evidence": None, "source_retrievals": None, "retrieval_counts": None, "claims": None,
            "verified_claim_ids": None, "verification_basis": None, "execution_trace": None,
            "warnings": None, "as_of": None, "run_metadata": None, "claim_states": None,
            "facts": [self._fact_view(owner, fact) for fact in facts],
            "calculations": [calculation.model_dump(mode="json") for calculation in calculations],
            "fact_coverage": fact_engine.fact_coverage(facts),
        }
        if job["status"] == "completed" and job["report"] is not None:
            from quant_brain.core.research_evaluation import evaluate_report
            from quant_brain.core.research_workflow import ResearchReport

            try:
                report = ResearchReport.model_validate(job["report"])
                data = report.model_dump(mode="json")
                retrieval_counts = evaluate_report(report)["automatic"]["source_retrieval_counts"]
            except ValueError as exc:  # pydantic.ValidationError is a ValueError
                raise InsufficientEvidence("stored report is invalid", {"error": str(exc)[:500]}) from exc
            out.update(
                report_available=True,
                evidence=[
                    {key: item[key] for key in ("id", "title", "url", "source_type", "published_at", "retrieved_at")}
                    for item in data["evidence"]
                ],
                source_retrievals=data["source_retrievals"],
                retrieval_counts=retrieval_counts,
                claims=[
                    {key: claim[key] for key in ("id", "text", "kind", "evidence_ids", "method", "assumptions")}
                    for claim in data["claims"]
                ],
                verified_claim_ids=data["verified_claim_ids"],
                verification_basis=data["verification_basis"],
                execution_trace=data["execution_trace"],
                warnings=data["warnings"],
                as_of=data["as_of"],
                run_metadata=data["run_metadata"],
                claim_states=data["claim_states"],
            )
        return out
