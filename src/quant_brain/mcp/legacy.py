import asyncio
import json
import math

from quant_brain.core.symbols import equity_scope_error
from quant_brain.core import quant_settings  # noqa: F401  (252-day annualization, applied on import)

import mcp.types as types
from mcp.server import Server, NotificationOptions
from mcp.server.models import InitializationOptions
from mcp.server.stdio import stdio_server

import sys

def log(msg: str):
    """Print to stderr for host to see logs without polluting stdout."""
    print(f"[LOG] {msg}", file=sys.stderr)

# Initialize the low-level MCP server
server = Server("mcp-quant-brain")

# Discover dynamic tools lazily to keep MCP startup fast enough for host timeouts.
_dynamic_tools = None


def serialize_output(obj):
    from quant_brain.utils.serializer import serialize_output as _serialize_output
    return _serialize_output(obj)


def get_dynamic_tools():
    global _dynamic_tools
    if _dynamic_tools is None:
        from quant_brain.core.registry import register_all_tools
        _dynamic_tools = register_all_tools()
    return _dynamic_tools

@server.list_tools()
async def handle_list_tools() -> list[types.Tool]:
    """List all available financial and optimization quant_brain.tools."""
    tools = [
        types.Tool(
            name="generate_optimized_verdict",
            description="Fits portfolio weights to early historical data and evaluates frozen weights on a later holdout; returns historical research diagnostics.",
            inputSchema={
                "type": "object",
                "properties": {
                    "tickers": {
                        "type": "array", 
                        "items": {"type": "string"},
                        "description": "List of stock tickers (e.g. ['AAPL', 'RELIANCE.NS'])"
                    },
                    "amount": {
                        "type": "number", 
                        "default": 10000,
                        "description": "Investment amount for allocation"
                    },
                    "optimize_type": {
                        "type": "string",
                        "enum": ["mvo", "hrp", "max_sharpe", "min_volatility", "black_litterman", "cvar", "semivariance"],
                        "default": "mvo",
                        "description": "Portfolio optimization strategy. Supported: mvo, hrp, max_sharpe, min_volatility, black_litterman, cvar, semivariance."
                    },
                    "period": {
                        "type": "string",
                        "enum": ["1d", "5d", "1mo", "3mo", "6mo", "1y", "2y", "5y", "10y", "ytd", "max"],
                        "default": "2y",
                        "description": "History window for price data."
                    }
                },
                "required": ["tickers"]
            }
        )
    ]
    
    # Add dynamically discovered tools
    dynamic_tools = get_dynamic_tools()
    for name, info in dynamic_tools.items():
        tools.append(types.Tool(
            name=name,
            description=info["description"],
            inputSchema=info["parameters"]
        ))
        
    return tools

@server.call_tool()
async def handle_call_tool(name: str, arguments: dict | None) -> list[types.TextContent]:
    """Route tool calls to the appropriate logic."""
    try:
        if not arguments:
            arguments = {}

        if name == "generate_optimized_verdict":
            log("Calling generate_optimized_verdict")
            tickers = arguments.get("tickers", [])
            amount = arguments.get("amount", 10000)
            optimize_type = arguments.get("optimize_type", "mvo")
            period = arguments.get("period", "2y")
            result = run_generate_optimized_verdict(tickers, amount, optimize_type, period=period)
            # Serialize the result before dumping to JSON
            safe_result = serialize_output(result)
            return [types.TextContent(type="text", text=json.dumps(safe_result, indent=2))]

        dynamic_tools = get_dynamic_tools()
        if name in dynamic_tools:
            log(f"Calling dynamic tool {name}")
            ticker = arguments.get("ticker")
            if not ticker:
                return [types.TextContent(type="text", text="Error: 'ticker' parameter is required.")]
            
            # Execute the dynamic tool's function
            func = dynamic_tools[name]["func"]
            # Most indicators expect a df. We'll fetch it here.
            from quant_brain.core.data_loader import fetch_data
            df, err = fetch_data(ticker)
            if err:
                return [types.TextContent(type="text", text=f"Error: {err}")]
            
            result = func(df)
            safe_result = serialize_output(result)
            return [types.TextContent(type="text", text=json.dumps(safe_result, indent=2))]

        return [types.TextContent(type="text", text=f"Unknown Tool: {name}")]
        
    except Exception as e:
        log(f"FATAL TOOL ERROR: {str(e)}")
        import traceback
        log(traceback.format_exc())
        return [types.TextContent(type="text", text=f"Tool Error: {str(e)}")]

def _infer_benchmark_ticker(symbol: str) -> None:
    """Compatibility helper: portfolio benchmarks require explicit source evidence."""
    return None


