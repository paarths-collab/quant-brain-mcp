# Quant Brain demo walkthrough

Install the selected requirements profile, then install the application with
`python -m pip install --no-deps -e .` before using the commands below. See the
[installation and migration guide](../repository-layout.md#install-and-run).

The local research workbench runs without a model, API key, brokerage account, or network connection. It demonstrates validated market-data ingestion, deterministic indicators, next-bar strategy execution, reproducible exports, and a SQLite research journal. The included prices are explicitly synthetic; they demonstrate software behavior, not investment performance.

## Quick start

Use Python 3.12 from the repository root:

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements/demo.txt
python -m streamlit run src/quant_brain/ui/workbench.py --server.address 127.0.0.1
```

On Windows activate with `.venv\Scripts\activate`. Open the localhost address printed by Streamlit. The default synthetic experiment appears immediately. No secrets or server tokens are needed. Keep this local app bound to `127.0.0.1`; it is a single-user workbench without shared-user authentication. The checked-in Streamlit configuration disables usage statistics and hides exception details; a non-loopback override stops the app before stored data is accessed.

The CLI produces the same experiment without starting a browser:

```sh
python -m quant_brain.cli.workbench demo --output-dir .quant-brain/demo-export --save-db .quant-brain/workbench.sqlite3
python -m quant_brain.cli.workbench backtest .quant-brain/demo-export/prices.csv --fast 10 --slow 40 --output-dir .quant-brain/csv-export
```

The export directory contains `report.json`, `prices.csv`, `equity.csv`, and `trades.csv`. The JSON report includes parameters, assumptions, source, date range, equity history and executed fills. Run `python -m quant_brain.cli.workbench --help` for commands.

## Five-minute workflow

1. **Open the synthetic experiment.** Check the source banner, price series, moving averages, RSI and volatility. Inspect the OHLCV table to see the exact inputs.
2. **Inspect execution timing.** A daily-close signal can first trade at the following bar's open. Compare the fill ledger with the equity curve, costs and drawdown. An open final position is valued at the final close.
3. **Change an assumption.** Increase modeled costs or change one moving-average window. Compare the result without treating repeated tuning on the same history as out-of-sample validation.
4. **Save and compare.** Save both parameter sets in SQLite and compare their summaries. Download the JSON evidence, including the source, parameters, assumptions, equity series and fills.
5. **Reproduce the result.** Run the CLI with the same inputs and parameters, or use the lightweight MCP server. All three interfaces use the same calculation engine.

Input validation, deterministic sample generation and explicit source labels make the experiment inspectable. Network requests are optional; provider failures remain visible and never substitute synthetic prices.

## Bring real daily prices

Choose **Upload price CSV** for a file you are entitled to use. The standard format is:

```csv
Date,Open,High,Low,Close,Volume
2025-01-02,100,104,99,102,12000
2025-01-03,102,105,101,103,14000
```

This tiny example illustrates the schema; the configured slow window needs substantially more observations. The parser also recognizes supported NSE historical and bhavcopy headers. Specify a symbol when a file contains several companies. A one-day bhavcopy is a cross-section, not enough history for a backtest; combine daily observations for the same instrument. Preserve a consistent price-adjustment basis and check corporate actions before interpreting results.

CSV dates must use `YYYY-MM-DD` or `DD-Mon-YYYY`. Numeric slash dates such as `01/11/2024` are refused because their month/day order is ambiguous; convert the entire column using the known source format before importing. The app never infers the order from individual rows.

Use [NSE reports](https://www.nseindia.com/all-reports), [financial results](https://www.nseindia.com/companies-listing/corporate-filings-financial-results), and [announcements](https://www.nseindia.com/companies-listing/corporate-filings-announcements) as primary sources, subject to their terms. [Screener.in](https://www.screener.in/) is linked for manual cross-checking; the workbench does not automate it.

**Yahoo history** is an optional network action. Choose a provider symbol such as `TCS.NS`, select a window, then click **Fetch history**. The provider returns adjusted daily OHLCV when available. A failed request is displayed as an error and never replaced with synthetic prices. Public feeds may be delayed, throttled or unavailable; fetching now does not establish a fresh trade timestamp.

[NSE's official MCP page](https://www.nseindia.com/nse-mcp) describes separate upstream services. The dashboard does not claim a working NSE MCP adapter. An upstream session probe during the October 2026 validation failed after initialization; use downloaded CSVs for a reliable demonstration. Kite Personal is not used as a free historical or realtime feed. Brokerage execution and Telegram delivery are outside this workbench.

## Use the local MCP server

The lightweight MCP entrypoint uses the same local calculation engine:

```sh
python -m quant_brain.mcp.workbench
```

It communicates over stdio; it is normal to wait for a client rather than print a human-readable prompt. Configure an MCP-compatible client with the absolute Python executable and script path on your machine:

```json
{
  "mcpServers": {
    "quant-brain-local": {
      "command": "/absolute/path/to/quant-brain-mcp/.venv/bin/python",
      "args": ["-m", "quant_brain.mcp.workbench"]
    }
  }
}
```

The lightweight server is separate from the full `src/quant_brain/mcp/server.py` catalog. The full project also contains financial-fact comparisons, bounded filing analysis and optional agent research. See [getting started](../ops/getting-started.md), [the filing workflow](filing-workflow.md), and [the research runtime](../ops/research-runtime.md). The existing Codex-powered research runtime requires its own installation/authentication and may incur inference costs; it is not needed for this demo. Hermes is not bundled or required.

## Model and data limits

The workbench's SMA strategy is an inspectable pandas/NumPy implementation. It does not install Backtesting.py, whose AGPL licensing differs from this project's MIT license. No Backtesting.py code is incorporated. Indicators and simulation run on the local machine; SQLite is the only database required.

The model uses long-only whole-share orders, next-bar opens, and a combined per-fill commission/slippage approximation. It does not model actual bid/ask spreads, market impact, taxes, partial fills, or exchange-specific order rules. Inspect the exported assumptions for the exact run. Buy-and-hold and strategy results share the supplied sample; parameter exploration here is not a validated investment strategy. Missing sessions, bad adjustment factors, corporate actions and delisted instruments can distort real-data results.

To use another local database location, set `QUANT_WORKBENCH_DB` before starting Streamlit. Default state lives in the ignored `.quant-brain/` directory. Keep private input files, exported research and credentials out of Git commits.

## Company research demos and units

The separate company research demos use a disposable temporary database by default:

```sh
python scripts/demos/demo_thesis_watch.py
python scripts/demos/demo_research_desk.py
```

A remote `--url` requires `--allow-synthetic-writes` because it persists invented facts and theses under the bearer token's owner. Use only a dedicated disposable database/owner. The research demo does not register filing watches for synthetic issuers. See [the Research Desk guide](research-desk.md) for server setup.

The company dashboard labels thesis thresholds and valuation amounts with their units and scales, then previews normalized engine inputs before saving. For example, a revenue threshold entered as `450` with scale `million` becomes `450000000` currency ones. Percentage changes remain percentages. Shares, net debt and market cap have explicit count or money scales. These conventions also apply when reproducing calculations through the MCP API, whose numeric amounts use the normalized units documented in [the tool reference](tools.md).
