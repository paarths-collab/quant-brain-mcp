"""Behavioral checks for the offline research workbench."""

import io
import json
import sqlite3

import numpy as np
import pandas as pd
import pytest

from quant_brain.core.workbench import (
    DEMO_SOURCE, add_indicators, demo_prices, list_runs, load_run,
    read_prices_csv, run_backtest, save_run, validate_prices,
)


def prices(close):
    values = np.asarray(close, dtype=float)
    return pd.DataFrame({
        "Open": values, "High": values + 1, "Low": values - 1,
        "Close": values, "Volume": np.full(len(values), 1000),
    }, index=pd.bdate_range("2024-01-01", periods=len(values), name="Date"))


def test_demo_is_reproducible_and_explicitly_synthetic():
    first, second = demo_prices(), demo_prices()
    pd.testing.assert_frame_equal(first, second)
    assert len(first) == 504
    assert first.attrs["source"] == DEMO_SOURCE
    assert first.attrs["symbol"] == "SYNTHETIC"
    assert len(run_backtest(first)["trades"]) > 0


def test_standard_csv_sorts_dates_and_preserves_values():
    csv = io.StringIO("Date,Open,High,Low,Close,Volume\n2024-01-03,11,13,10,12,200\n2024-01-02,10,12,9,11,100\n")
    result = read_prices_csv(csv)
    assert result.index[0] == pd.Timestamp("2024-01-02")
    assert result.iloc[0]["Close"] == 11
    assert result.attrs["price_adjustment"] == "unverified"


def test_nse_historical_csv_whitespace_thousands_and_dates():
    csv = io.StringIO('Date ,OPEN ,HIGH ,LOW ,close ,VOLUME \n02-Jan-2024,"1,000","1,010",990,"1,005","10,000"\n')
    result = read_prices_csv(csv)
    assert result.iloc[0]["Open"] == 1000
    assert result.iloc[0]["Volume"] == 10000


@pytest.mark.parametrize("volume_column", ["Total Traded Quantity", "Total Traded Qty"])
def test_nse_verbose_historical_headers(volume_column):
    csv = io.StringIO(f"Date,Open Price,High Price,Low Price,Close Price,{volume_column}\n02-Jan-2024,10,12,9,11,100\n")
    assert read_prices_csv(csv).iloc[0]["Volume"] == 100


@pytest.mark.parametrize("header", [
    "TIMESTAMP,SYMBOL,SERIES,OPEN,HIGH,LOW,CLOSE,TOTTRDQTY",
    "TradDt,TckrSymb,SctySrs,OpnPric,HghPric,LwPric,ClsPric,TtlTradgVol",
    "CH_TIMESTAMP,CH_SYMBOL,CH_SERIES,CH_OPENING_PRICE,CH_TRADE_HIGH_PRICE,CH_TRADE_LOW_PRICE,CH_CLOSING_PRICE,CH_TOT_TRADED_QTY",
])
def test_nse_schemas_filter_symbol_and_equity_series(header):
    body = "\n2024-01-02,TCS,EQ,10,12,9,11,100\n2024-01-02,INFY,EQ,20,22,19,21,200\n2024-01-02,TCS,BE,30,32,29,31,300\n"
    result = read_prices_csv(io.StringIO(header + body), symbol="TCS.NS")
    assert len(result) == 1
    assert result.iloc[0]["Close"] == 11
    assert result.attrs["symbol"] == "TCS"
    with pytest.raises(ValueError, match="multiple symbols"):
        read_prices_csv(io.StringIO(header + body))
    with pytest.raises(ValueError, match="not present"):
        read_prices_csv(io.StringIO(header + body), symbol="MISSING")


