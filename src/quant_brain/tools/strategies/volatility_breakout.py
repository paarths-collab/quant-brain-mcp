from quant_brain.tools.strategies._backtest import validate, portfolio, pct, number, metadata
import vectorbt as vbt


def run_backtest(df, length=20):
    """Vectorized backtest for a Donchian-style volatility breakout."""
    error = validate(df, 0, (("length", length),), None)
    if error:
        return error
    error = validate(df, max(length, 10) + 2, (("length", length),), None)
    if error:
        return error

    close = df["Close"]
    high = df["High"]
    low = df["Low"]

    upper_band = high.rolling(window=length).max().shift(1)
    lower_exit = low.rolling(window=10).min().shift(1)

    entries = close > upper_band
    exits = close < lower_exit

    pf = portfolio(df, entries, exits)
    stats = pf.stats()

    return {
        "execution": metadata(),
        "strategy_name": "Volatility Breakout",
        "total_return": pct(stats['Total Return [%]']),
        "sharpe_ratio": number(stats['Sharpe Ratio']),
        "win_rate": pct(stats['Win Rate [%]']),
        "max_drawdown": pct(stats['Max Drawdown [%]']),
        "profit_factor": number(stats['Profit Factor']),
    }
