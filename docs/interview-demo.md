# Run and present Quant Brain

The local research workbench runs without a model, API key, brokerage account, or network connection. It demonstrates validated market-data ingestion, deterministic indicators, next-bar strategy execution, reproducible exports, and a SQLite research journal. The included prices are explicitly synthetic; they demonstrate software behavior, not investment performance.

## Quick start

Use Python 3.12 from the repository root:

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements_demo.txt
python -m streamlit run dashboard.py --server.address 127.0.0.1
```

On Windows activate with `.venv\Scripts\activate`. Open the localhost address printed by Streamlit. The default synthetic experiment appears immediately. No secrets or server tokens are needed. Keep this local app bound to `127.0.0.1`; it is a personal workbench, not an authenticated public service.

The CLI produces the same experiment without starting a browser:

```sh
python workbench_cli.py demo --output-dir .quant-brain/demo-export --save-db .quant-brain/workbench.sqlite3
python workbench_cli.py backtest .quant-brain/demo-export/prices.csv --fast 10 --slow 40 --output-dir .quant-brain/csv-export
```

The export directory contains `report.json`, `prices.csv`, `equity.csv`, and `trades.csv`. The JSON report includes parameters, assumptions, source, date range, equity history and executed fills. Run `python workbench_cli.py --help` for commands.

## Five-minute interview walkthrough

1. **Explain the problem.** A market answer should be reproducible: show the input data, calculation, execution assumption and result together.
2. **Open the default demo.** Point out the synthetic-data banner and offline operation. Show the price chart, moving averages, RSI and volatility, then inspect the OHLCV table.
3. **Explain execution timing.** A signal calculated after a daily close can only trade at the following bar's open. Show the actual fill ledger, trading-cost assumption, equity curve, buy-and-hold comparison and drawdown. An unclosed position is valued at the final close.
4. **Change one assumption.** Increase modeled costs or change one moving-average window. Explain why a historical result can change and why repeatedly tuning the same sample can overfit. This interface does not claim out-of-sample validation.
5. **Save and export.** Save both parameter sets in SQLite, compare their summaries and download the JSON evidence. Run the CLI to reproduce the default experiment. Explain how the same engine is exposed to an MCP client.

Good implementation points to discuss: input validation before calculation; deterministic sample generation; explicit source labels; signal/fill separation; cash and whole-share accounting; no secret dependency on a model; strict JSON exports; independent network failures; SQLite persistence; automated numerical and UI checks.

## Bring real daily prices

Choose **Upload price CSV** for a file you are entitled to use. The standard format is:

```csv
Date,Open,High,Low,Close,Volume
2025-01-02,100,104,99,102,12000
2025-01-03,102,105,101,103,14000
```

This tiny example illustrates the schema; the configured slow window needs substantially more observations. The parser also recognizes supported NSE historical and bhavcopy headers. Specify a symbol when a file contains several companies. A one-day bhavcopy is a cross-section, not enough history for a backtest; combine daily observations for the same instrument. Preserve a consistent price-adjustment basis and check corporate actions before interpreting results.

Use [NSE reports](https://www.nseindia.com/all-reports), [financial results](https://www.nseindia.com/companies-listing/corporate-filings-financial-results), and [announcements](https://www.nseindia.com/companies-listing/corporate-filings-announcements) as primary sources, subject to their terms. [Screener.in](https://www.screener.in/) is linked for manual cross-checking; the workbench does not automate it.

**Yahoo history** is an optional network action. Choose a provider symbol such as `TCS.NS`, select a window, then click **Fetch history**. The provider returns adjusted daily OHLCV when available. A failed request is displayed as an error and never replaced with synthetic prices. Public feeds may be delayed, throttled or unavailable; fetching now does not establish a fresh trade timestamp.

[NSE's official MCP page](https://www.nseindia.com/nse-mcp) describes separate upstream services. The dashboard does not claim a working NSE MCP adapter. An upstream session probe during the October 2026 validation failed after initialization; use downloaded CSVs for a reliable demonstration. Kite Personal is not used as a free historical or realtime feed. Brokerage execution and Telegram delivery are outside this workbench.

## Use the local MCP server

The lightweight MCP entrypoint uses the same local calculation engine:

```sh
python workbench_mcp.py
```

It communicates over stdio; it is normal to wait for a client rather than print a human-readable prompt. Configure an MCP-compatible client with the absolute Python executable and script path on your machine:

```json
{
  "mcpServers": {
    "quant-brain-local": {
      "command": "/absolute/path/to/quant-brain-mcp/.venv/bin/python",
      "args": ["/absolute/path/to/quant-brain-mcp/workbench_mcp.py"]
    }
  }
}
```

The lightweight server is separate from the full `fastmcp_server.py` catalog. The full project also contains financial-fact comparisons, bounded filing analysis and optional agent research. See [getting started](getting-started.md), [the filing workflow](filing-workflow.md), and [the research runtime](research-runtime.md). The existing Codex-powered research runtime requires its own installation/authentication and may incur inference costs; it is not needed for this demo. Hermes is not bundled or required.

## Model and data limits

The workbench's SMA strategy is an inspectable pandas/NumPy implementation. It does not install Backtesting.py, whose AGPL licensing differs from this project's MIT license. No Backtesting.py code is incorporated. Indicators and simulation run on the local machine; SQLite is the only database required.

The model uses long-only whole-share orders, next-bar opens, and a combined per-fill commission/slippage approximation. It does not model actual bid/ask spreads, market impact, taxes, partial fills, or exchange-specific order rules. Inspect the exported assumptions for the exact run. Buy-and-hold and strategy results share the supplied sample; parameter exploration here is not a validated investment strategy. Missing sessions, bad adjustment factors, corporate actions and delisted instruments can distort real-data results.

To use another local database location, set `QUANT_WORKBENCH_DB` before starting Streamlit. Default state lives in the ignored `.quant-brain/` directory. Keep private input files, exported research and credentials out of Git commits.