@pytest.mark.parametrize("row,expected", [
    ("bad-date,10,12,9,11,100", "dates"),
    ("2024-01-02,10,9,8,11,100", "Invalid OHLC"),
    ("2024-01-02,10,12,9,11,-1", "negative"),
    ("2024-01-02,0,12,0,11,100", "positive"),
    ("2024-01-02,10,12,9,nan,100", "finite"),
    ("2024-01-02,10,inf,9,11,100", "finite"),
    ("2024-01-02,ten,12,9,11,100", "numeric"),
])
def test_csv_rejects_invalid_prices(row, expected):
    with pytest.raises(ValueError, match=expected):
        read_prices_csv(io.StringIO("Date,Open,High,Low,Close,Volume\n" + row))


def test_duplicates_are_not_silently_merged():
    row = "2024-01-02,10,12,9,11,100\n"
    with pytest.raises(ValueError, match="Duplicate"):
        read_prices_csv(io.StringIO("Date,Open,High,Low,Close,Volume\n" + row + row))


def test_intraday_duplicates_rejected_after_daily_normalization():
    frame = prices([10, 11])
    frame.index = pd.DatetimeIndex(["2024-01-02T09:30:00", "2024-01-02T10:30:00"])
    with pytest.raises(ValueError, match="Duplicate"):
        validate_prices(frame)


def test_indicators_have_trailing_warmup_and_bounded_rsi():
    rising = add_indicators(prices(np.arange(10, 80)), fast=3, slow=7)
    assert rising["sma_slow"].iloc[:6].isna().all()
    assert rising["sma_slow"].iloc[6] == pytest.approx(13)
    assert rising["rsi"].iloc[-1] == 100
    assert add_indicators(prices(np.arange(80, 10, -1)))["rsi"].iloc[-1] == 0
    assert add_indicators(prices([10] * 60))["rsi"].iloc[-1] == 50
    assert rising["volatility"].iloc[:20].isna().all()


def test_next_open_execution_and_cost_accounting():
    frame = prices([10, 10, 12, 12, 8, 8, 8])
    result = run_backtest(frame, fast=1, slow=2, initial_cash=1000, cost_bps=100)
    trades = result["trades"]
    assert trades["side"].tolist() == ["BUY", "SELL"]
    assert trades["date"].tolist() == [frame.index[3], frame.index[4]]
    assert trades["shares"].tolist() == [82, 82]
    assert trades["price"].tolist() == [12, 8]
    assert result["summary"]["fees_paid"] == pytest.approx(16.4)
    assert result["summary"]["final_equity"] == pytest.approx(655.6)
    assert trades.iloc[-1]["realized_pnl"] == pytest.approx(-344.4)
    assert (trades["cash"] >= 0).all()
    assert result["summary"]["max_drawdown_pct"] == pytest.approx(-34.44)


def test_future_prices_cannot_change_prior_equity_or_trades():
    frame = demo_prices()
    full = run_backtest(frame)
    prefix = run_backtest(frame.iloc[:200])
    pd.testing.assert_frame_equal(full["equity"].iloc[:200], prefix["equity"])
    pd.testing.assert_frame_equal(full["trades"][full["trades"]["date"] <= frame.index[199]].reset_index(drop=True), prefix["trades"])
    pd.testing.assert_frame_equal(add_indicators(frame).iloc[:200], add_indicators(frame.iloc[:200]))


def test_no_trades_and_unaffordable_shares_are_valid_results():
    result = run_backtest(prices([10] * 60), initial_cash=1000)
    assert result["trades"].empty
    assert result["summary"]["final_equity"] == 1000
    assert result["summary"]["sharpe_ratio"] is None
    assert result["summary"]["win_rate_pct"] is None
    unaffordable = run_backtest(prices(np.arange(10, 80)), initial_cash=0.5)
    assert unaffordable["trades"].empty
    assert unaffordable["summary"]["benchmark_return_pct"] == 0


def test_open_position_stays_marked_and_is_not_falsely_counted_as_win():
    result = run_backtest(prices(np.arange(10, 80)), fast=2, slow=3, initial_cash=1000, cost_bps=0)
    assert result["trades"]["side"].tolist() == ["BUY"]
    assert result["summary"]["open_position_shares"] > 0
    assert result["summary"]["completed_trades"] == 0
    assert result["summary"]["win_rate_pct"] is None
    assert result["summary"]["final_equity"] == pytest.approx(result["summary"]["ending_cash"] + result["summary"]["open_position_shares"] * 79)


