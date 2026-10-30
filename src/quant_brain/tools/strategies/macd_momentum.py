from quant_brain.tools.strategies._backtest import validate, portfolio, pct, number, metadata
import vectorbt as vbt
import pandas_ta as ta


def run_strategy(df):
    """
    STRATEGY: Uses MACD crossovers supported by EMA 200.
    WHEN TO USE: To ensure you are trading in the direction of the big trend.
    MARKET CONDITION: Sustained bull or bear markets.
    RISK: Late entries near cycle ends.
    """
    error = validate(df, 0, (), None)
    if error:
        return error
    error = validate(df, 201, (), None)
    if error:
        return error

    close = df["Close"]
    macd = ta.macd(close)
    ema200 = ta.ema(close, length=200)

    # ta.ema returns None (not NaN) when the series is shorter than the
    # lookback. `close > None` does not raise -- pandas silently broadcasts
    # it to all-False -- so entries would be unconditionally empty and the
    # backtest would report a confident-looking "0.00% return, 0 trades"
    # instead of surfacing that the strategy could not run at all.
    if ema200 is None or ema200.dropna().empty:
        return {
            "error": (
                f"Insufficient history for MACD Momentum: need at least 200 bars "
                f"for the EMA-200 trend filter, got {len(close)}."
            )
        }

    entries = (macd.iloc[:, 0] > macd.iloc[:, 2]) & (close > ema200)
    exits = macd.iloc[:, 0] < macd.iloc[:, 2]

    pf = portfolio(df, entries, exits)
    stats = pf.stats()

    return {
        "execution": metadata(),
        "strategy_name": "MACD Momentum",
        "win_rate": pct(stats['Win Rate [%]']),
        "total_return": pct(stats['Total Return [%]']),
        "sharpe_ratio": number(stats['Sharpe Ratio']),
        "max_drawdown": pct(stats['Max Drawdown [%]']),
        "total_trades": stats['Total Trades'],
    }
