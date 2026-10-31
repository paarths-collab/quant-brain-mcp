"""Independent numerical checks for evidence-bound portfolio risk method v1."""
from dataclasses import replace
import math

import numpy as np
import pandas as pd
import pytest

from quant_brain.core.portfolio_risk import PortfolioHistory, calculate_portfolio_risk


def history(returns, currency="USD", **metadata):
    prices = [100.]
    for value in returns:
        prices.append(prices[-1] * (1 + value))
    return PortfolioHistory(pd.Series(prices, index=pd.bdate_range("2024-01-01", periods=len(prices))),
                            currency, "synthetic", "provider_adjusted_daily_close", "XNYS", "America/New_York", **metadata)


def calculate(weights, histories, **kwargs):
    return calculate_portfolio_risk(weights, histories, notional=10000,
                                    notional_currency="USD", **kwargs)


def test_single_asset_quantile_es_sample_volatility_and_wealth():
    returns = [(i - 30) / 1000 for i in range(60)]
    result = calculate({"A": 1.}, {"A": history(returns)})
    assert result["status"] == "available"
    metrics = result["metrics"]
    assert metrics["returns"] == pytest.approx(returns, abs=3e-16)
    # Type-7 rank is 59 * .05 = 2.95, between -.028 and -.027.
    assert metrics["one_day_var_95_return"] == pytest.approx(-.02705)
    assert metrics["one_day_var_95_loss"] == pytest.approx(270.5)
    assert metrics["expected_shortfall_95_return"] == pytest.approx(-.029)
    assert metrics["expected_shortfall_95_loss"] == pytest.approx(290)
    mean = sum(returns) / 60
    variance = sum((r - mean) ** 2 for r in returns) / 59
    assert metrics["annualized_volatility"] == pytest.approx(math.sqrt(variance * 252))
    assert metrics["terminal_wealth"] == pytest.approx(math.prod(1 + r for r in returns))
    assert result["sample"]["aligned_returns"] == 60
    assert result["benchmark"]["beta"] is None
    assert "rebalanced daily" in result["assumptions"][0]


def test_identical_assets_and_reordering_leave_series_and_risk_unchanged():
    returns = [-.03, -.01, .02, .04] * 20
    frames = {"A": history(returns), "B": history(returns)}
    single = calculate({"A": 1}, frames)
    left = calculate({"A": .17, "B": .83}, frames)
    right = calculate({"B": .83, "A": .17}, dict(reversed(list(frames.items()))))
    assert left["metrics"] == right["metrics"]
    for key in single["metrics"]:
        assert left["metrics"][key] == pytest.approx(single["metrics"][key])


def test_opposite_simple_returns_have_zero_risk_and_undefined_correlation():
    returns = [-.02, .01, -.03, .04] * 20
    result = calculate({"A": .5, "B": .5}, {"A": history(returns), "B": history([-r for r in returns])},
                       benchmark=history(returns))
    metrics = result["metrics"]
    assert metrics["returns"] == pytest.approx([0.] * 80, abs=3e-16)
    assert metrics["annualized_volatility"] == pytest.approx(0, abs=1e-14)
    assert metrics["one_day_var_95_loss"] == pytest.approx(0, abs=1e-10)
    assert result["benchmark"]["r_squared"] is None
    assert "Constant portfolio" in result["benchmark"]["r_squared_reason"]


def test_drawdown_includes_initial_wealth():
    metrics = calculate({"A": 1}, {"A": history([-.1] + [0.] * 59)})["metrics"]
    assert metrics["max_drawdown"] == pytest.approx(-.1)
    assert metrics["terminal_wealth"] == pytest.approx(.9)


def test_positive_quantile_is_never_a_negative_loss():
    metrics = calculate({"A": 1}, {"A": history([.01] * 60)})["metrics"]
    assert metrics["one_day_var_95_return"] == pytest.approx(.01)
    assert metrics["expected_shortfall_95_return"] == pytest.approx(.01)
    assert metrics["one_day_var_95_loss"] == metrics["expected_shortfall_95_loss"] == 0


def test_known_regression_relationship_and_sample_context():
    rb = [-.02, .01, -.01, .03] * 20
    result = calculate({"A": 1}, {"A": history([.001 + 2 * r for r in rb])}, benchmark=history(rb))
    regression = result["benchmark"]
    assert regression["status"] == "available"
    assert regression["beta"] == pytest.approx(2.)
    assert regression["alpha_annualized"] == pytest.approx(.252)
    assert regression["r_squared"] == pytest.approx(1.)
    assert regression["aligned_returns"] == 80
    assert regression["date_pairs"] == result["sample"]["date_pairs"]


def test_constant_benchmark_refuses_all_regression_fields():
    result = calculate({"A": 1}, {"A": history([-.01, .02] * 30)}, benchmark=history([.001] * 60))
    assert result["status"] == "available"
    regression = result["benchmark"]
    assert regression["status"] == "unavailable"
    assert regression["beta"] is regression["alpha_annualized"] is regression["r_squared"] is None
    assert "Zero benchmark variance" in regression["reason"]


@pytest.mark.parametrize("field,value", [("currency", "INR"), ("currency", None),
                                        ("calendar", "XNSE"), ("adjustment_policy", "other_adjustment")])
def test_incompatible_benchmark_preserves_portfolio_only_diagnostics(field, value):
    base = history([-.02, .01] * 30)
    result = calculate({"A": 1}, {"A": base}, benchmark=replace(base, **{field: value}))
    assert result["status"] == "available"
    assert result["metrics"] is not None
    assert result["benchmark"]["status"] == "unavailable"
    assert result["benchmark"]["reason"]


def test_missing_session_matches_both_return_dates_never_only_end_date():
    base = history([.01] * 80)
    gapped = replace(base, closes=base.closes.drop(base.closes.index[20]))
    result = calculate({"A": .5, "B": .5}, {"A": base, "B": gapped})
    assert result["status"] == "available"
    pairs = result["sample"]["date_pairs"]
    # Missing day invalidates both neighboring one-session intervals; the two-day
    # return in B cannot match A's one-day return ending on the same date.
    assert len(pairs) == 78
    forbidden_end = base.closes.index[21].date().isoformat()
    assert all(end != forbidden_end for _, end in pairs)
    assert result["metrics"]["returns"] == pytest.approx([.01] * 78)
    assert result["sample"]["excluded_intervals"] == {"A": 2, "B": 1}


def test_benchmark_gaps_use_the_same_start_and_end_dates_for_regression():
    base = history([-.02, .01] * 40)
    benchmark = replace(base, closes=base.closes.drop(base.closes.index[20]))
    result = calculate({"A": 1}, {"A": base}, benchmark=benchmark)
    assert result["sample"]["aligned_returns"] == 80
    assert result["benchmark"]["aligned_returns"] == 78
    assert result["benchmark"]["beta"] == pytest.approx(1)
    assert result["benchmark"]["alpha_annualized"] == pytest.approx(0, abs=1e-12)
