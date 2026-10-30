# Free data sources and integration boundaries

The local workbench uses pandas, NumPy, Streamlit and SQLite. Its sample data is
deterministically generated and visibly labelled synthetic. No cloud model or
subscription is necessary. Uploaded files and saved runs stay on the machine
running the app. Keep the default loopback binding for personal use.

## Prices

- **CSV import:** download daily OHLCV data you are permitted to use, then upload
  it. Standard headers and supported NSE historical/UDiFF column names are
  normalized and validated. A single-day bhavcopy is a market snapshot; combine
  enough trading days for one symbol before running a historical strategy.
- **NSE reports:** the [official reports page](https://www.nseindia.com/all-reports)
  supplies downloads. Legacy CM bhavcopy CSV formats were discontinued in July
  2024; current downloads include CM-UDiFF Common Bhavcopy Final ZIP. Extract the
  CSV first. Raw bhavcopy prices are not adjusted for corporate actions; splits,
  dividends and missing sessions can distort returns. The app does not repair
  those events or establish exchange-calendar completeness.
- **Yahoo Finance:** the optional dashboard download uses yfinance with adjusted
  daily OHLC data. It is a third-party research feed, subject to its provider's
  availability and terms. A fresh download is not a verified real-time quote.
  Failures remain visible; the app does not replace a failed live request with
  synthetic prices.

## Official NSE MCP

The [NSE MCP page](https://www.nseindia.com/nse-mcp) documents these external
Streamable HTTP servers with no authentication:

| Server | Endpoint |
| --- | --- |
| Historical bhavcopy | `https://mcp.nseindia.in/bhavcopy/cm/mcp` |
| CM market | `https://mcp.nseindia.in/cmmkt/mcp` |

NSE advertises five years of daily bhavcopy history and CM market data delayed
about 1–3 minutes. Its stated use is educational/informational and noncommercial;
free access does not grant redistribution or commercial-use rights. Review the
current source terms before use.

These are external sources, **not built-in working feeds in this release**.
During the 28 October 2026 integration check, historical-server initialization
returned HTTP 200, but subsequent requests returned HTTP 404 “Session not found”;
the standard Python MCP client reported “Session terminated.” This may be a
temporary upstream issue. The project therefore relies on CSV import and the
explicit optional Yahoo download for the current demo, and does not claim a
successful NSE MCP data fetch.

## Disclosures and fundamentals

Use [NSE financial results](https://www.nseindia.com/companies-listing/corporate-filings-financial-results)
and [NSE announcements](https://www.nseindia.com/companies-listing/corporate-filings-announcements)
to find primary disclosures. The extended backend's [filing workflow](filing-workflow.md)
accepts supported official documents or uploads, records source locations and
typed financial values, and refuses unsupported or ambiguous comparisons.

[Screener.in](https://www.screener.in/) is a manual cross-check link. This project
does not scrape it or assume permission to automate its website.

## Models, alerts and brokers

- The workbench and deterministic filing calculations need no model. Any MCP
  client can use the workbench stdio tools. A local model is an operator choice;
  the optional existing Codex research runtime requires separate access. Hermes
  is not bundled or required.
- SQLite saves runs locally. Existing extended-backend price alerts need their
  documented database and polling setup. Telegram delivery is not implemented.
- [Kite Personal](https://support.zerodha.com/category/trading-and-markets/general-kite/kite-api/articles/what-are-the-charges-for-kite-apis)
  is free for account/order APIs but excludes historical and real-time data.
  The documented Connect plan is ₹500 per app per month for those feeds, subject
  to current offers. The project needs neither plan and submits no broker orders.

The small workbench backtester is implemented directly with pandas/NumPy so its
fill timing and costs are inspectable. [Backtesting.py](https://github.com/kernc/backtesting.py)
is an optional alternative, licensed AGPL-3.0; it has not been added to this
MIT-licensed project. The extended backend retains its existing VectorBT tools.

Source access and pricing above were checked against the linked official pages
on 28 October 2026. Software/data availability may change independently of the
repository.
