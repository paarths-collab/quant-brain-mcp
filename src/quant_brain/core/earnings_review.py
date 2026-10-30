"""Source-bound annual earnings checklist for non-financial equity research.

Rules describe observed figures, not fraud, trade direction, suitability or returns.
The sector profile is explicitly asserted by the caller, never inferred from a name.
"""
from datetime import datetime, timezone
from decimal import Decimal

from quant_brain.core.financial_facts import InsufficientEvidence, NotAvailableAsOf
from quant_brain.core.filing_parser import timestamp
from quant_brain.core.company_financials import period_class

RULE_VERSION = "annual_earnings_review_v1"


def review_document_earnings(document: dict, company_type: str, as_of: str | None = None) -> dict:
    from quant_brain.core.filing_service import Document, inspect_filings, load_document
    if company_type not in {"non_financial", "financial"}:
        raise ValueError("Choose company_type non_financial or financial explicitly")
    if company_type == "financial":
        raise InsufficientEvidence("This cash-conversion checklist is for non-financial companies; banks, lenders and insurers require a sector-specific review")
    boundary = timestamp(as_of) or datetime.now(timezone.utc)
    parsed = load_document(Document.model_validate(document))
    facts = [f for f in parsed.facts if f.available_at is not None and f.available_at <= boundary
             and f.period_end <= boundary.date() and f.value is not None and f.period_type == "duration" and period_class(f) == "annual"]
    if not facts:
        raise NotAvailableAsOf("No reported annual figures are established as available by the requested cutoff")
    metrics = {f.metric for f in facts}
    profit = "net_income" if "net_income" in metrics else "profit_after_tax"
    primary = ["revenue", profit, "operating_cash_flow"]
    present = [m for m in primary if m in metrics]
    if not present:
        raise InsufficientEvidence("No supported revenue, reported profit or operating cash-flow figures are available")
    period_sets = [{f.period_end for f in facts if f.metric == m} for m in present]
    periods = sorted(set.intersection(*period_sets))[-2:]
    if not periods:
        raise InsufficientEvidence("Reported metrics have no common annual statement end; select comparable statements")
    requests, checks = [], []
    def selector(metric, end):
        starts = {f.period_start for f in facts if f.metric == metric and f.period_end == end}
        if len(starts) != 1:
            raise InsufficientEvidence("Annual statement start is ambiguous for the selected metric and end date")
        return {"document": 0, "metric": metric, "period_end": end.isoformat(), "period_start": next(iter(starts)).isoformat()}
    def add(label, operation, inputs):
        checks.append({"check": label, "answer_index": len(requests)})
        requests.append({"operation": operation, "inputs": inputs})
    for metric in primary:
        if metric not in present:
            continue
        if len(periods) == 2:
            add(metric + "_change", "compare_periods", [selector(metric, end) for end in periods])
        else:
            add(metric + "_lookup", "lookup", [selector(metric, periods[-1])])
    if profit in present and "operating_cash_flow" in present:
        for end in periods:
            add("cash_conversion_" + end.isoformat(), "ratio",
                [selector("operating_cash_flow", end), selector(profit, end)])
    if profit in present and "revenue" in present:
        for end in periods:
            add("net_margin_" + end.isoformat(), "ratio", [selector(profit, end), selector("revenue", end)])
    result = inspect_filings([document], requests, as_of=boundary.isoformat(),
                             question="Review reported annual earnings and cash conversion", _loaded=[parsed])
    by_id = {c["id"]: c for c in result["calculations"]}
    by_check = {}
    for check in checks:
        answer = result["answers"][check["answer_index"]]
        if answer["status"] == "computed":
            by_check[check["check"]] = [by_id[c] for c in answer.get("calculation_ids", [])]
    def calculation(label, operation):
        return next((c for c in by_check.get(label, []) if c["operation"] == operation), None)
    flags = []
    def flag(code, text, calculations):
        calculations = [c for c in calculations if c]
        flags.append({"code": code, "message": text, "calculation_ids": [c["id"] for c in calculations],
                      "fact_ids": sorted({i["fact_id"] for c in calculations for i in c["inputs"]}),
                      "interpretation": "Observed statement relationship requiring review; no business cause or trading outcome is established"})
    profit_change = calculation(profit + "_change", "pct_change")
    cash_change = calculation("operating_cash_flow_change", "pct_change")
    if profit_change and cash_change and all(Decimal(i["normalized_value"]) > 0 for i in profit_change["inputs"]):
        if Decimal(profit_change["value"]) > 0 and Decimal(cash_change["value"]) < 0:
            flag("profit_up_cash_flow_down", "Reported profit rose while operating cash flow fell over the same annual periods", [profit_change, cash_change])
    ratios = [calculation("cash_conversion_" + end.isoformat(), "ratio") for end in periods]
    latest_ratio = ratios[-1] if ratios else None
    if latest_ratio:
        current_profit = Decimal(latest_ratio["inputs"][1]["normalized_value"])
        current_cash = Decimal(latest_ratio["inputs"][0]["normalized_value"])
        if current_profit > 0 and Decimal(latest_ratio["value"]) < 1:
            flag("cash_below_reported_profit", "Operating cash flow was below positive reported profit in the latest supplied annual period", [latest_ratio])
        if current_profit < 0:
            flag("loss_period_ratio_not_interpreted", "Reported profit was negative; the cash/profit ratio is not interpreted as earnings quality", [latest_ratio])
        if current_cash < 0:
            flag("negative_operating_cash_flow", "Operating cash flow was negative in the latest supplied annual period", [latest_ratio])
    if len(ratios) == 2 and all(ratios) and all(Decimal(r["inputs"][1]["normalized_value"]) > 0 for r in ratios):
        if Decimal(ratios[1]["value"]) < Decimal(ratios[0]["value"]):
            flag("cash_conversion_declined", "Operating cash flow divided by reported profit declined between the supplied annual periods", ratios)
    revenue_change = calculation("revenue_change", "pct_change")
    if revenue_change and Decimal(revenue_change["value"]) < 0:
        flag("reported_revenue_declined", "Reported revenue declined between the supplied annual periods", [revenue_change])
    missing = [m for m in primary if m not in present]
    complete = not missing and len(periods) == 2 and all(a["status"] == "computed" for a in result["answers"])
    review = {"rule_version": RULE_VERSION, "use_case": "Annual earnings evidence review for non-financial equity swing/position research",
              "company_type": company_type, "profile_provenance": "Caller assertion; industry classification was not independently verified",
              "coverage_status": "complete" if complete else "partial", "missing_metrics": missing,
              "profit_metric": profit, "period_ends": [p.isoformat() for p in periods], "checks": checks, "flags": flags,
              "statement_age_days": (boundary.date() - periods[-1]).days,
              "limitations": ["Annual supplied filings only; recent quarters, news, consensus expectations and market prices are not checked",
                              "No flags does not establish a safe trade or complete financial health",
                              "Cash conversion is sector- and business-dependent; these observations do not establish fraud or causation",
                              "Source extraction and caller-supplied Indian publication times remain unverified"]}
    result["report"]["run_metadata"]["earnings_review"] = review
    result["report"]["warnings"].extend(review["limitations"])
    result["report"]["summary"] += f" Annual earnings review: {review['coverage_status']} coverage; {len(flags)} observed review flags."
    if not complete:
        result["report"]["outcome"] = "mixed" if any(a["status"] == "computed" for a in result["answers"]) else "insufficient_evidence"
    result["earnings_review"] = review
    return result
