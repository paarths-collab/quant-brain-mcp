"""Local, model-free Quant Brain research quant_brain.ui.workbench.

Run: python -m streamlit run dashboard.py --server.address 127.0.0.1
"""
from __future__ import annotations

import io
import json
import os
import sqlite3
from pathlib import Path

import pandas as pd
import streamlit as st

from quant_brain.core.dashboard_inputs import is_loopback_address
from quant_brain.core.workbench import add_indicators, demo_prices, list_runs, load_run, read_prices_csv, run_backtest, save_run
from quant_brain.cli.workbench import report_payload


SOURCES = ("Synthetic demo · offline", "Upload price CSV", "Yahoo history · optional network")


def fetch_yahoo(symbol: str, period: str) -> pd.DataFrame:
    """Fetch only after an explicit user request. Never substitute demo prices."""
    from quant_brain.core.symbols import require_equity_symbols
    require_equity_symbols(symbol)
    try:
        from quant_brain.core.optional_yahoo import yf
    except ImportError as exc:
        raise ValueError("Live history needs the optional provider: python -m pip install yfinance==1.7.0") from exc
    frame = yf.Ticker(symbol).history(period=period, interval="1d", auto_adjust=True, timeout=15, raise_errors=True)
    if frame.empty:
        raise ValueError("The provider returned no history. Check the symbol or import an official CSV.")
    frame = frame[["Open", "High", "Low", "Close", "Volume"]].copy()
    # Preserve the exchange's local trading date instead of shifting to UTC.
    frame.index = pd.DatetimeIndex(frame.index).tz_localize(None)
    frame.index.name = "Date"
    prices = read_prices_csv(io.StringIO(frame.to_csv()))
    prices.attrs["symbol"] = symbol
    prices.attrs["source"] = f"Yahoo Finance via yfinance · {symbol} · adjusted daily OHLCV"
    return prices


