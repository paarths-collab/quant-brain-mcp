from pypfopt import risk_models, expected_returns

from quant_brain.tools.optimization.mean_variance import max_sharpe_frontier


def optimize(price_df):
    """Calculates weights using mean-variance optimization."""
    mu = expected_returns.mean_historical_return(price_df)
    S = risk_models.sample_cov(price_df)
    ef, note = max_sharpe_frontier(mu, S)
    return {"optimized_weights": dict(ef.clean_weights()), "optimization_note": note}
