from quant_brain.tools.strategies._backtest import validate, portfolio, pct, number, metadata
import vectorbt as vbt
import pandas_ta as ta


def run_backtest(df, fast=12, slow=26, signal=9):
    """Vectorized backtest for MACD trend following."""
    error = validate(df, 0, (("fast", fast), ("slow", slow), ("signal", signal)), None)
    if error:
        return error
    if not (fast < slow):
        return {"error": "fast must be less than slow."}
    error = validate(df, slow + signal + 1, (("fast", fast), ("slow", slow), ("signal", signal)), None)
    if error:
        return error

    close = df["Close"].astype(float)
    macd = ta.macd(close, fast=fast, slow=slow, signal=signal)
    macd_line = macd.iloc[:, 0]
    signal_line = macd.iloc[:, 2]
    entries = macd_line > signal_line
    exits = macd_line < signal_line

    pf = portfolio(df, entries, exits)
    stats = pf.stats()

    return {
        "execution": metadata(),
        "strategy_name": "MACD Trend Follower",
        "total_return": pct(stats['Total Return [%]']),
        "sharpe_ratio": number(stats['Sharpe Ratio']),
        "win_rate": pct(stats['Win Rate [%]']),
        "max_drawdown": pct(stats['Max Drawdown [%]']),
        "total_trades": stats['Total Trades'],
    }