def choose_data() -> tuple[pd.DataFrame, str]:
    source = st.sidebar.radio("Price source", SOURCES, key="price_source")
    if source == SOURCES[0]:
        return demo_prices(), "SYNTHETIC"
    if source == SOURCES[1]:
        st.sidebar.caption("Standard OHLCV or supported NSE CSV export. A backtest needs several dates, not a single day's bhavcopy.")
        symbol = st.sidebar.text_input("CSV symbol (optional filter)", placeholder="RELIANCE", key="csv_symbol").strip().upper()
        uploaded = st.sidebar.file_uploader("Daily prices CSV", type=["csv"], key="prices_csv")
        if uploaded is None:
            st.info("Upload a CSV to begin. Required columns: Date, Open, High, Low, Close, Volume. Select Synthetic demo for an offline walkthrough.")
            st.stop()
        if uploaded.size > 20_000_000:
            st.error("Please use a CSV smaller than 20 MB.")
            st.stop()
        prices = read_prices_csv(io.BytesIO(uploaded.getvalue()), symbol=symbol or None)
        return prices, prices.attrs.get("symbol") or symbol or "CSV"
    symbol = st.sidebar.text_input("Provider symbol", value="TCS.NS", key="live_symbol").strip().upper()
    period = st.sidebar.selectbox("History window", ["1y", "2y", "5y"], index=1, key="live_period")
    st.sidebar.caption("Optional public provider; requests can be delayed, rate limited, or unavailable. No API key required.")
    request_key = (symbol, period)
    if st.sidebar.button("Fetch history", key="fetch_history", use_container_width=True):
        st.session_state.pop("live_prices", None)
        if not symbol or len(symbol) > 40 or any(c not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.^=-_" for c in symbol):
            st.error("Enter a valid provider symbol, for example TCS.NS or AAPL.")
            st.stop()
        try:
            with st.spinner(f"Fetching daily history for {symbol}…"):
                st.session_state["live_prices"] = (request_key, fetch_yahoo(symbol, period))
        except Exception as exc:
            st.error("Live history unavailable. Check the symbol, provider access and network connection.")
            st.info("Import a downloaded CSV, or explicitly switch to Synthetic demo.")
            st.stop()
    stored = st.session_state.get("live_prices")
    if not stored or stored[0] != request_key:
        st.info("Select a symbol and click Fetch history. No external request runs until you click.")
        st.stop()
    return stored[1].copy(), symbol


def metric_value(value: object, suffix: str = "") -> str:
    if value is None:
        return "N/A"
    return f"{float(value):,.2f}{suffix}"


def main() -> None:
    st.set_page_config(page_title="Quant Brain · Research Workbench", page_icon="◈", layout="wide")
    if not is_loopback_address(st.get_option("server.address")):
        st.error("This single-user dashboard requires a loopback bind. Restart with --server.address 127.0.0.1.")
        st.stop()
    st.markdown("<style>.block-container{padding-top:2rem;padding-bottom:2rem} [data-testid=stMetric]{border:1px solid #d9e2e7;border-radius:10px;padding:1rem} [data-testid=stSidebar]{border-right:1px solid #d9e2e7}</style>", unsafe_allow_html=True)
    st.caption("QUANT BRAIN  /  LOCAL RESEARCH WORKBENCH")
    st.title("From prices to a reproducible experiment")
    st.write("Inspect daily data, test a transparent strategy, and keep the evidence. Runs locally with no model, account, or paid API.")
    view = st.sidebar.radio("Workspace", ["Price experiments", "Evidence & calculations"], key="workspace_view")
    if view == "Evidence & calculations":
        from quant_brain.ui.research_inspector import render
        render()
        return
    st.sidebar.title("Research setup")
    try:
        prices, symbol = choose_data()
    except (ValueError, OSError, TypeError) as exc:
        st.error(f"Cannot read these prices: {exc}")
        st.stop()
    st.sidebar.divider()
    st.sidebar.subheader("SMA crossover")
    fast = st.sidebar.number_input("Fast window (bars)", min_value=2, max_value=500, value=20, step=1, key="fast")
    slow = st.sidebar.number_input("Slow window (bars)", min_value=3, max_value=1000, value=50, step=1, key="slow")
    capital = st.sidebar.number_input("Starting cash (price currency)", min_value=100.0, max_value=1_000_000_000.0, value=100000.0, step=1000.0, key="capital")
    cost_bps = st.sidebar.number_input("Cost per fill (basis points)", min_value=0.0, max_value=1000.0, value=10.0, step=1.0, key="cost_bps")
    st.sidebar.caption("10 bps = 0.10% combined commission/slippage on each buy and sell. Whole shares; cash only; no short positions.")
    try:
        result = run_backtest(prices, fast=int(fast), slow=int(slow), initial_cash=float(capital), cost_bps=float(cost_bps))
        indicators = add_indicators(prices, fast=int(fast), slow=int(slow))
    except (ValueError, TypeError) as exc:
        st.error(f"Cannot run this configuration: {exc}")
        st.stop()
    source = str(prices.attrs.get("source", "User-supplied CSV"))
    if symbol == "SYNTHETIC":
        st.warning("SYNTHETIC DEMO — generated prices for testing the workflow. These are not historical prices for a real stock.")
    else:
        st.info(f"{symbol} · {source}")
    st.caption(f"{len(prices):,} daily observations · {prices.index.min():%d %b %Y} – {prices.index.max():%d %b %Y} · Source: {source}")
    summary = result["summary"]
    columns = st.columns(4)
    columns[0].metric("Strategy return", metric_value(summary.get("total_return_pct"), "%"))
    columns[1].metric("Buy & hold return", metric_value(summary.get("benchmark_return_pct"), "%"))
    columns[2].metric("Maximum drawdown", metric_value(summary.get("max_drawdown_pct"), "%"))
    columns[3].metric("Final equity", metric_value(summary.get("final_equity")))
    st.caption("Historical simulation in the input price currency. Signals use a completed daily close; fills use the following bar's open.")
    price_tab, performance_tab, evidence_tab, saved_tab, sources_tab = st.tabs(["Prices & indicators", "Backtest & trades", "Export evidence", "Saved runs", "Research sources"])
    with price_tab:
        st.subheader(f"{symbol} · daily prices")
        st.line_chart(indicators[["Close", "sma_fast", "sma_slow"]].rename(columns={"sma_fast": f"SMA {fast}", "sma_slow": f"SMA {slow}"}), color=["#167d8d", "#e99a2b", "#8f66cc"], height=340)
        left, right = st.columns(2)
        with left:
            st.caption("Relative strength index · 14 bars")
            st.line_chart(indicators[["rsi"]], color="#167d8d", height=200)
        with right:
            st.caption("Annualized realized volatility · %")
            st.line_chart(indicators[["volatility"]], color="#8f66cc", height=200)
        with st.expander("Inspect validated OHLCV and indicators"):
            st.dataframe(indicators, use_container_width=True)
    with performance_tab:
        st.subheader("Equity against buy & hold")
        st.line_chart(result["equity"][["equity", "benchmark"]].rename(columns={"equity": "SMA strategy", "benchmark": "Buy & hold"}), color=["#167d8d", "#a5aab4"], height=300)
        st.caption("Strategy drawdown · %")
        st.area_chart(result["equity"][["drawdown"]] * 100, color="#c86d61", height=180)
        left, middle, right = st.columns(3)
        left.metric("Completed round trips", str(summary.get("completed_trades", 0)))
        middle.metric("Annualized Sharpe · rf = 0", metric_value(summary.get("sharpe_ratio")))
        right.metric("Modeled trading costs", metric_value(summary.get("fees_paid")))
        st.subheader("Executed fills")
        if result["trades"].empty:
            st.info("No trades for this configuration. A no-trade result is a valid outcome.")
        else:
            st.dataframe(result["trades"], hide_index=True, use_container_width=True)
        st.caption("Any position still open at the end is marked to the final close; it is not counted as a completed round trip.")
        with st.expander("Execution assumptions and limitations", expanded=True):
            for assumption in result["assumptions"]:
                st.markdown(f"- {assumption}")
            st.markdown("- This single-run comparison is not an out-of-sample validation. Repeatedly tuning windows on the same history can overfit.\n- Corporate actions, survivorship, missing sessions, taxes, and market impact require separate checks for real research.")
    with evidence_tab:
        st.subheader("Take the experiment with you")
        st.write("Exports retain the source, date range, parameters, assumptions, equity series, and executed fills.")
        payload = report_payload(result, symbol=symbol, source=source)
        st.download_button("Download full report · JSON", json.dumps(payload, indent=2, allow_nan=False), file_name="quant-brain-report.json", mime="application/json", key="download_report")
        left, middle, right = st.columns(3)
        left.download_button("Prices · CSV", prices.to_csv(index_label="Date"), file_name="prices.csv", mime="text/csv")
        middle.download_button("Equity · CSV", result["equity"].to_csv(index_label="Date"), file_name="equity.csv", mime="text/csv")
        right.download_button("Trades · CSV", result["trades"].to_csv(index=False), file_name="trades.csv", mime="text/csv")
        st.json(summary, expanded=False)
    with saved_tab:
        st.subheader("Your local research journal")
        st.caption("Saved in SQLite on this machine. Each click creates a separate immutable run snapshot.")
        db_path = Path(os.environ.get("QUANT_WORKBENCH_DB", ".quant-brain/workbench.sqlite3"))
        try:
            if st.button("Save this run", type="primary", key="save_run"):
                run_id = save_run(result, db_path, symbol=symbol, source=source)
                st.success(f"Saved run {run_id}")
            saved = list_runs(db_path)
            if saved:
                rows = [{"Saved at": item.get("created_at"), "Symbol": item.get("symbol"), "Source": item.get("source"), "Return (%)": item.get("summary", {}).get("total_return_pct"), "Fast / slow": f"{item.get('summary', {}).get('fast')} / {item.get('summary', {}).get('slow')}", "Run ID": item.get("run_id")} for item in saved]
                st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
                saved_by_id = {item["run_id"]: item for item in saved}
                selected = st.selectbox("Inspect saved experiment", list(saved_by_id), format_func=lambda run_id: f"{saved_by_id[run_id]['created_at']} · {saved_by_id[run_id]['symbol']} · {run_id[:8]}", key="saved_run_selection")
                restored = load_run(db_path, selected)
                saved_payload = report_payload(restored, symbol=restored["symbol"], source=restored["source"])
                st.download_button("Download selected saved report · JSON", json.dumps(saved_payload, indent=2, allow_nan=False), file_name=f"quant-brain-{selected}.json", mime="application/json", key="download_saved_report")
                with st.expander("Selected saved parameters and results"):
                    st.json(restored["summary"])
            else:
                st.info("No saved experiments yet. Save this run to compare it with your next configuration.")
        except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
            st.error(f"Could not access the local research journal: {exc}")
    with sources_tab:
        st.subheader("Continue with primary evidence")
        st.write("Use these sources to obtain permitted data or cross-check a company. The dashboard does not scrape filings or claim live exchange connectivity.")
        st.markdown("- [NSE reports and historical downloads](https://www.nseindia.com/all-reports)\n- [NSE financial results](https://www.nseindia.com/companies-listing/corporate-filings-financial-results)\n- [NSE announcements](https://www.nseindia.com/companies-listing/corporate-filings-announcements)\n- [NSE MCP information](https://www.nseindia.com/nse-mcp)\n- [Screener.in · manual fundamental cross-check](https://www.screener.in/)")
        st.caption("Respect each provider's terms and data rights. The separate MCP server includes financial-fact and filing tools; see docs/demo-walkthrough.md for the broader project walkthrough.")
    st.divider()
    st.caption("Pandas + NumPy calculations · SQLite persistence · Streamlit interface · Research simulation only")


if __name__ == "__main__":
    main()
