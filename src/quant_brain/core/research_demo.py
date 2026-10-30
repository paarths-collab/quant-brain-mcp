"""Invented, reproducible company research data; never a live-data fallback."""
from __future__ import annotations

import calendar
from datetime import date

from quant_brain.core.fact_store import FactStore
from quant_brain.core.research_analytics import ResearchAnalytics
from quant_brain.core.thesis_service import ThesisService


def load_research_demo(path, owner="local-research"):
    store = FactStore(path)
    pending_facts, snapshots = [], {}
    entities = ["DEMO:ALPHA", "DEMO:BETA"]
    for index, entity in enumerate(entities):
        for year in (2024, 2025):
            totals = {m: 0 for m in ("revenue", "net_income", "operating_income", "operating_cash_flow", "free_cash_flow")}
            for quarter in range(1, 5):
                start = date(year, 3 * quarter - 2, 1)
                month = 3 * quarter
                end = date(year, month, calendar.monthrange(year, month)[1])
                revenue = 90 + 5 * quarter + (10 if year == 2025 else 0) - index * 10
                numbers = {"revenue": revenue, "net_income": 18 + quarter - index * 2,
                           "operating_income": 25 + quarter, "operating_cash_flow": 24 + quarter,
                           "free_cash_flow": 20 + quarter}
                available = date(year + 1, 2, 1) if quarter == 4 else date(year, month + 1, 25)
                sid = f"synthetic-{index}-{year}-Q{quarter}"
                snapshot = {"id": sid, "provider": "synthetic_example", "retrieved_at": available.isoformat() + "T00:00:00Z",
                            "published_at": available.isoformat() + "T00:00:00Z"}
                for metric, value in numbers.items():
                    totals[metric] += value
                    fact = {"id": f"{sid}-{metric}", "entity_id": entity, "metric": metric,
                            "metric_definition": "synthetic FCFF" if metric == "free_cash_flow" else f"synthetic {metric}",
                            "value": str(value), "scale": "million", "kind": "monetary", "currency": "USD",
                            "raw_value": str(value), "raw_unit": "synthetic USD million", "period_start": start.isoformat(),
                            "period_end": end.isoformat(), "basis": "consolidated", "fiscal_convention": "calendar_annual",
                            "available_at": snapshot["published_at"], "source_id": sid,
                            "source_locator": f"Invented quarterly example, {metric}; not a real disclosure"}
                    pending_facts.append(fact)
                    snapshots[snapshot['id']] = snapshot
            sid = f"synthetic-{index}-{year}-annual"
            snapshot = {"id": sid, "provider": "synthetic_example", "retrieved_at": f"{year+1}-02-01T00:00:00Z",
                        "published_at": f"{year+1}-02-01T00:00:00Z"}
            for metric, value in totals.items():
                pending_facts.append({"id": f"{sid}-{metric}", "entity_id": entity, "metric": metric,
                    "metric_definition": "synthetic FCFF" if metric == "free_cash_flow" else f"synthetic {metric}",
                    "value": str(value), "scale": "million", "kind": "monetary", "currency": "USD",
                    "raw_value": str(value), "raw_unit": "synthetic USD million", "period_start": f"{year}-01-01",
                    "period_end": f"{year}-12-31", "basis": "consolidated", "fiscal_convention": "calendar_annual",
                    "available_at": snapshot["published_at"], "source_id": sid,
                    "source_locator": f"Invented annual example, {metric}; not a real disclosure"})
                snapshots[snapshot['id']] = snapshot
    store.add_batch(owner, snapshots=list(snapshots.values()), facts=pending_facts)
    service = ThesisService(path)
    existing = [t for t in service.list_theses(owner, 100)["theses"]
                if t["entity_id"] == entities[0] and t["title"] == "Synthetic revenue thesis"]
    if existing:
        tid = existing[0]["id"]
    else:
        result = service.create_thesis(owner, entities[0], "Synthetic revenue thesis",
            "Illustrative revenue expansion; not an investment opinion", [{"id": "growth", "label": "Revenue change at least 5%",
              "baseline_fact_id": "synthetic-0-2024-annual-revenue", "measure": "pct_change", "operator": "gte", "threshold": "5"}],
            "2025-03-01T00:00:00Z")
        tid = result["thesis"]["id"]
        service.evaluate_thesis(owner, tid, [{"assumption_id": "growth", "fact_id": "synthetic-0-2025-annual-revenue"}], "2026-03-01T00:00:00Z")
    ResearchAnalytics(path).record_guidance(owner, entities[0], "revenue", "2025-01-01", "2025-12-31", "440", "500",
        "monetary", "million", "USD", "consolidated", {"snapshot": {"id": "synthetic-guidance", "provider": "synthetic_example",
        "retrieved_at": "2025-01-05T00:00:00Z", "published_at": "2025-01-05T00:00:00Z"},
        "locator": "Invented guidance example, not a management statement"},
        "Illustrative annual revenue range of USD 440–500 million", "2025-01-06T00:00:00Z")
    return {"entity_ids": entities, "thesis_id": tid, "as_of": "2026-06-01T00:00:00Z", "synthetic": True}