@pytest.mark.parametrize("kwargs", [
    {"fast": 50, "slow": 20}, {"fast": 0}, {"fast": 1.5}, {"fast": True},
    {"slow": 1000}, {"initial_cash": 0}, {"initial_cash": float("inf")},
    {"initial_cash": True}, {"cost_bps": -1}, {"cost_bps": float("nan")}, {"cost_bps": 1001},
])
def test_backtest_rejects_invalid_parameters(kwargs):
    with pytest.raises(ValueError):
        run_backtest(demo_prices(), **kwargs)


def test_saved_run_roundtrips_artifacts_and_source(tmp_path):
    path = tmp_path / "nested" / "research.sqlite3"
    assert list_runs(path) == []
    assert not path.exists()
    original = run_backtest(demo_prices())
    run_id = save_run(original, path, symbol="SYNTHETIC", source=DEMO_SOURCE)
    rows = list_runs(path)
    assert len(rows) == 1 and rows[0]["run_id"] == run_id
    assert rows[0]["source"] == DEMO_SOURCE
    restored = load_run(path, run_id)
    assert restored["summary"] == original["summary"]
    assert restored["assumptions"] == original["assumptions"]
    pd.testing.assert_frame_equal(restored["equity"], original["equity"], check_freq=False)
    pd.testing.assert_frame_equal(restored["trades"], original["trades"], check_dtype=False)
    json.dumps(rows, allow_nan=False)
    with pytest.raises(ValueError, match="not found"):
        load_run(path, "unknown")


def test_empty_trade_ledger_roundtrip(tmp_path):
    result = run_backtest(prices([10] * 60))
    db = tmp_path / "empty.sqlite3"
    key = save_run(result, db, symbol="FLAT", source="Test fixture")
    restored = load_run(db, key)
    assert restored["trades"].empty
    assert restored["summary"]["sharpe_ratio"] is None


def test_existing_database_without_runs_and_invalid_limits(tmp_path):
    db = tmp_path / "existing.sqlite3"
    with sqlite3.connect(db):
        pass
    assert list_runs(db) == []
    for invalid in [0, -1, 1001, True, 1.5]:
        with pytest.raises(ValueError):
            list_runs(db, limit=invalid)


@pytest.mark.parametrize('dates', [
    ['01/11/2024', '01/12/2024', '01/13/2024'],
    ['11/01/2024', '12/01/2024', '13/01/2024'],
    ['01-11-2024', '01-12-2024'],
    ['2024-01-11', '01/12/2024'],
])
def test_csv_never_guesses_numeric_month_day_order(dates):
    csv = 'Date,Open,High,Low,Close,Volume\n' + '\n'.join(f'{date},10,12,9,11,100' for date in dates)
    with pytest.raises(ValueError, match='ambiguous numeric dates are not guessed'):
        read_prices_csv(io.StringIO(csv))


def test_csv_explicit_formats_preserve_calendar_dates():
    csv = 'Date,Open,High,Low,Close,Volume\n2024-01-11,10,12,9,11,100\n12-Jan-2024,11,13,10,12,100\n2024-01-13,12,14,11,13,100\n'
    assert read_prices_csv(io.StringIO(csv)).index.tolist() == list(pd.date_range('2024-01-11', periods=3))


@pytest.mark.parametrize('symbol', ['BTC-USD', 'ETH/USDT', 'BTCUSD'])
def test_workbench_refuses_crypto_in_dataframe_and_csv(symbol):
    frame = demo_prices()
    frame.attrs['symbol'] = symbol
    with pytest.raises(ValueError, match='252'):
        run_backtest(frame)
    loaded = read_prices_csv(io.StringIO(frame.to_csv()), symbol=symbol)
    with pytest.raises(ValueError, match='252'):
        run_backtest(loaded)
