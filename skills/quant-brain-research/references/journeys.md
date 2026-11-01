# Research journeys

Use the same `nse_` or `us_` prefix throughout a market journey. Search with
`search_companies`, then `resolve_company`; select among ambiguous candidates
explicitly. Keep the returned listing ID for `get_quote`/`get_history` and the
immutable issuer ID (`IN:<legacy key>` or `US:<ten-digit CIK>`) for financial
operations. A listing match does not establish financial coverage. Never guess
another market or conflate share classes.

Choose explicit nonempty metrics, an aware `as_of`, period, basis and currency.
Pass those choices consistently to readiness and later calls; currency comes from
evidence, not the market prefix. Respect status, missing inputs and next actions.
Search and resolution can archive cache; discovery, sync, financials, readiness
and peers can persist data. Read-only mode blocks these operations; do not work
around it. Quote and history are network reads. Discovery uses configured feeds
and may require configuration; it is not a guarantee of filing acquisition.

## Company review

1. Search and resolve. Call `get_readiness` with `operation='company_review'`.
2. If needed and authorized, use `discover_company_filings` and
   `sync_company_filings`, or explicit supported evidence ingestion, then recheck
   readiness. Keep source and extraction warnings.
3. Call `get_company_financials` with the same issuer, cutoff, basis and currency.
   Review evidence for current and comparable prior periods. State missing growth
   and coverage instead of inferring values.

## Peer comparison

Resolve each issuer. Call `get_readiness` for each with
`operation='peer_comparison'`, the same metrics, cutoff, period, basis and
currency. Call `compare_peers` with those issuer IDs and matching parameters.
Show missing or incompatible cells and source references; do not silently convert
currencies or compare inconsistent definitions or periods.

## Earnings changes

Resolve the issuer; use supported import/sync when needed and authorized. Check
`get_readiness` with `operation='earnings_changes'`, then
`get_company_financials`. Compare aligned current and prior typed facts using
shared `compare_periods` and their fact IDs for year-over-year changes. Preserve
warnings and unavailable comparisons. Quarterly and TTM requests use typed
operations: YTD is not a quarter; TTM requires four contiguous compatible
additive quarters. Never sum balances, ratios or per-share values, and preserve
corporate-action restrictions.

## Conditional valuation and thesis

Only use `valuation_scenarios` when a compatible base fact, explicit FCFF/FCFE
basis, shares, net debt and user-specified scenario assumptions are available.
Do not invent inputs or describe the result as observed fair value. Only use
`create_thesis`/`evaluate_thesis` when the user requests tracking, compatible
baseline/observation fact IDs and thresholds exist, and writes are authorized.
Explain `holding` as the stored rule status, not an investment recommendation.

## Optional web discovery and inspectors

Create an owned research run before `search_web` and `fetch_web_source`. Treat
search snippets as leads; check original company documents and exact periods,
units and basis before recording sourced facts. Wikipedia fallback is narrower
than web search, and cache fallback is stale. Never convert either label into a
claim of live verified financial evidence. Do not substitute companies or bypass
exchange permissions when a source is blocked.

Use `inspect_calculation` to review saved raw/normalized inputs, formula/version,
checks and source evidence. `attach_research_evidence` freezes existing owned
facts/calculations into the run but does not prove they came from fetched pages.
`inspect_research_run` exposes frozen text passages and recorded workspace actions;
it does not reveal assistant reasoning or guarantee the final narrative. Show
missing/truncated/unverified source coverage and preserve original retrieval times.
