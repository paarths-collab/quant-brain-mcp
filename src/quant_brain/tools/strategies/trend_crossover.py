from quant_brain.tools.strategies._backtest import validate, portfolio, pct, number, metadata
import vectorbt as vbt


def run_strategy(df, fast=50, slow=200):
    """
    STRATEGY: Classic Moving Average Crossover.
    WHEN TO USE: In sustained trending markets.
    MARKET CONDITION: Best for Bull Runs. Avoid in Sideways/Choppy markets.
    RISK: High lag from slow moving averages.
    """
    error = validate(df, 0, (("fast", fast), ("slow", slow)), None)
    if error:
        return error
    if not (fast < slow):
        return {"error": "fast must be less than slow."}
    error = validate(df, slow + 2, (("fast", fast), ("slow", slow)), None)
    if error:
        return error

    close = df["Close"]
    fast_ma = vbt.MA.run(close, fast)
    slow_ma = vbt.MA.run(close, slow)

    entries = fast_ma.ma_crossed_above(slow_ma)
    exits = fast_ma.ma_crossed_below(slow_ma)

    pf = portfolio(df, entries, exits, init_cash=100000)
    stats = pf.stats()

    return {
        "execution": metadata(100000.0),
        "strategy_name": "Trend Crossover (SMA, 100000-unit simulation)",
        "win_rate": pct(stats['Win Rate [%]']),
        "sharpe_ratio": number(stats['Sharpe Ratio']),
        "max_drawdown": pct(stats['Max Drawdown [%]']),
        "profit_factor": number(stats['Profit Factor']),
        "total_trades": stats['Total Trades'],
        "total_return": pct(stats['Total Return [%]']),
    }
