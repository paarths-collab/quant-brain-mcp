from quant_brain.tools.strategies._backtest import validate, portfolio, pct, number, metadata
import vectorbt as vbt
import pandas_ta as ta


def run_strategy(df, rsi_lower=30, rsi_upper=70):
    """
    STRATEGY: Buys when RSI is oversold and price is at the lower Bollinger Band.
    WHEN TO USE: When a stock has crashed too fast and is due for a bounce.
    MARKET CONDITION: Range-bound or temporarily overextended markets.
    RISK: Falling Knife if bad news persists.
    """
    error = validate(df, 0, (), (rsi_lower, rsi_upper))
    if error:
        return error
    error = validate(df, 21, (), (rsi_lower, rsi_upper))
    if error:
        return error

    close = df["Close"]
    rsi = ta.rsi(close, length=14)
    bbands = ta.bbands(close, length=20, std=2)

    entries = (rsi < rsi_lower) & (close < bbands.iloc[:, 0])
    exits = (rsi > rsi_upper) | (close > bbands.iloc[:, 2])

    pf = portfolio(df, entries, exits)
    stats = pf.stats()

    return {
        "execution": metadata(),
        "strategy_name": "RSI-BB Mean Reversion",
        "win_rate": pct(stats['Win Rate [%]']),
        "max_drawdown": pct(stats['Max Drawdown [%]']),
        "expectancy": number(stats.get("Expectancy", None), decimals=None),
        "total_return": pct(stats['Total Return [%]']),
        "sharpe_ratio": number(stats['Sharpe Ratio']),
    }
