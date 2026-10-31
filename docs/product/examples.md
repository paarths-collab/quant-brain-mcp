# Example research requests

Connect an installed MCP using the [client guide](../clients/mcp-clients.md).
Quant Brain uses deterministic tools; interpretation stays with the caller's assistant.
The [research skill](../../skills/quant-brain-research/SKILL.md) describes the three first-release journeys.

## Company review

> Review this NSE company's annual revenue, net income and operating cash flow. Show
> comparable prior-year results, sources and missing inputs.

Use `nse_search_companies` and `nse_resolve_company` to establish the exact listing and
issuer, then `nse_get_readiness` with `operation="company_review"` and explicit raw
financial metrics, reporting period, basis and cutoff. Obtain permitted missing sources
only within the user's request. Read `nse_get_company_financials`; report unsupported
comparisons as gaps. A directory entry is not financial coverage.

## Peer comparison

> Compare these supported US companies' revenue growth and net margins. Keep reporting
> periods explicit and do not compare incompatible definitions or currencies.

Resolve each listing with `us_resolve_company`, check `us_get_readiness` using
`operation="peer_comparison"`, then call `us_compare_peers` with the resolved issuer IDs
and requested metrics. Preserve unknown peers and compatibility warnings. Ratios such
as `net_margin` use the existing peer engine; company-review changes currently require
raw annual or quarterly duration metrics with comparable prior-year facts.

## Earnings changes

> What changed in this company's latest comparable reported quarter versus last year?

Use the appropriate market's `get_readiness` operation `earnings_changes` with
`period="quarterly"`. The result includes calculation inputs and prior-year comparison
when supported. Use `get_company_financials` for the wider history, including separately
labeled QoQ/YoY and supported TTM results. YTD is never silently substituted for a quarter.

## Historical reports

`get_research_status` and `get_research_report` read previously stored reports without
starting a worker. Preserve their original verification labels. `start_research` and
`cancel_research` are retired compatibility controls, not new research workflows.

## The daily loop

```mermaid
flowchart LR
    A["🔍 scan_watchlist<br/><i>what moved?</i>"] --> B["📰 get_news<br/><i>why did it move?</i>"]
    B --> C["📐 build_trade_plan<br/><i>what are the reference distances?</i>"]
    C --> D["🔔 price_alert<br/><i>store my levels</i>"]
    D -->|scheduled check finds a crossing| C
```

## One-liners

> *"What's RELIANCE trading at?"*

> *"Any news on HINDALCO?"*

> *"Is TCS overbought?"*

> *"Where is AAPL relative to its 200-day moving average?"*

## The Sunday scan

> *"Scan my watchlist — RELIANCE, TCS, HDFCBANK, HINDALCO, SUNPHARMA — and tell me which names actually did something this week. For anything interesting, check the news too."*

## Historical risk scenarios

> *"Show HINDALCO.NS historical swing/ATR reference distances using ₹2,00,000 notional and a caller-selected 1% budget. Include source dates and limitations."*

> *"Use a short-direction scenario and a 2% arithmetic budget. Explain the changed reference distance."*

> *"Show NVDA historical ATR, reference distances and average daily turnover using a $25,000 notional. Do not infer an order size or market impact."*

## Price alerts

> *"Alert me if RELIANCE drops below ₹1,270 — that's my stop."*

> *"What alerts am I watching?"*

> *"Delete alert 3."*

Alerts are stored, but the server does not send proactive messages by itself. A separately configured scheduler must call `price_alert` with `action: "check"` and deliver notifications. See [Price Alerts](../ops/price-alerts.md).

## Strategy validation

> *"Does a 50/200 SMA crossover actually beat buy-and-hold on TCS? Test it over 5 years."*

> *"Backtest RSI mean reversion on HDFCBANK with 25/75 thresholds instead of the defaults."*

> *"Compare MACD momentum vs volatility breakout on RELIANCE over 10 years — which held up better and why?"*

## Historical portfolio experiments

> *"Fit CVaR weights for INFY.NS, TCS.NS and HCLTECH.NS on the training period, then show holdout dates, drawdown and limitations. Use ₹5,00,000 only as the diagnostic notional."*

> *"For the same tickers, compare the historical max-Sharpe and HRP weights and holdout outcomes."*

> *"Show the historical portfolio diagnostics for INFY, TCS and HCLTECH over five years, including missing risk metrics and unmodeled costs."*

## Historical sector comparisons

> *"Which Indian sector has the best risk-adjusted performance over the last year? Show the correlation matrix too."*

> *"Show which Indian sectors and stocks match the historical screen, then backtest MACD on a selected match. Report reference distances using ₹3,00,000 notional and a caller-selected 1% budget."*

That prompt combines a historical sector/stock screen, a backtest and a risk scenario. Add `get_news` when you also want recent headlines; each stage should disclose its inputs and dates.

## Charts

> *"Chart RELIANCE over 2 years with the full institutional pack."*

> *"Plot portfolio diagnostics for AAPL, MSFT, GOOG."*

## Power-user notes

- Indicator, strategy, portfolio, watchlist, and trade-plan tools use `period`. Charts and sector intelligence use `timeframe`; quote, news, profile, alert, and research job tools do not take `period`.
- Indicator tools take subsets: *"just RSI and MACD"* avoids computing all eight.
- Mixed US + India portfolios work; the result includes an `fx_note` reminding you currency risk isn't modeled.
- Ask *"why?"* after any result and request its actual tool inputs, reporting period, and calculation method. Missing information must remain explicit.
- Quote `as_of`/`fetched_at` fields record retrieval time; they do not establish when the market price was observed.
- `build_trade_plan` is a legacy name for the public historical risk-scenario tool. It reports reference distances and the caller-defined budget, without share counts, orders, targets or a maximum-loss claim.
