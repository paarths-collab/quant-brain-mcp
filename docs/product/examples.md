# Example Prompts

Use these prompts after connecting your client with the [research runtime guide](../ops/research-runtime.md). The [tool reference](tools.md) lists exact arguments; [Architecture](../engineering/architecture.md) explains how the agents and calculation server work.

Research prompts below require the optional Codex runtime. Direct analysis prompts work without it.


## Agent research in Claude

> "Use Quant Brain to research TCS.NS in standard mode. Examine its latest available results, business risks, and valuation. Poll the job until it finishes, show its sources and observation dates, preserve disagreements, then give your own conditional judgment."

> "Run quick research comparing TCS.NS and INFY.NS. Separate facts from interpretations. If fresh data is missing, say what is missing instead of guessing."

> "Run deep research on RELIANCE.NS. Ask the skeptic to challenge the strongest argument and show which claims the auditor accepted or rejected. Explain what would change the conclusion."

> "Check the status of the research job you just started."

> "Cancel the research job you just started."

### The calls behind a research prompt

These are illustrative tool arguments, not fabricated research results. Pass the actual returned `id` into later calls; `<returned-id>` is a placeholder.

1. Call `start_research`:

   ```json
   {
     "question": "Assess TCS business quality and the risks in its latest available results. Show reporting dates and missing evidence.",
     "tickers": ["TCS.NS"],
     "depth": "standard"
   }
   ```

2. Call `get_research_status` with `{"job_id": "<returned-id>"}` periodically, for example every 5–10 seconds. Keep the same ID instead of submitting duplicate jobs. Honor HTTP `Retry-After` when rate-limited.
3. When status is `completed`, call `get_research_report` with the same argument. When it is `failed` or `cancelled`, explain the status and any error; there is no finished report to summarize.
4. If cancellation is requested, call `cancel_research` with the same argument.

```mermaid
sequenceDiagram
    participant U as User
    participant C as Claude
    participant M as Quant Brain MCP
    participant R as Codex research workflow
    U->>C: Research an NSE company
    C->>M: start_research(question, tickers, depth)
    M-->>C: Job ID and status
    M->>R: Run queued work
    loop While queued or running
        C->>M: get_research_status(job_id)
        M-->>C: Status and latest stage
    end
    alt Completed
        R-->>M: Report and review findings
        C->>M: get_research_report(job_id)
        M-->>C: Sources, claims, warnings, trace
        C-->>U: Judgment with uncertainties
    else Failed or cancelled
        C-->>U: Status and error, without invented findings
    end
```

A completed job does not imply a positive investment conclusion. `insufficient_evidence` is a valid result. Auditor checks are model reviews; execution records establish tool activity, not independent fact verification. Ask Claude to inspect cited sources and flag unknown quote freshness.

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