def _compute_portfolio_intelligence(weights: dict, ohlc_frames: dict, infer_benchmark=None):
    """Refuse unsupported legacy risk instead of blending constituent statistics.

    The legacy public signature has no notional currency or explicit benchmark.
    Existing OHLC frames do not establish observed source currency/adjustment
    metadata. The evidence-bound calculator is available to typed internal callers.
    """
    from quant_brain.core.portfolio_risk import calculate_portfolio_risk

    diagnostics = calculate_portfolio_risk(weights, {}, notional=1, notional_currency=None)
    diagnostics["reason"] = (
        "Legacy inputs do not establish observed holding/notional currencies and "
        "source-adjustment metadata; an explicit compatible benchmark is also required for regression"
    )
    return [], diagnostics


def run_generate_optimized_verdict(
    tickers: list, amount: float, optimize_type: str = "mvo", period: str = "2y"
):
    """Internal logic for the optimized verdict tool.

    `period` selects the price-history window for every held ticker (e.g.
    "1y", "5y", "10y"); see quant_brain.core.data_loader.VALID_PERIODS.
    """
    import pandas as pd
    from quant_brain.core.data_loader import resolve_ticker
    from quant_brain.tools.optimization.mean_variance import run_mvo_basic
    from quant_brain.tools.optimization.hierarchical_risk_parity import optimize as run_hrp_optimize
    from quant_brain.tools.backtesting.portfolio_bt import backtest_optimized_portfolio, split_validation_history

    refusal = equity_scope_error(tickers)
    if refusal:
        return refusal
    requested_tickers = list(tickers)
    data_dict = {}
    ohlc_frames = {}
    excluded_tickers = []
    for t in tickers:
        # Keep the provider's resolved key so case variants identify one asset.
        df, err, resolved = resolve_ticker(t, period=period)
        if not err and df is not None and not df.empty:
            df.index = df.index.tz_localize(None).normalize()
            ohlc_frames[resolved] = df
            data_dict[resolved] = df[~df.index.duplicated(keep='last')]['Close']
        else:
            excluded_tickers.append({"ticker": t, "error": err or "No data returned.", **({"error_type": err.error_type} if getattr(err, "error_type", None) else {})})

    if not data_dict:
        return {"error": "Could not fetch data for provided tickers.", "excluded_tickers": excluded_tickers}

    price_df = pd.DataFrame(data_dict).sort_index().ffill().dropna()
    
    try:
        # Split before estimating any moments, views, or weights. The held-out
        # segment never enters optimization; weights remain frozen thereafter.
        training_prices, validation_prices, validation_metadata = split_validation_history(price_df)
        # Step 1: Optimize on training data only.
        # No currency conversion or inferred FX normalization is applied.
        opt_key = str(optimize_type or "mvo").strip().lower()
        returns = training_prices.pct_change(fill_method=None).dropna()
        mu = returns.mean() * 252
        S = returns.cov() * 252

        if opt_key == "hrp":
            opt_results = run_hrp_optimize(training_prices)
            weights = opt_results["optimized_weights"]
        elif opt_key == "min_volatility":
            opt_results = run_mvo_basic(mu, S, target="min_volatility")
            weights = opt_results["weights"]
        elif opt_key == "max_sharpe":
            from quant_brain.tools.optimization.markowitz_mvo import optimize as run_markowitz_optimize

            opt_results = run_markowitz_optimize(training_prices)
            weights = opt_results["optimized_weights"]
        elif opt_key == "black_litterman":
            from pypfopt import BlackLittermanModel, black_litterman
            from quant_brain.tools.optimization.mean_variance import max_sharpe_frontier

            # Equal-weight equilibrium prior, with historical means as uncertain
            # views. Using the historical mean as the prior plus a view on the
            # best past performer double-counted the same history.
            equal_caps = {asset: 1.0 for asset in S.index}
            prior = black_litterman.market_implied_prior_returns(equal_caps, 1.0, S, risk_free_rate=0.0)
            bl = BlackLittermanModel(S, pi=prior, absolute_views=mu.to_dict())
            posterior_returns = bl.bl_returns()
            posterior_cov = bl.bl_cov()
            ef, note = max_sharpe_frontier(posterior_returns, posterior_cov)
            weights = ef.clean_weights()
            opt_results = {
                "optimized_weights": weights,
                "prior": "equal_weight_equilibrium",
                "views": "historical_mean_returns",
                "prior_returns": prior.to_dict(),
                "posterior_returns": posterior_returns.to_dict(),
                "optimization_note": note,
            }
        elif opt_key in {"cvar", "semivariance"}:
            from quant_brain.tools.optimization.efficient_frontier import run_advanced_frontier

            adv = run_advanced_frontier(returns, method=opt_key)
            weights = adv["weights"]
            opt_results = adv
        else:
            # Default to MVO (max Sharpe on mean/cov estimates)
            opt_key = "mvo"
            opt_results = run_mvo_basic(mu, S, target="max_sharpe")
            weights = opt_results["weights"]
        
        # Step 2: Backtest
        bt_results = backtest_optimized_portfolio(validation_prices, weights)
        actual_sharpe = float(bt_results['portfolio_sharpe'])
        
        # Legacy inputs cannot establish currency/adjustment evidence or a benchmark.
        # Never average constituent VaR/regression statistics or renormalize a subset.
        per_ticker_intel, portfolio_diagnostics = _compute_portfolio_intelligence(weights, ohlc_frames)
        blended_intel = None  # Retain the historical response key without invalid blends.
        intel_ticker = benchmark_ticker = quant_analysis = alpha_analysis = None

        # Verdicts remain based exclusively on the chronological holdout.
        backtest_verdict = "LOW_HISTORICAL_SHARPE" if math.isfinite(actual_sharpe) else "UNAVAILABLE_HISTORICAL_SHARPE"
        if math.isfinite(actual_sharpe) and actual_sharpe > 1.2:
            backtest_verdict = "HIGH_HISTORICAL_SHARPE"
        elif math.isfinite(actual_sharpe) and actual_sharpe > 0.7:
            backtest_verdict = "MODERATE_HISTORICAL_SHARPE"

        risk_unavailable_reason = (portfolio_diagnostics or {}).get("reason") or (
            "Observed holding/notional currencies and source-adjustment metadata are unavailable"
        )
        strategic_verdict = backtest_verdict
        factor_exposure = "UNKNOWN"
        risk_flags = [
            f"Risk analysis unavailable: {risk_unavailable_reason}; no capital-at-risk figure is implied"
        ]

        reasoning = (
            f"Chronological holdout evaluation ({opt_key.upper()}, frozen training weights) produced Sharpe {actual_sharpe:.2f}, "
            f"total return {bt_results['portfolio_total_return']}, and max drawdown {bt_results['portfolio_drawdown']}."
        )

        reasoning += (
            f" Risk analysis was unavailable ({risk_unavailable_reason}); "
            "no capital-at-risk figure or capital plan was derived."
        )

        if risk_flags:
            reasoning += " Risk flags: " + "; ".join(risk_flags) + "."

        res = {
            "requested_tickers": requested_tickers,
            "included_tickers": list(data_dict.keys()),
            "excluded_tickers": excluded_tickers,
            "fx_note": (
                "Observed source and notional currencies are not established by this legacy interface; "
                "FX risk and currency conversion are not modeled."
            ),
            "historical_weights": weights,
            "weight_basis": "Training-period weights, frozen before holdout; not refit on full history.",
            "validation": validation_metadata,
            "assessment_type": "Historical research heuristic; not a suitability assessment or prediction.",
            "limitations": [
                "A single chronological holdout is not walk-forward validation or evidence of future returns.",
                "Repeated strategy selection against this holdout can overfit it.",
                "Portfolio risk/regression diagnostics require observed currency and source-adjustment evidence; legacy inputs are insufficient.",
                "Transaction costs, slippage, taxes, and currency conversion are not modeled.",
            ],
            "portfolio_intelligence": {
                "per_ticker": per_ticker_intel,
                "blended": blended_intel,
                "diagnostics": portfolio_diagnostics,
            },
            "intelligence": quant_analysis,
            "quant_analysis": quant_analysis,
            "alpha_analysis": alpha_analysis,
            "factor_exposure": factor_exposure,
            "risk_assessment": {
                "status": "unavailable",
                "reason": risk_unavailable_reason,
                "var_coverage": None,
                "one_day_var_95_pct": None,
                "one_day_var_95_amount": None,
                "capital_plan": "UNDETERMINED_RISK_UNAVAILABLE",
                "risk_flags": risk_flags,
            },
            "intelligence_ticker": intel_ticker,
            "benchmark_ticker": benchmark_ticker,
            "backtest_metrics": bt_results,
            "backtest_verdict": backtest_verdict,
            "final_verdict": strategic_verdict,
            "strategic_verdict": strategic_verdict,
            "reasoning": reasoning,
            "optimization_method": opt_key.upper(),
            "optimization_note": opt_results.get("optimization_note") if isinstance(opt_results, dict) else None,
            "supported_optimization_types": [
                "mvo",
                "hrp",
                "max_sharpe",
                "min_volatility",
                "black_litterman",
                "cvar",
                "semivariance",
            ],
        }

        return serialize_output(res)
    except Exception as e:
        return serialize_output({"error": f"Optimization logic failed: {str(e)}"})

async def main():
    """Main entry point for the stdio server."""
    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            InitializationOptions(
                server_name="mcp-quant-brain",
                server_version="1.0.0",
                capabilities=server.get_capabilities(
                    notification_options=NotificationOptions(),
                    experimental_capabilities={},
                ),
            ),
        )

if __name__ == "__main__":
    # Keep existing client commands on the canonical, owner-scoped tool catalog.
    from quant_brain.mcp.stdio import main as run_stdio
    raise SystemExit(run_stdio())
