from quant_brain.tools.strategies._backtest import validate, portfolio, pct, number, metadata
import vectorbt as vbt


def run_backtest(df, fast=50, slow=200):
    """Vectorized backtest for SMA Crossover."""
    error = validate(df, 0, (("fast", fast), ("slow", slow)), None)
    if error:
        return error
    if not (fast < slow):
        return {"error": "fast must be less than slow."}
    error = validate(df, slow + 2, (("fast", fast), ("slow", slow)), None)
    if error:
        return error

    fast_ma = vbt.MA.run(df["Close"], fast)
    slow_ma = vbt.MA.run(df["Close"], slow)

    entries = fast_ma.ma_crossed_above(slow_ma)
    exits = fast_ma.ma_crossed_below(slow_ma)

    pf = portfolio(df, entries, exits)
    stats = pf.stats()

    return {
        "execution": metadata(),
        "strategy_name": "SMA Crossover",
        "total_return": pct(stats['Total Return [%]']),
        "sharpe_ratio": number(stats['Sharpe Ratio']),
        "win_rate": pct(stats['Win Rate [%]']),
        "max_drawdown": pct(stats['Max Drawdown [%]']),
        "profit_factor": number(stats['Profit Factor']),
        "total_trades": stats['Total Trades'],
    }
