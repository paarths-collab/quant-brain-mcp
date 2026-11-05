"""Technical-indicator rules and saved workflows (synthetic prices and pages, no network)."""
import numpy as np
import pandas as pd
import pytest

from quant_brain.core.market_identity import ListingStore
from quant_brain.core.rule_sets import RuleSets
from quant_brain.core.technical_rules import INDICATORS, compute, normalize_params
from quant_brain.core.workflows import Workflows
from tests.test_rule_sets import AS_OF, GROWTH, PROFIT, accept, db  # noqa: F401  (fixture)


def prices(drift=0.001, periods=600, end="2026-10-30", vol=0.003):
    idx = pd.bdate_range(end=end, periods=periods)
    rng = np.random.default_rng(7)
    close = pd.Series(100 * np.exp(np.cumsum(rng.normal(drift, vol, periods))), index=idx)
    return pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close, "Volume": 1e6})


def register(path, yahoo="SYNTH.NS"):
    listing = {"exchange": "NSE", "symbol": "SYNTH", "entity_id": "IN:SYNTH", "security_type": "EQUITY",
               "name": "Synthetic Industries Limited", "currency": "INR"}
    store = ListingStore(path)
    item = store.register_local("alice", [listing])
    if yahoo:
        saved = store.search("alice", "NSE", "IN:SYNTH")["listings"][0]
        store.put("alice", {**saved, "provider_symbols": {"yahoo": yahoo}})
    return item


ABOVE_200 = {"id": "uptrend", "label": "Price above 200-day average", "indicator": "price_vs_sma",
             "params": {"length": 200}, "operator": "gte", "threshold": "0"}
NOT_OVERBOUGHT = {"id": "rsi", "indicator": "rsi", "operator": "lte", "threshold": "70", "tier": "nice"}


# ----------------------------- technical rules -----------------------------

def test_indicator_parameters_are_validated():
    assert normalize_params("rsi", None) == {"length": 14}
    for name, params, message in [("rsi", {"length": 1}, "from 2"), ("macd_histogram", {"fast": 30, "slow": 26}, "shorter"),
                                  ("price_vs_sma", {"window": 5}, "accepts only"), ("stochastic", None, "unsupported")]:
        with pytest.raises(ValueError, match=message):
            normalize_params(name, params)


def test_every_indicator_computes_a_finite_value():
    frame = prices(vol=0.01)
    for name in INDICATORS:
        assert np.isfinite(compute(frame, name, normalize_params(name, None))), name


def test_technical_rules_mix_with_financial_rules(db):
    register(db)
    rules = RuleSets(db)
    accept(rules, rules.set_rules("alice", "default", [ABOVE_200, GROWTH, NOT_OVERBOUGHT]))
    calls = []
    result = rules.evaluate("alice", ["IN:SYNTH"], AS_OF, _price_fetch=lambda symbol: calls.append(symbol) or prices())
    company = result["companies"][0]
    by_id = {r["id"]: r for r in company["must"] + company["nice_to_have"]}
    trend = by_id["uptrend"]
    assert trend["status"] == "pass" and float(trend["value"]) > 0 and trend["unit"] == "percent"
    assert trend["evidence"]["symbol"] == "SYNTH.NS" and trend["evidence"]["last_session"] <= "2026-11-01"
    assert by_id["growth"]["status"] == "pass"
    assert calls == ["SYNTH.NS"]  # one price download per company per evaluation
    assert any("Technical rules use daily adjusted prices" in n for n in result["notes"])


def test_downtrend_fails_and_evaluation_is_cut_at_the_date(db):
    register(db)
    rules = RuleSets(db)
    accept(rules, rules.set_rules("alice", "default", [ABOVE_200]))
    falling = prices(drift=-0.002, end="2026-12-31")
    result = rules.evaluate("alice", ["IN:SYNTH"], AS_OF, _price_fetch=lambda s: falling)
    rule = result["companies"][0]["must"][0]
    assert rule["status"] == "fail"
    assert rule["evidence"]["last_session"] <= "2026-11-01"  # future sessions are ignored


@pytest.mark.parametrize("yahoo, fetch, reason", [
    (None, lambda s: prices(), "resolve its listing"),
    ("SYNTH.NS", lambda s: prices(periods=50), "needs 200 daily sessions"),
    ("SYNTH.NS", lambda s: pd.DataFrame(), "unavailable"),
])
def test_missing_prices_make_technical_rules_unknown(db, yahoo, fetch, reason):
    register(db, yahoo=yahoo)
    rules = RuleSets(db)
    accept(rules, rules.set_rules("alice", "default", [ABOVE_200]))
    company = rules.evaluate("alice", ["IN:SYNTH"], AS_OF, _price_fetch=fetch)["companies"][0]
    assert company["status"] == "unknown" and reason in company["must"][0]["reason"]


