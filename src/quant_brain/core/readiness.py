"""Task-specific financial readiness using the same typed engines as the tools."""
from __future__ import annotations

from datetime import date

from quant_brain.core.company_financials import CompanyFinancials, period_class
from quant_brain.core.fact_engine import calculate
from quant_brain.core.financial_facts import FactContractError, FinancialFact
from quant_brain.core.research_analytics import ResearchAnalytics, cutoff


def task_readiness(path, owner, entity_id, operation, metrics, as_of, period="annual", basis="consolidated", currency=None):
    if operation not in {"company_review", "peer_comparison", "earnings_changes"}:
        raise ValueError("Readiness supports company_review, peer_comparison or earnings_changes")
    if not isinstance(metrics, list) or not 1 <= len(metrics) <= 20 or any(
        not isinstance(m, str) or not m.strip() or len(m) > 80 for m in metrics
    ) or len(set(metrics)) != len(metrics):
        raise ValueError("Supply 1–20 distinct requested metrics")
    if period not in {"annual", "quarterly", "ttm", "instant"}:
        raise ValueError("Unsupported reporting period")
    when = cutoff(as_of)
    financials, analytics = CompanyFinancials(path), ResearchAnalytics(path)
    usable, missing = [], []
    for metric in metrics:
        try:
            if operation in {"company_review", "earnings_changes"}:
                if period not in {"annual", "quarterly"}:
                    raise ValueError("Company performance changes require annual or quarterly duration facts")
                current = financials.select(owner, entity_id, metric, as_of, period, basis, currency)
                new = FinancialFact.model_validate(current["fact"])
                # Select prior-year dates from the engine's reported/derived rows;
                # this includes quarterly values derived from compatible YTD facts.
                history = financials.get_company_financials(owner, entity_id, as_of, basis, currency, metric=metric)["rows"]
                candidates = {row["fact"]["period_end"] for row in history
                              if row["fact"]["metric"] == metric
                              and period_class(FinancialFact.model_validate(row["fact"])) == period
                              and 350 <= (new.period_end - date.fromisoformat(row["fact"]["period_end"])).days <= 380}
                if len(candidates) != 1:
                    raise ValueError("Prior-year comparable period is missing or ambiguous")
                previous = financials.select(owner, entity_id, metric, as_of, period, basis, currency,
                                             period_end=next(iter(candidates)))
                old = FinancialFact.model_validate(previous["fact"])
                if not new.period_start or not old.period_start or abs(
                    (new.period_start - old.period_start).days - (new.period_end - old.period_end).days
                ) > 7:
                    raise ValueError("Prior-year reporting durations differ")
                calculation = calculate("pct_change", [old, new], as_of=when).model_dump(mode="json")
                usable.append({"metric": metric, "current": current, "previous": previous,
                               "comparison": "year_over_year", "calculation": calculation})
            else:
                usable.append({"metric": metric, **analytics._metric(owner, entity_id, metric, as_of, period, basis, currency)})
        except (ValueError, FactContractError) as exc:
            missing.append({"metric": metric, "code": getattr(exc, "code", "insufficient_evidence"),
                            "message": getattr(exc, "message", str(exc))})
    return {"schema_version": "1.0", "entity_id": entity_id, "operation": operation,
            "scope": {"metrics": metrics, "as_of": as_of, "period": period, "basis": basis, "currency": currency},
            "ready": not missing, "usable": usable, "missing": missing,
            "coverage": "stored eligible facts only; readiness does not attest source completeness",
            "next_actions": ([{"tool": "get_filing_source_status", "entity_id": entity_id},
                              {"tool": "record_fact", "reason": "Supply reviewed sourced facts for the identified gaps"}]
                             if missing else [])}
