from pypfopt import EfficientFrontier, risk_models

MIN_VOL_FALLBACK_NOTE = (
    "No asset's expected return exceeded the risk-free rate, so max-Sharpe was "
    "undefined; minimum-volatility weights were used instead."
)


def max_sharpe_frontier(mu, S):
    """Return (solved EfficientFrontier, note) for max-Sharpe weights.

    When every asset's expected return is below the risk-free rate (a falling
    market), max-Sharpe is undefined and pypfopt raises. Fall back to minimum
    volatility and say so, instead of failing the whole request.
    """
    S = risk_models.fix_nonpositive_semidefinite(S)
    ef = EfficientFrontier(mu, S)
    try:
        ef.max_sharpe()
        return ef, None
    except ValueError as exc:
        if "risk-free rate" not in str(exc):
            raise
    ef = EfficientFrontier(mu, S)
    ef.min_volatility()
    return ef, MIN_VOL_FALLBACK_NOTE


def run_mvo_basic(mu, S, target="max_sharpe"):
    """
    STRATEGY: The Markowitz Efficient Frontier.
    WHEN TO USE: Standard asset allocation for a balanced portfolio.
    MARKET CONDITION: Bull markets (Max Sharpe) or Bear markets (Min Volatility).
    VERDICT: Tells the Agent the 'ideal' percentage of each stock.
    """
    note = None
    if target == "max_sharpe":
        ef, note = max_sharpe_frontier(mu, S)
    else:
        ef = EfficientFrontier(mu, risk_models.fix_nonpositive_semidefinite(S))
        ef.min_volatility()

    perf = ef.portfolio_performance()
    return {
        "weights": ef.clean_weights(),
        "expected_return": f"{perf[0]:.2%}",
        "volatility": f"{perf[1]:.2%}",
        "sharpe_ratio": round(perf[2], 2),
        "optimization_note": note,
    }