# ----------------------------- workflows -----------------------------

DEFINITION = {"description": "Monthly review", "companies": ["IN:SYNTH"], "rule_set": "default",
              "steps": [{"type": "financials"}, {"type": "evaluate_rules"}, {"type": "compare_peers", "metrics": ["revenue"]},
                        {"type": "theses"}]}


def test_workflows_are_validated_and_versioned(tmp_path):
    flows = Workflows(tmp_path / "db.sqlite3")
    v1 = flows.save_workflow("alice", "monthly", DEFINITION)
    assert v1["version"] == 1 and v1["definition"]["steps"][2] == {"type": "compare_peers", "metrics": ["revenue"], "period": "quarterly"}
    assert flows.save_workflow("alice", "monthly", DEFINITION)["unchanged"] is True
    assert flows.save_workflow("alice", "monthly", {**DEFINITION, "description": "Weekly"})["version"] == 2
    assert flows.get_workflows("bob") == {"workflows": []}
    for bad, message in [({**DEFINITION, "steps": [{"type": "buy"}]}, "type"),
                         ({**DEFINITION, "steps": [{"type": "financials"}, {"type": "financials"}]}, "more than once"),
                         ({**DEFINITION, "companies": []}, ""), ({**DEFINITION, "schedule": "daily"}, "may contain")]:
        with pytest.raises(ValueError, match=message):
            flows.save_workflow("alice", "bad", bad)


def test_run_stores_reproducible_report_and_tracks_changes(db):
    register(db)
    rules = RuleSets(db)
    accept(rules, rules.set_rules("alice", "default", [PROFIT, ABOVE_200]))
    flows = Workflows(db)
    flows.save_workflow("alice", "monthly", DEFINITION)
    first = flows.run_workflow("alice", "monthly", as_of=AS_OF, _price_fetch=lambda s: prices())
    assert first["status"] == "completed" and first["changes_since_previous_run"] == {"first_run": True}
    steps = {s["type"]: s for s in first["steps"]}
    latest = steps["financials"]["result"]["companies"]["IN:SYNTH"]["latest"]["revenue"]
    assert latest["period_end"] == "2026-09-30" and latest["fact_id"]
    assert steps["evaluate_rules"]["result"]["rule_set"]["version"] == 1
    assert steps["evaluate_rules"]["result"]["companies"][0]["status"] == "fail"  # loss-making
    stored = flows.get_workflow_runs("alice", "monthly", run_id=first["run_id"])
    assert stored["report_sha256"] == first["report_sha256"] and stored["report"]["companies"] == ["IN:SYNTH"]

    # The user accepts a looser profit rule; the next run reports the change.
    accept(rules, rules.update_rules("alice", "default", changes=[{"id": "profitable", "threshold": "-10000000000"}]))
    second = flows.run_workflow("alice", "monthly", as_of=AS_OF, _price_fetch=lambda s: prices())
    changes = second["changes_since_previous_run"]
    assert changes["rule_version"] == {"from": 1, "to": 2, "rules_changed": True}
    assert changes["rule_results"] == [{"entity_id": "IN:SYNTH", "from": "fail", "to": "pass"}]
    assert [r["run_id"] for r in flows.get_workflow_runs("alice", "monthly")["runs"]] == [second["run_id"], first["run_id"]]


def test_run_without_rules_is_partial_and_advises(db):
    flows = Workflows(db)
    flows.save_workflow("alice", "monthly", DEFINITION)
    run = flows.run_workflow("alice", "monthly", as_of=AS_OF)
    step = {s["type"]: s for s in run["steps"]}["evaluate_rules"]
    assert run["status"] == "partial" and step["result"]["status"] == "no_rules" and "advised" in step["result"]["advice"]


def test_load_history_step_uses_registered_names(db, monkeypatch):
    register(db)
    flows = Workflows(db)
    flows.save_workflow("alice", "history", {"companies": ["IN:SYNTH", "US:0000000001"], "steps": [{"type": "load_history"}]})
    def no_feed(url, **kw):
        raise ValueError("feed unavailable in this test")
    run = flows.run_workflow("alice", "history", as_of=AS_OF, _search=lambda provider, q: [], _fetch_feed=no_feed)
    result = run["steps"][0]["result"]["companies"]
    assert result["IN:SYNTH"]["needs_client_search"] is True
    assert "US issuers" in result["US:0000000001"]["skipped"]
