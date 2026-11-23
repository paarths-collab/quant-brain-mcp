# Tool Reference

The release contract retains all 66 baseline names and adds 18 paired NSE/US
operations, the NSE-only `nse_load_results_history` and `nse_import_results_pages`, local `register_listings`, the nine user rule tools and four workflow tools, and an optional owner-scoped broker quote for a catalog of 101. The exact catalog and signatures are
specified in the [release contracts](../engineering/release-contracts.md); the
installed server's tool list is authoritative. Historical job control is retired,
while historical reads and the shared deterministic tools remain available. HTTP
requires a configured bearer token; records are scoped to the authenticated owner.

Common parameter: `period` — history window. One of `1d` `5d` `1mo` `3mo` `6mo` `1y` `2y` `5y` `10y` `ytd` `max`. Default `2y` unless noted.



`nse_broker_quote(broker, ticker)` retrieves an INR last-traded price from the caller’s configured Kotak or Zerodha account. Both support the RELIANCE demo. [Broker setup](../ops/first-research-demo.md#7-optional-reliance-quotes-from-kotak-neo-and-zerodha-kite)

## Discovery, catalog, document processing and operations

These eleven additions use the current owner scope and require the research desk
configuration. Feed discovery retains candidates for review; it does not prove
that a document or extracted fact is correct. Catalog coverage includes registered
companies only. Optional PDF processing dependencies and OCR must be installed
locally; OCR output requires review and is not automatically saved as facts.

| Tool | Purpose and key parameters |
| --- | --- |
| `configure_filing_feed` | Configure or disable an issuer's reviewed official RSS/Atom feed using `entity_id`, `entity_name`, `market`, `feed_url` and optional source settings. |
| `list_filing_feeds` | List the owner's feeds, optionally filtered by `entity_id`. |
| `discover_company_filings` | Fetch bounded candidates from a configured feed for `entity_id` and retain first-seen observations. |
| `lookup_listed_companies` | Search the official NSE or SEC listing directory by `market`, optional `query`, `limit`, `offset` and `refresh`; returns archived source metadata and cache status, not financial coverage. SEC access requires `QUANT_SEC_USER_AGENT`. |
| `register_companies` | Register 1–100 issuer metadata objects in the owner's catalog. |
| `search_companies` | Search and page the owned catalog, with optional `query`, `limit`, `offset` and `as_of`. |
| `screen_universe` | Screen a page of registered issuers using `rules` and `as_of`; missing facts remain unknown. |
| `preprocess_filing` | Locally repair a PDF or OCR selected pages from `entity_id` and `content_base64`, with original and derived provenance. |
| `get_preprocessed_filing` | Read preprocessing provenance and bounded review text using `processing_id` and optional page and offset. |
| `ingest_preprocessed_filing` | Import a retained rewritten PDF with `processing_id`, document metadata and `as_of` after explicit `reviewed=true`. OCR-only text is not automatically ingested. |
| `get_system_status` | Inspect model-neutral capabilities, database and owner-scoped worker health without exposing credentials or paths. |

See [self-host operations](../ops/selfhost-operations.md) for worker health and recovery.

## Thesis Watch

Facts and thesis tools are enabled by default; `QUANT_THESIS_ENABLED=0` explicitly disables them. No model account or market-data request is needed.
All records use the authenticated owner and `QUANT_RESEARCH_DB`. For a complete
walkthrough, evidence contract and supported periods see [Thesis Watch](thesis-watch.md).

| Tool | Parameters | Result |
| --- | --- | --- |
| `create_thesis` | Required `entity_id`, `title`, `hypothesis`, `assumptions` (1–20), `as_of` | Saved immutable definition under `thesis`, initially no checkpoints |
| `evaluate_thesis` | Required `thesis_id`, `observations` (0–20), `as_of` | `checkpoint` with rule results, coverage, arithmetic, evidence and changes; `duplicate` identifies an exact retry |
| `get_thesis` | Required `thesis_id`; `history_limit` default3, range1–10 | Definition, latest checkpoint, recent history, total and truncation flag |
| `list_theses` | `limit` default20, range1–100 | Owner's summary list, newest registered first |

Each assumption is `{id,label,baseline_fact_id,measure,operator,threshold}`.
`measure` is `value`, `pct_change` or `difference`; `operator` is `gte` or `lte`;
`threshold` is a decimal string in the measure's normalized units. Observations
are `{assumption_id,fact_id}` pairs referencing stored facts from `record_fact`
or `analyze_filings`. No automatic instrument aliasing or new data fetch occurs.
Annual, quarterly, instant and supported derived TTM evidence are accepted.
Rolling TTM comparisons retain overlapping-window warnings. Unknown or unavailable evidence remains unknown.
The hypothesis is caller-written context, not a narrative claim the engine verifies.

`holding` means all selected rules met; `breached` means at least one failed;
otherwise status is `incomplete`. Changes include new breaches, recoveries and
evidence that became unknown. All calculations use the immutable original
baseline. Show coverage and source warnings alongside status.

## Market-specific research operations

Each row exists with both `nse_` and `us_` prefixes. Resolve a listing before
using its listing ID for prices or its immutable issuer ID for financials. A
name search is discovery, not selection; resolve ambiguity explicitly. Issuer IDs
remain `IN:<legacy key>` or `US:<ten-digit CIK>`; do not rewrite them as tickers.

| Suffix | Arguments |
| --- | --- |
| `search_companies` | `query=''`, `limit=50`, `offset=0`, `refresh=False` |
| `resolve_company` | `query`, `exchange=None` |
| `get_quote` | `listing_id` |
| `get_history` | `listing_id`, `period='1y'` |
| `discover_company_filings` | `entity_id` |
| `sync_company_filings` | `entity_id`, `as_of=None`, `max_filings=8` |
| `get_company_financials` | `entity_id`, `as_of`, `basis='consolidated'`, `currency=None` |
| `get_readiness` | `entity_id`, `operation`, `metrics`, `as_of`, `period='annual'`, `basis='consolidated'`, `currency=None` |
| `compare_peers` | `entity_ids`, `metrics`, `as_of`, `period='annual'`, `basis='consolidated'`, `currency=None` |

Readiness operations are `company_review`, `peer_comparison`, and
`earnings_changes`; metrics must be explicit and nonempty. Discovery uses an
owner-configured feed and may return `configuration_required`. Listing coverage
does not establish filing or financial coverage. Search, resolution, discovery,
sync, financials, readiness and peer comparisons may persist cache or facts and
are blocked in read-only mode; quote and history are network reads. See the
[shared research skill](../../skills/quant-brain-research/SKILL.md) for workflows.

### `nse_load_results_history` and `nse_import_results_pages` (NSE only)

`nse_load_results_history(entity_id, max_documents=8, as_of=None, providers=None, compare=False)`
finds an issuer's past NSE Integrated Filing (Ind AS) results documents from the
recorded NSE feed index and any configured search providers, then imports them.
`nse_import_results_pages(entity_id, pages, as_of=None)` imports 1–12
`{url, content_base64?}` pages a client found. Both check the document type,
company name and NSE symbol before storing revenue, total profit for the period
and basic/diluted EPS. When fewer than four consolidated quarters are stored, the
result includes `client_search` guidance. Setup, provider settings and limits:
[Loading past NSE results](../clients/results-history.md).

### Your evaluation rules

`set_rules`, `add_rules` and `update_rules` create a draft (with `proposed_by` user or
assistant and an optional reason) that changes nothing until `accept_rules(draft_id)`;
`reject_rules(draft_id)` discards it. Clients that support MCP elicitation get a
yes/no dialog from the server instead. `get_rules(name=None, version=None)` lists sets,
versions, history and pending drafts. `evaluate_with_rules(entity_ids, as_of,
name="default", version=None)` applies the latest accepted version; rules support
`all_of`/`any_of` groups and `must`/`nice` tiers. `screen_companies` without `rules`
uses the saved `default` set. `evaluate_with_rules(..., rule_ids=[...])` runs only chosen rules. `delete_rules` and
`delete_rule_set` propose deletions that also need acceptance. Without saved rules a starter
draft is prepared. With `QUANT_RULES_DATABASE_URL` set, rules and workflows are stored permanently
in PostgreSQL. Rules may also use technical indicators (`rsi`,
`price_vs_sma`, `macd_histogram` and others) on the listing's confirmed price feed.
See [How Quant Brain works](how-it-works.md#4-your-rules).

### Saved workflows

`save_workflow(definition, name)`, `get_workflows(name=None, version=None)`,
`run_workflow(name, as_of=None)` and `get_workflow_runs(name, limit=10, run_id=None)`
store a versioned recipe of companies, rule set and steps (`load_history`,
`financials`, `evaluate_rules`, `compare_peers`, `theses`), run it deterministically
and keep each run's report with versions, hashes and changes since the previous run.
See [How Quant Brain works](how-it-works.md#5-saved-workflows).

## Historical research jobs

`start_research` and `cancel_research` retain their signatures as retired
compatibility stubs returning `legacy_runtime_retired`; they do not start or
cancel a worker. Cancellation checks ownership and does not claim a completed job
was cancelled. `get_research_status` and `get_research_report` remain owner-scoped
historical reads and do not initialize or recover a worker. Existing reports retain
their original provenance and historical verification basis. Before migration,
unfinished jobs can still display their stored state with an execution-retired
limitation; they do not resume. Migration details are in the release contracts.

## Fact tools

Five tools store typed financial facts and run deterministic arithmetic over them; the model requests a calculation by fact ID and the engine computes it or refuses with a typed error. Facts and deterministic filing/thesis workflows are enabled by default; set `QUANT_THESIS_ENABLED=0` to opt out. HTTP requires bearer authentication. These tools use the research database (`QUANT_RESEARCH_DB`). Facts, snapshots and calculations are scoped to the authenticated owner: another owner's fact or job returns the same `insufficient_evidence` error as an unknown ID. See the [fact contract](../engineering/fact-contract.md) for the objects and check order.

| Tool | Params | Returns |
|---|---|---|
| `record_fact` | `fact` object **required**, `snapshot` object, `job_id` | The stored fact view (as `get_fact`) with `recorded: true` |
| `get_fact` | `fact_id` **required** | `fact` (raw value/unit, scale, currency, period, basis, `available_at`, source locator), `snapshot`, `normalized_value`, `missing_reason` |
| `calculate_metric` | `operation` (`ratio` \| `difference` \| `pct_change`) **required**, `fact_ids` (exactly two) **required**, `as_of`, `fx_rates`, `fx_rate_source`, `fx_rate_as_of`, `job_id`, `save` (default true) | A calculation: `value` (decimal string), `output_unit`, `inputs` echoing each fact's original value and unit beside its normalized value, `checks_passed`, `warnings` |
| `compare_periods` | `old_fact_id`, `new_fact_id` **required**, plus the same optional params | `{"pct_change": ..., "difference": ...}` calculations |
| `get_run_evidence` | `job_id` **required** | Evidence, source retrievals and counts, claims, verification basis, execution trace, plus linked `facts`, `calculations` and `fact_coverage` |

**Recording is not verification.** `record_fact` validates shape, units and consistency, not truth against the source, so every fact is stored `extraction_status: "unverified"`; supplying `"verified"` is rejected. A fact without a source snapshot (`id` equal to `fact.source_id`, aware `retrieved_at`) is refused with `insufficient_evidence`. `value` is a decimal string in `scale` units (`ones`, `thousand`, `lakh`, `million`, `crore`, `billion`); floats are rejected. Keep the source's own number and unit in `raw_value`/`raw_unit`. A confirmed zero is a value (`"0"`); an unknown value is `null` and requires `missing_reason`, and is never read as zero. Facts are immutable per ID.

**`job_id`.** On `record_fact`, `calculate_metric` and `compare_periods`, `job_id` is a caller-chosen label that groups the fact or calculation for `get_run_evidence`; it is not verified to be an existing research job. Labels are stored under the caller's own owner scope, so linking to a nonexistent or another owner's job ID never exposes data to anyone else.

**Timestamps.** `as_of`, `fx_rate_as_of`, `available_at` and snapshot times are ISO-8601 with an explicit offset (`2025-05-11T00:00:00+05:30` or `...Z`); naive timestamps, date-only strings and values outside the supported range are rejected (`as_of` is normalized to UTC). With `as_of`, any fact not provably public by then (`available_at` later, or unknown) is refused with `not_available_as_of`.

**Currency.** Monetary operands in different currencies need explicit rates: `fx_rates` such as `{"USD->INR": "83.5"}` (decimal strings), with `fx_rate_source` and `fx_rate_as_of`. No rate is ever assumed, and inverse rates are not derived.

**Errors.** Contract refusals return `{"error": <message>, "code": <code>, "details": {...}}` with no value; `details` names the offending fact IDs. Codes: `basis_mismatch`, `period_mismatch`, `fx_required`, `not_available_as_of`, `insufficient_evidence`, `unit_mismatch`, `entity_mismatch`. The provider codes `provider_rate_limited`, `provider_auth_failed` and `provider_unavailable` are reserved: these tools configure no provider. Malformed input (invalid fact, wrong `fact_ids` count, unknown `operation`, naive timestamp, oversized input) returns `{"error": ...}` without `code`. Inputs are bounded: IDs at most 200 characters, strings at most 2,000, at most 200 values and 3 levels of nesting per object, at most 20 FX rates.

`get_run_evidence` report sections (`evidence`, `source_retrievals`, `retrieval_counts`, `claims`, `verified_claim_ids`, `verification_basis`, `execution_trace`, `warnings`) are `null` and `report_available` is `false` until the job is completed. Verification there is a model review, not independent confirmation.

---

## Trader workflow

### `get_quote`

Price snapshot for one or many tickers in a single call.

| Param | Type | Notes |
|---|---|---|
| `tickers` | `string[]` **required** | e.g. `["AAPL", "RELIANCE.NS"]` |

Returns per ticker: `last_price`, `previous_close`, `day_change_pct`, `day_range`, `52w_range`, `pct_of_52w_range`, `volume`, `volume_vs_3mo_avg`, `currency`, `exchange`. Top level: `as_of` and `fetched_at` are retrieval timestamps, **not quote observation timestamps**. `market_timestamp` is currently null and `freshness_status` is `unknown`. `timestamp_note` explains this distinction. `data_delay_note` describes approximate provider delays (including roughly 15 minutes for NSE/BSE), not a verified freshness guarantee. Web search is not a real-time quote feed. One bad ticker is reported in its own batch slot.

### `get_news`

Recent headlines via Yahoo Finance's aggregated feed (not a scraper).

| Param | Type | Notes |
|---|---|---|
| `ticker` | `string` **required** | |
| `limit` | `int` | default 8, max 25 |

Returns `articles[]` with `title`, `publisher`, `url`, `published_at`, `summary`.
If the ticker feed is empty or fails, a bounded Yahoo Search request checks for
articles explicitly associated with the same symbol. It does not substitute an
ADR or another listing. `status` distinguishes `ok`, `no_coverage` and
`unavailable`; inspect `fallback_used`, `source_attempts` and `warnings`.
Provider failure includes an `error` and means coverage is unknown. An empty
article list alone is not proof that a company has no news.

### `build_trade_plan`

Describe a historical risk scenario using a caller-supplied direction, notional
and risk percentage. The legacy tool name is retained for compatibility.

| Param | Type | Notes |
|---|---|---|
| `ticker` | `string` **required** | |
| `equity` | `number` **required** | user-supplied notional in the ticker's currency |
| `risk_pct` | `number` | caller-selected percentage used to calculate an arithmetic budget; default 1.0 |
| `direction` | `"long"` \| `"short"` | default long |
| `period` | period | default 1y |

Returns `ticker`, `currency`, the last observation date under `as_of`,
`reference_close`, a `historical_reference_level` derived from the swing/ATR rule,
`reference_method`, `distance_per_unit`, `distance_in_atr`, `atr_14`, and
`avg_daily_turnover_20d`. It echoes the caller's scenario under
`user_scenario_direction`, `user_notional` and `user_risk_pct`; `user_risk_budget`
is the notional multiplied by that percentage. `assessment_type` and `limitations`
explain the calculation's scope.

The public result provides no share count, allocation, order, entry/exit instruction
or target price. Reference levels describe historical distances; they are not
execution prices or loss limits. Daily data may be delayed, and gaps, slippage and
fees are not modeled by the distance calculation.

### `scan_watchlist`

The Sunday-evening tool: what did my list actually do?

| Param | Type | Notes |
|---|---|---|
| `tickers` | `string[]` **required** | your watchlist |
| `period` | period | default 1y |

Per name: `last_close`, `day_change_pct`, `gap_pct`, distance from 20/50/200-DMA and the 52-week high, `atr_pct`, `volume_vs_20d_avg`, and `rules_fired` from: `near_52w_high`, `volume_spike`, `crossed_above_200dma`, `crossed_below_200dma`, `at_20dma`, `gapped_over_1atr`. Sorted by the number of matching historical rules; this is not an action ranking. Failed tickers land in `failed`, never break the scan.

### `price_alert`

Persistent, one-shot price alerts stored in Postgres. See [Price Alerts](../ops/price-alerts.md) for the full pattern.

| Param | Type | Notes |
|---|---|---|
| `action` | `"set"` \| `"list"` \| `"delete"` \| `"check"` **required** | |
| `ticker` | `string` | for `set` |
| `level` | `number` | for `set` |
| `direction` | `"above"` \| `"below"` | for `set` |
| `alert_id` | `int` | for `delete` |
| `note` | `string` | optional context, echoed back when the alert fires |

`check` fetches current prices for every active alert and returns `triggered[]` + `still_watching`. Fired alerts deactivate (one-shot) so they never spam.

---

## Indicators — 6 grouped tools, 38 indicators

Every tool takes `ticker` (**required**), optional `indicators` subset, and `period`. Each indicator returns its last 10 values. One failing indicator degrades to an error in its own slot; the rest still compute.

| Tool | Indicators |
|---|---|
| `analyze_momentum` | rsi · macd · roc · cci · stoch · stochrsi · tsi · willr |
| `analyze_technical_levels` | sma · ema · hma · kama · ichimoku · supertrend · vwap · vwma |
| `analyze_trend` | adx · aroon · chop · psar · vortex · zigzag |
| `analyze_volatility` | atr · bbands · donchian · kc · stdev · ui |
| `analyze_volume` | obv · cmf · mfi · ad · pvt |
| `analyze_statistics` | log_return · zscore · skew · kurtosis · entropy |

Example call shape:

```json
{ "ticker": "RELIANCE.NS", "indicators": ["rsi", "macd"], "period": "5y" }
```

CCI uses the project's own implementation; see [Architecture](../engineering/architecture.md).

---

## Portfolio

### `generate_optimized_verdict`

Fit portfolio weights on a chronological training split, evaluate the frozen weights on the later holdout, and report descriptive risk diagnostics. The split is 70/30 with at least 126 training and 63 holdout observations; insufficient histories return an error. The legacy tool name is retained. Its labels describe historical Sharpe, not suitability or an investment action. A single holdout is not a forecast or a full walk-forward study.

| Param | Type | Notes |
|---|---|---|
| `tickers` | `string[]` **required** | mixed US + India supported |
| `amount` | `number` | notional for capital-at-risk figures; default 10 000 |
| `optimize_type` | enum | `mvo` (default) · `hrp` · `max_sharpe` · `min_volatility` · `black_litterman` · `cvar` · `semivariance` |
| `period` | period | default 2y |

The default `mvo` mode maximizes Sharpe using estimates from the training data.
When no asset's estimated expected return exceeds the optimizer's risk-free rate,
max-Sharpe is undefined; `mvo`, `max_sharpe` and `black_litterman` then return
minimum-volatility weights and say so in `optimization_note` (otherwise `null`).
`black_litterman` uses an equal-weight equilibrium prior with historical mean
returns as uncertain views. Choose a method for the research question and inspect
the returned note, error or limitations.

Returns `historical_weights`, `weight_basis`, split dates and methodology under
`validation`, `backtest_metrics` (return, Sharpe and drawdown), and
`portfolio_intelligence` with per-ticker and weight-blended historical diagnostics.
`requested_tickers`, `included_tickers` and `excluded_tickers` preserve partial
coverage and per-ticker errors. `fx_note` discloses unmodeled currency risk.
`assessment_type` and `limitations` describe the research scope and omitted costs.

The compatibility fields `backtest_verdict`, `final_verdict` and
`strategic_verdict` carry the same holdout-based label:
`HIGH_HISTORICAL_SHARPE` (>1.2), `MODERATE_HISTORICAL_SHARPE` (>0.7 and ≤1.2),
`LOW_HISTORICAL_SHARPE` (≤0.7), or `UNAVAILABLE_HISTORICAL_SHARPE` for an
undefined result. Full-history risk and alpha diagnostics cannot upgrade this
label. Frozen training weights are historical experiment inputs, not proposed
allocations for the current market.

`risk_assessment` contains `status` (`available` or `unavailable`), `reason`,
`one_day_var_95_pct`, `one_day_var_95_amount`, `risk_flags`, and `var_coverage`.
When VaR is available, the legacy `capital_plan` field is
`NOT_PROVIDED_RESEARCH_ONLY`. When unavailable, it is
`UNDETERMINED_RISK_UNAVAILABLE` and both VaR values are null. No capital deployment
plan is returned. The amount is a historical VaR estimate for the caller's
notional; it is not a maximum possible loss.

`var_coverage` identifies `tickers_used`, `tickers_analyzed` and `weight_share`.
Missing risk remains unavailable, and `reasoning` discloses incomplete coverage.
In `portfolio_intelligence.blended`, VaR, beta, alpha and R² each use only the
tickers reporting that metric, with weights renormalized; `metric_coverage`
lists those inputs. A metric with no observations is null, while a measured
zero remains zero. `factor_exposure` is `UNKNOWN` if alpha is unavailable.

---

## Backtests

All seven strategy tools use completed-bar signals and fill at the following
bar's opening price, with a 0.1% fee per order, no modeled slippage and
closing-price valuations. The returned `execution` object records these
assumptions. Undefined statistics are null; invalid parameters and insufficient
indicator/execution history produce explicit errors instead of a no-trade
performance claim. These conventions apply to strategy tools below; the
portfolio optimizer has its separately documented holdout methodology.

All take `ticker` (**required**) and `period` (default 2y). Fees of 0.1% per trade are applied. Returns include total return, Sharpe (252-day annualized), win rate, max drawdown, and trade count.

| Tool | Strategy | Extra params |
|---|---|---|
| `backtest_macd_momentum` | MACD crossover gated by EMA-200 trend filter | — |
| `backtest_macd_trend_follower` | MACD crossover | `fast=12` `slow=26` `signal=9` |
| `backtest_rsi_mean_reversion` | buy RSI < lower, sell RSI > upper | `length=14` `lower=30` `upper=70` |
| `backtest_mean_reversion_rsi_bb` | RSI + Bollinger Band confluence | `rsi_lower=30` `rsi_upper=70` |
| `backtest_sma_crossover` | fast/slow SMA cross | `fast=50` `slow=200` |
| `backtest_trend_crossover` | trend-filtered crossover | `fast=50` `slow=200` |
| `backtest_volatility_breakout` | Donchian-style breakout (bands shifted 1 bar — no lookahead) | `length=20` |

---

## Intelligence

### `analyze_sector_intelligence_tool`

| Param | Type | Notes |
|---|---|---|
| `market` | `"india"` \| `"us"` | default india |
| `timeframe` | `string` | default 1y; any supported period (`1d`…`10y`, `ytd`, `max`) or the aliases `1m`, `3m`, `6m`, `1yr`, `12m`, `24m`, `60m`, `120m`. Anything else is an error, not a silent default. |

Ranks sectors (8 Indian / 6 US) by a z-scored composite of risk-adjusted return, momentum, and drawdown. Includes a correlation matrix, per-sector `last_observed_date` / `is_stale` flags, and a `data_freshness_note` when index feeds lag.

### `find_sector_stock_pipeline_tool`

| Param | Type | Notes |
|---|---|---|
| `market` | `"india"` \| `"us"` | default india |
| `top_n_sectors` | `int` | default 3; 1–10 |
| `top_n_stocks` | `int` | default 3; 1–10 |

Returns historical sector rankings and stock-screen scores from alpha, beta, Sharpe and regime inputs, a descriptive `strategy` rule, and a `data_trace` of every fetch. The `verdict` is `MATCHING_HISTORICAL_SCREEN` or `NO_MATCHING_HISTORY`. These fields report matches within the sampled history, not an entry instruction or a recommendation for future returns.

### `get_company_profile`

| Param | Type | Notes |
|---|---|---|
| `ticker` | `string` **required** | |

Business summary, sector/industry, valuation ratios, market cap (₹ Cr for Indian names), dividend yield, 52-week range.

---

## Charts

All three take `tickers` (`string[]`, **required**), `amount` (default `10000`), `market` (default `"us"`), `company_ticker` (default empty), and `timeframe` (default `"2y"`, any supported period; it also sets the optimizer history window). Set `market: "india"` for Indian-market charts.

| Tool | Output |
|---|---|
| `generate_chart_pack` | full chart suite as Plotly JSON (for clients that render data) |
| `generate_charts` | summary + charts rendered as PNG images inline |
| `plot_charts` | alias of `generate_charts` for natural phrasing |

## Filing tools

`inspect_filing(document, comparisons, as_of)` parses supported Indian Ind-AS XBRL or annual and bounded interim statement PDFs, or US SEC companyfacts/inline-XBRL documents and performs guarded comparisons without writes. `analyze_filings(documents, comparisons, as_of, question)` saves an owner-scoped completed run. Read the [filing workflow](filing-workflow.md) for exact document fields, selectors, supported formats, CLI examples, publication-time rules and extraction limits. For PDF currency symbols that cannot be extracted as text, an operator can confirm `currency_hint` as `INR` or `USD` after inspecting the source; missing currency is otherwise refused, and a source conflict is refused. These tools use no LLM. Facts remain unverified; source extraction is not an independent audit.

`review_filing_earnings(document, company_type, as_of)` saves an annual earnings checklist for an explicitly asserted non-financial profile, with source-linked flags and partial-coverage reporting. Financial profiles are refused by this generic checklist. See [use case and limits](trader-use-case.md).

## Company research tools

These fourteen tools are enabled by default (set `QUANT_THESIS_ENABLED=0` to opt out) and operate on the authenticated owner's data. Use timezone-aware, nonfuture ISO timestamps for `as_of`; source facts remain unverified. See [Research Desk](research-desk.md) for setup, period and provider limits.

| Tool | Parameters and behavior |
| --- | --- |
| `get_company_financials` | **`entity_id`, `as_of`**; optional `basis` (default `consolidated`), `currency`. Returns available financial rows, aligned comparisons, TTM and warnings. |
| `ingest_company_filings` | **`documents`, `as_of`**; 1–3 documents using the existing [filing document schema](filing-workflow.md). Saves supported facts and updates matching owned theses. |
| `sync_company_filings` | **`entity_id`**; optional `as_of` (omit for live refresh), `max_filings` (default 8, maximum 12), `allow_cached` (default false), and `max_cache_age_hours` (default 24, range 1–8760). Checks recent SEC filings for a US CIK, configured document links and any configured issuer feed. SEC access needs `QUANT_SEC_USER_AGENT`. Cached replay is explicit, labelled and cannot by itself create a new thesis checkpoint. |
| `configure_filing_sources` | **`entity_id`, `documents`**; replace the owner’s list with up to four reviewed official HTTPS document URLs using the filing document schema including required `available_at` and `expected_period_end`. An empty list removes links. Report period and pinned document hash must match; revised content requires reviewed, updated metadata. These links do not discover new issuer URLs. |
| `get_filing_source_status` | **`entity_id`**. Returns configured links, latest check, last live success, stored fact count, latest reported period and warnings. |
| `get_filing_original` | **`entity_id`, `archive_id`**. Verifies retained bytes and returns archive metadata, hash and byte count; it does not return the bytes. Use the local export CLI described in [filing reliability](../ops/filing-reliability.md). |
| `watch_company_filings` | **`entity_id`, `thesis_id`**; optional `interval_minutes` (default 60, range 15–10080). Registers a watch; a separate worker or poll must run. |
| `poll_filing_watches` | **`as_of`**. Claims and checks up to three due watches for this owner. |
| `list_filing_watches` | No parameters. Lists this owner's watches and results. |
| `screen_companies` | **`entity_ids`, `as_of`**, optional `rules` (omit to use your saved `default` rule set). Up to 25 entities and 20 rules. Rule shape: `{id, metric, operator, threshold, period, basis, currency}`; `operator` is `gte` or `lte`, threshold is a decimal string, and period is `annual`, `quarterly`, `ttm` or `instant`. Period, basis and currency are optional where applicable; monetary and per-share values require currency. |
| `compare_peers` | **`entity_ids`, `metrics`, `as_of`**; optional `period` (default `annual`), `basis` (default `consolidated`) and `currency`. Up to 25 entities and 20 metrics; reports source and period warnings. |
| `valuation_scenarios` | **`entity_id`, `base_fact_id`, `shares_outstanding`, `net_debt`, `scenarios`, `as_of`, `cash_flow_basis`**; optional `market_cap`, `ocf_proxy` (default false). Scenario: `{name, growth_rate, discount_rate, terminal_growth, years}`; rates are decimal fractions, years defaults to 5. FCFF or FCFE must be explicit. |
| `record_guidance` | **`entity_id`, `metric`, `period_start`, `period_end`, `lower`, `upper`, `kind`, `scale`, `currency`, `basis`, `source`, `statement`, `as_of`**. Source shape: `{snapshot: SourceSnapshot, locator: string}` with known publication time. |
| `review_guidance` | **`entity_id`, `as_of`**. Matches saved ranges with exact-period actuals and reports met, missed, unknown or not due. |

For example, a screen rule for a maximum instant debt-to-equity ratio is `{"id":"debt","metric":"debt_to_equity","operator":"lte","threshold":"1","period":"instant","basis":"consolidated","currency":"USD"}`. Monetary thresholds use normalized currency ones; per-share thresholds use currency per share. No automatic currency conversion is performed.

### Valuation amount units

For `valuation_scenarios`, `shares_outstanding` is a plain share count;
`net_debt` and optional `market_cap` use currency ones in the base cash flow's
currency. The cash flow fact retains its declared scale and is normalized by
the engine. The dashboard's scale controls convert displayed amounts to these
API units before calling the tool. Enterprise value, equity value and per-share
outputs are results of the caller's scenarios, not observed fair values, price
targets or forecasts.


## Local-first provider policy

`register_listings(listings)` adds 1–100 owned **user-supplied, unverified** listings
without a directory download. Each item supplies `exchange` (NSE/NYSE/NASDAQ),
`symbol`, `entity_id` (IN:key or US:ten-digit-CIK), and `security_type="EQUITY"`.
Optional fields: `name`, `currency`, `source_url`, `security_id`, `share_class`.
Registration cannot overwrite a provider-confirmed identity or remap an existing
issuer/security. It is an atomic owner-scoped write and is denied in read-only mode.

`nse_search_companies` searches this local catalog by default. `refresh=True`
requests bounded Yahoo discovery only when the optional provider is installed and
`QUANT_YFINANCE_ENABLED=1`. Candidates are not automatically registered.
`nse_resolve_company(query, exchange=None, refresh=False)` returns local identity
without external verification. With explicit Yahoo opt-in, an unknown exact symbol
can be corroborated; `refresh=True` rechecks an existing listing. Names, exchanges
and securities are never guessed or retried through another market. Provider
metadata is labeled Yahoo-reported, never official NSE verification.

Local financial/readiness/peer tools work with declared listings and owned imported
facts. Price/history tools require provider-confirmed, sufficiently recent identity
and an enabled Yahoo provider. Missing observations stay unavailable. US resolution
also supports local registered listings when Yahoo is disabled; SEC directory
search is optional and requires contact configuration (or explicit refresh).

See [local setup](../clients/local-research.md). The compatibility tool
`lookup_listed_companies` still provides explicitly requested official directory
access subject to source permission; it is not part of the default local workflow.
