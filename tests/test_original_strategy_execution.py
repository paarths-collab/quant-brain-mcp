import importlib
import json

import numpy as np
import pandas as pd
import pytest

from quant_brain.tools.strategies._backtest import portfolio
from quant_brain.utils.serializer import serialize_output


STRATEGIES = [
    ("macd_momentum", "run_strategy"),
    ("macd_trend_follower", "run_backtest"),
    ("mean_reversion_rsi_bb", "run_strategy"),
    ("rsi_mean_reversion", "run_backtest"),
    ("sma_crossover_bt", "run_backtest"),
    ("trend_crossover", "run_strategy"),
    ("volatility_breakout", "run_backtest"),
]


def bars(n=250):
    close = np.full(n, 100.0)
    return pd.DataFrame({"Open": close, "High": close + 1, "Low": close - 1, "Close": close},
                        index=pd.date_range("2024-01-01", periods=n, freq="B"))


@pytest.mark.parametrize("module,entry", STRATEGIES)
def test_no_trade_metrics_are_null_and_strict_json(module, entry):
    result = getattr(importlib.import_module("quant_brain.tools.strategies." + module), entry)(bars())
    assert "error" not in result
    assert result["win_rate"] is None
    assert result["max_drawdown"] is None
    assert result["execution"]["signal_timing"].startswith("Signals use completed bars")
    assert "nan%" not in json.dumps(serialize_output(result), allow_nan=False)


@pytest.mark.parametrize("module,entry", STRATEGIES)
def test_short_history_and_missing_open_are_errors(module, entry):
    runner = getattr(importlib.import_module("quant_brain.tools.strategies." + module), entry)
    assert "Insufficient history" in runner(bars(5))["error"]
    assert "Open" in runner(bars().drop(columns="Open"))["error"]


def test_signal_executes_at_following_open_and_final_signal_is_ignored():
    df = bars(4)
    df["Open"] = [100., 120., 140., 160.]
    df["High"] = df[["Open", "Close"]].max(axis=1) + 1
    entries = pd.Series([True, False, False, True], index=df.index)
    exits = pd.Series([False, True, False, False], index=df.index)
    orders = portfolio(df, entries, exits).orders.records_readable
    assert list(orders["Timestamp"]) == [df.index[1], df.index[2]]
    assert list(orders["Price"]) == [120., 140.]


def test_invalid_parameters_and_correct_label():
    from quant_brain.tools.strategies.macd_trend_follower import run_backtest
    from quant_brain.tools.strategies.rsi_mean_reversion import run_backtest as rsi
    from quant_brain.tools.strategies.sma_crossover_bt import run_backtest as sma
    assert "fast" in run_backtest(bars(), fast=26, slow=12)["error"]
    assert "positive integer" in sma(bars(), fast=0)["error"]
    assert "thresholds" in rsi(bars(), lower=80, upper=20)["error"]
    assert run_backtest(bars())["strategy_name"] == "MACD Trend Follower"


@pytest.mark.parametrize("module,entry", [("sma_crossover_bt", "run_backtest"), ("trend_crossover", "run_strategy")])
def test_sma_crossover_requires_two_slow_averages_and_next_open(module, entry):
    runner = getattr(importlib.import_module("quant_brain.tools.strategies." + module), entry)
    def frame(values):
        close = np.asarray(values, dtype=float)
        return pd.DataFrame({"Open": close, "High": close + 1, "Low": close * 0.9, "Close": close},
                            index=pd.date_range("2024-01-01", periods=len(close), freq="B"))
    assert "Insufficient history" in runner(frame([3, 2, 1, 4]), fast=2, slow=3)["error"]
    result = runner(frame([3, 2, 1, 4, 4]), fast=2, slow=3)
    assert result["total_trades"] == 1
