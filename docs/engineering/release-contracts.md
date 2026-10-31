# Model-free release contracts v1

Design baseline: `989e56d66b06a0804d128fd4a17560089c3fd466`. Contract version: `1.0`.
This is the P0 implementation contract, not evidence that migrations, live sources,
client journeys or release checks have passed. P2 executes migration; the integration
owner owns shared schemas, registration and the final catalog. Package version is
`1.1.0` for the candidate; retain compatibility names for the entire 1.x series.
Removal in a later major version requires a separate reviewed migration.

## Catalog and compatibility

Keep all 66 baseline names registered. Keep their argument shapes and useful result
fields; additive metadata is allowed. `start_research` and `cancel_research` are
retired compatibility stubs, returning `legacy_runtime_retired`, never starting or
initializing a worker. `cancel_research` checks ownership before returning historical
state; an absent or foreign job has the same not-found outcome. It must not imply
that a completed job was cancelled. Historical report/status reads are retained.
All other deterministic capabilities remain available subject to their explicit
source, identity, evidence and numerical restrictions below. An unavailable result
for unsupported inputs is not permission to make the whole retained tool a stub.

Add exactly these nine operations for each prefix `nse_` and `us_`:

| Suffix | Public arguments | Implemented service route |
| --- | --- | --- |
| `search_companies` | `query='', limit=50, offset=0, refresh=False` | Owned local catalog; explicit optional provider discovery |
| `resolve_company` | `query, exchange=None` (NSE also `refresh=False`) | Local identity or explicitly enabled provider; candidates on ambiguity |
| `get_quote` | `listing_id` | Listing-specific quote provider |
| `get_history` | `listing_id, period='1y'` | Listing-specific adjusted daily history |
| `discover_company_filings` | `entity_id` | Existing owner-configured official feed discovery |
| `sync_company_filings` | `entity_id, as_of=None, max_filings=8` | Existing configured source ingestion/sync |
| `get_company_financials` | `entity_id, as_of, basis='consolidated', currency=None` | Existing `CompanyFinancials` |
| `get_readiness` | `entity_id, operation, metrics, as_of, period='annual', basis='consolidated', currency=None` | Shared task-specific coverage evaluation |
| `compare_peers` | `entity_ids, metrics, as_of, period='annual', basis='consolidated', currency=None` | Existing comparable-facts engine |

The local-first amendment adds owner-scoped `register_listings(listings)`; default NSE resolution no longer downloads an exchange directory. User-supplied identity is explicitly unverified and cannot authorize a price lookup. Yahoo is an optional dependency and is disabled unless `QUANT_YFINANCE_ENABLED=1`. This supersedes earlier mandatory directory language below.

The release target is 85 names, but verification compares the exact catalog fixture,
not merely its size. Do not add paired profile/news/sector/strategy endpoints without
implemented source coverage. Preserve those existing tools with disclosed scope.
The adjacent JSON fixture lists every baseline disposition, signatures, expected
new names and enforced policy. Signature snapshots are Python source signatures;
protocol JSON Schemas must additionally be checked against the installed server.

## Identity and strict market routing

`entity_id` remains the issuer key: preserve existing `IN:<legacy key>` and
`US:<ten-digit CIK>` byte for byte. The legacy issuer key may resemble a ticker;
this is not justification to rewrite it after a rename. Financial facts, theses,
guidance and feeds remain issuer-bound and owner-scoped.

Add separate listing records with `schema_version`, `listing_id`, `entity_id`
(nullable if unresolved), `market` (`NSE` or `US`), `country` (`IN` or `US`),
`exchange` (`NSE`, `NYSE`, `NASDAQ`), `symbol`, `security_id` (nullable),
`share_class` (nullable), `security_type`, `provider_symbols`, `source`, and
`identity_status` (`resolved`, `unresolved`, `ambiguous`). Legacy country code
`IN` remains valid in existing issuer APIs; it is not an exchange identifier.
A local listing key such as `NSE:EXAMPLE`, `NASDAQ:EXM.A` or `NYSE:EXM.B`
is an application identifier, never an asserted ISIN/CUSIP/FIGI. Source identifiers
are recorded only when actually supplied. The integration API is `ListingStore(path=None)`
with `put(owner, listing)`, `get(owner, listing_id)` and
`search(owner, market, query="", limit=50, offset=0)`. Its normalized record uses
`source_url` and `retrieved_at` as provenance, nullable `currency`, and
`security_type="EQUITY"`; additional source security identifiers remain optional. Do not infer share class merely from a
punctuation convention or assign a CIK as a security identifier. Provider mappings
are explicit, e.g. an evidenced `EXM.B` -> `EXM-B` mapping; never transform arbitrary
symbols until one returns prices. Two share classes may share one issuer ID and
must retain two listings.

NSE accepts an exact NSE listing ID, NSE symbol or `.NS` spelling within its paired
resolver; US accepts supported US listing IDs or directory tickers. Issuer IDs
resolve only if exactly one eligible listing exists; otherwise return candidates.
A name search is discovery, not resolution by first result. Validate the supplied
market/exchange/suffix before any network retrieval: US `.NS`, NSE `US:`/`NYSE:`/
`NASDAQ:`, `.BO`, unsupported exchange and crypto inputs fail closed. No BSE route,
BSE migration or suffix retry is included. Preserve explicit denial/rate limits.

Retained shared tools keep the documented convention that bare provider symbols
mean US and `.NS` means NSE. Failed US lookups never retry as NSE. An unknown bare
symbol produces a US failure, not a guessed Indian listing. Legitimate explicit
benchmark/index symbols remain usable for analytics with declared market/currency;
they are not advertised as company equities. Narrow benchmark allowlists rather
than accepting arbitrary futures, currencies or other asset types.

NSE equity-directory evidence can establish an NSE listing. US issuer-only
`company_tickers.json` cannot establish NYSE/Nasdaq eligibility; use an
exchange-bearing official directory or corroborated listing metadata. Reject
unsupported exchanges; never label unknown exchange as Nasdaq. Preserve all
listings for one CIK and explicit provider punctuation mappings. A valid directory
entry with no price bars remains a valid listing with `no_data` observations.

## Adapter and response interface

`MarketAdapter` is a small synchronous service interface with methods `search`,
`resolve`, `quote`, `history`, `discover`, `sync`, `financials`, `readiness`, `peers`.
Each takes server-injected `owner` first and the corresponding public arguments
above. Paired wrappers bind the market; callers cannot override it. Implementations
may use `markets/nse.py`, `markets/us.py`, and a shared base. Keep authentication,
policy enforcement and registration central. Pass the actual owner's existing
store path and service instance; do not create a separate unowned fact universe.

New paired operations return:

```json
{
  "schema_version": "1.0",
  "market": "US",
  "status": "partial",
  "result": {},
  "evidence": [],
  "assumptions": [],
  "unknowns": [],
  "next_actions": [],
  "error": null
}
```

Status is `complete`, `partial`, `unavailable`, `ambiguous`, `unsupported` or
`error`. Results retain existing financial rows/calculations unchanged beneath
`result`; absence is null or a structured missing item, never zero. `error`, when
present, has `code`, `message`, and `retryable`. Preserve existing typed fact error
codes. Add `invalid_input`, `wrong_market`, `ambiguous_identity`,
`unresolved_identity`, `unsupported_exchange`, `unsupported_asset_class`,
`configuration_required`, `permission_denied`, `no_data`, `provider_unavailable`,
`provider_rate_limited`, `provider_auth_failed`, `insufficient_evidence`,
`stale_evidence` and `legacy_runtime_retired` as needed. Do not turn permission,
authentication or provider failures into an empty successful list. `partial`
requires some usable result and explicit omissions. `complete` refers only to the
requested bounded operation, not all possible company research.

Each evidence record preserves `source_id`, `source_url`, `provider`,
`observed_at`/`market_timestamp`, `retrieved_at`, `published_at`, `available_at`,
`period_start`, `period_end`, `currency`, `unit`, `scale`, `basis`,
`source_fact_ids`/`input_refs`, `calculation_id`, and `kind` where relevant. Fields
inapplicable to the evidence type may be null; do not synthesize values. Kinds are
`reported`, `derived`, `assumption`, `unknown`. Facts keep their existing schema
and `source_locator`; computed outputs retain equation version and input references.
An envelope version does not retroactively upgrade stored evidence verification.

All instants are timezone-aware ISO timestamps. Listing prices carry exchange
calendar/timezone, source price field, adjustment policy and actual returned date
range. Financial currency comes from evidence, never the market prefix. Provider
adjusted daily closes are labeled as such, not certified total-return data.
A timestamped retrieval is not a timestamped market observation. Historical
financial cutoffs require known `available_at <= as_of`, period end <= cutoff and
no later source publication. If publication is unknown, a known conservative
first-observed availability can support only cutoffs at or after that availability;
never backdate to period end. Keep the existing stricter source rules where present.

## Readiness and supported journeys

Readiness `operation` is `company_review`, `peer_comparison` or `earnings_changes`.
`metrics` is explicit and nonempty; return the operation, requested metric/period/
basis/currency/cutoff, usable fact IDs, missing or incompatible inputs, coverage,
and supported next actions. A directory match or one eligible fact is not ready.
Evaluate through the existing typed fact/financial engines, including their
availability, revision, unit, definition, period and basis restrictions.

A company review requests current and comparable prior financial periods for each
metric; unavailable growth is visible. Peer readiness is per requested peer and
metric; missing peers remain visible. A peer comparison is complete only when all
requested cells are compatible, otherwise partial/unavailable. Do not convert
currency or compare inconsistent definitions implicitly. Earnings changes require
current/prior aligned typed periods. Keep the annual natural-language planner
bounded; quarterly and TTM requests use typed operations. YTD is never a quarter;
TTM sums four compatible contiguous additive quarters only. Never sum instant
balances or per-share ratios. Corporate-action/per-share restrictions remain.

Company review sequence: search -> resolve -> readiness -> configured discovery/
sync or explicit evidence ingestion if necessary -> financials -> evidence review.
Peer sequence: resolve each issuer -> readiness per issuer -> compare peers ->
retain missing cells and references. Earnings sequence: resolve -> supported import/
sync -> financials -> typed period comparison. The caller's assistant narrates the
result. No sequence calls a server model or implies an explanation of causality.

A configured-feed discovery route is supported even when the current owner has
no configuration; return `configuration_required` with the existing configuration
operation as the next action. Do not claim an automatic official filing acquisition
route unless implemented and verified. Directory coverage, parser coverage, facts
present and worker health are separate concepts.

## Enforcement and mutation policy

Every advertised tool and compatibility alias needs an exact policy entry containing
`writes`, `network`, `destructive`. Unknown names fail registration and dispatch;
no default read privilege. Read-only mode refuses any call with potential mutation
before provider/cache/filesystem work, regardless of optional arguments. Read-sounding
operations that archive directories, derive facts or persist checkpoints are writes.
Charts are writes because they create artifacts. Aliases share canonical policy.
Annotations reflect enforcement and never grant authority. Authentication/owner
checks apply before owned reads, writes and retired job control.

Search/resolve may archive directories and are network writes. Quote/history are
network reads unless a persistent cache is introduced, which requires reclassification.
Discovery/sync are network writes. Financials/readiness/peers are writes when they
can materialize derived facts. Historical report/status and deterministic system
status become reads after worker recovery is removed; schema migration belongs to
explicit setup, not a read. Retired start/cancel remain conservatively write-classed
so read-only callers cannot use legacy control paths. Existing destructive flags
remain conservative; replacing configured sources, feeds, watches or catalog entries
can alter state even if the operation sounds additive.

## Legacy report and migration contract

Move report schemas and historical `urn:tool:quant_internal:*` validation literals
to a neutral module, with no execution-catalog import. Preserve existing serialized
fields, claim/evidence IDs, enum meanings and model-review warnings. Historical
`verification_basis='model_review'` stays historical. New deterministic reports
explicitly identify market/currency/timezone and deterministic extraction; never let
old NSE/INR defaults misclassify US evidence. Extraction is not independent audit.

Before migration, stop legacy workers and take a consistent backup of every configured
store (SQLite backup API including committed WAL state, or an appropriate PostgreSQL
transactional backup). Protect backup ownership/permissions and keep it outside
artifacts. Record database version and checksums; rehearse restore on synthetic data.

Migration is transactional and versioned, adding identity mappings and retirement
metadata without rewriting fact/report/thesis/feed payloads. Existing issuer IDs
and all owner keys remain unchanged. Legacy ticker-only records without trustworthy
exchange mapping remain readable with `unresolved`, and cannot back a resolved
listing price claim. No automatic BSE reinterpretation. Before/after assertions
compare record IDs, owner partitions, source references, thesis checkpoints,
valuation inputs, feed configurations and archived evidence hashes.

Completed, failed and cancelled jobs remain unchanged. For queued/running legacy
jobs, explicitly transition to `failed`, stage `legacy_runtime_retired`, error code
`legacy_runtime_retired`; preserve prior status/stage/error and migration timestamp
in one additive retirement record/event. Preserve any partial report and all events;
do not fabricate results or completion. Re-running migration changes nothing and
adds no duplicate event. Until migration runs, reads expose the stored status with
an execution-retired limitation and do not resume or mutate the job. Reads never
initialize/reconcile/recover a worker. Restart is equally inert.

Rollback before new-version writes can restore the consistent pre-migration backup.
Rollback after new writes requires restoring that backup and explicitly accepting
loss of subsequent writes, or a separately tested export/import plan; an arbitrary
downgrade is not promised. Do not alter a live database as part of P0.

Synthetic preservation fixture: two owners with colliding issuer/fact local IDs;
one US issuer with two share classes/listings; one NSE legacy issuer; one unresolved
legacy ticker; terminal jobs plus queued/running jobs; model-review report with
historical tool URN; fact/snapshot/calculation graph; thesis checkpoints; valuation
inputs; feed/source/watch config; archived original. Wrong-owner access must remain
indistinguishable from not-found. Apply migration twice, restart, inspect all preserved
payloads and restore backup. Keep fixtures synthetic and redistributable.

## P3 market-observation and signal contract

Default quote eligibility: a finite positive unrounded price; aware market timestamp
and retrieval timestamp; provider, currency and exchange timezone; status `fresh`;
and age in `[0, 300]` seconds at evaluation. Reject future observation/retrieval
instants and observation after retrieval. Status `unknown`, `stale`, missing metadata
or invalid time leaves alerts active and explicitly `unevaluated`, never no-match.
`delayed` is eligible only with explicit `allow_delayed=true` and explicit positive
`max_age_seconds`; still enforce timestamp ordering and the specified maximum age.
The default does not accept a provider's delayed label alone. Source price timestamp
belongs to each quote, not just the batch. Keep full trigger evidence, threshold,
comparison, unrounded price, observation/retrieval times and evaluated policy.
Evaluation/deactivation is atomic and owner-scoped. Current fast_info observations
without a verified market time deliberately remain unevaluated.

A crossover compares previous close to previous day's MA and current close to current
MA using unrounded values. Require sufficient valid observations for both windows.
A 52-week high must state its measured price field (close-based scans say closing
high), dated window, valid observation count and gaps; insufficient year coverage
returns unavailable. Do not call 60 observations a 52-week high. A conservative first
release requires at least 252 valid closes spanning at least 350 calendar days,
with no inter-observation gap over 7 calendar days; disclose that this heuristic is
not exchange-calendar certification. Sector outputs state the actual fetched window,
bounded universe and deterministic scores; remove unsupported confidence/confirmation
claims. Compatibility sector fields: `confidence=null` with a reason; `breakout_filter=null`
with explicit `scoring_criteria`; `distance_from_52w_high_pct=null` with actual
period-high/window fields. Label MA alignment as alignment, never a crossover.
Synthetic fixtures must include the supplied false-crossover counterexample.

## P4 portfolio method v1

Inputs: complete held-listing weights, positive finite source-adjusted daily closes,
actual source currencies, source/date/adjustment metadata, optional explicit benchmark,
and notional currency. Long-only weights must be finite, nonnegative and sum to one
within `1e-8`; reject incomplete holdings. Zero-weight assets may be excluded with
explicit disclosure. Preserve original weights. No unavailable holding may be dropped
and no surviving subset may be renormalized to represent the whole notional.

Compute simple daily returns for each holding on consecutive source observations,
then intersect date pairs across all holdings. Both start and end trading dates of
each return must agree; aligning only end dates can mix one-day and multi-day returns.
Never forward-fill a missing close. Missing/duplicate/nonfinite/nonpositive data or
incompatible adjustment conventions are explicit limitations. Declare start/end dates,
observations excluded and effective sample. Require at least 60 aligned daily returns;
disclose this sample minimum, which is not a precision guarantee. If one series lacks
an expected session, exclude that date pair for all assets, not the holding.

All holdings and notional must have the same observed currency; missing or mixed
currency is unavailable. No inferred FX rates or conversion. Define
`r_p[t] = sum_i(w_i * r_i[t])`, a constant-weight portfolio rebalanced every day with
no fees/slippage/taxes in this diagnostic. This is distinct from buy-and-hold and
must be labeled. Preserve training/holdout separation: fit optimizer weights only
on training data, freeze them for holdout. Never substitute full-history optimized
weights into a held-out result.

| Statistic | Definition |
| --- | --- |
| Wealth/drawdown | Start wealth at 1; compound `1+r_p`; drawdown = wealth/running peak - 1 |
| Volatility | Sample standard deviation (`ddof=1`) times sqrt(252) |
| Signed 95% one-day VaR return | Empirical 0.05 quantile with linear/type-7 interpolation |
| Expected shortfall return | Arithmetic mean of returns <= that quantile |
| VaR/ES loss on notional | `max(0, -signed_return) * notional`; never claim negative loss as required capital |
| Benchmark beta | Sample covariance(portfolio, benchmark)/sample variance(benchmark) on identical date pairs |
| Annualized alpha | 252 times daily OLS intercept in portfolio-return regression on benchmark return |
| R-squared | Squared correlation on the same regression observations |

No benchmark is guessed for a mixed-market portfolio. The optional benchmark must
have the same observed currency, adjustment semantics and date pairs, and >=60
aligned returns. Unavailable benchmark means unavailable regression fields while
supported portfolio-only diagnostics remain available. Zero benchmark variance makes
beta/alpha/R-squared unavailable; constant portfolio returns make R-squared unavailable.
Do not blend constituent VaR, alpha, beta, R-squared, factor exposures or risk flags.
Any Sharpe ratio additionally declares the risk-free assumption (zero if explicitly
chosen), daily convention and zero-variance refusal; never invent a risk-free rate.

Independent synthetic expectations: one asset equals its own series; identical assets
produce the same series for all weights; equal weighted opposite simple returns
produce all-zero portfolio returns (zero VaR/volatility, undefined correlation);
input ordering changes nothing; missing holding histories fail whole-portfolio risk;
insufficient overlap is unavailable; currency-mismatched benchmark refuses regression;
`r_p = 0.001 + 2*r_b` yields beta 2 and annual alpha 0.252 for nonconstant `r_b`;
constant benchmark has no regression. Check unrounded numerical outputs and use
rounding only for presentation. These are design expectations, not executed checks.

## Release evidence boundaries

The catalog JSON is a contract fixture, not a claim that 85 operations exist yet.
The implementation must verify registered names, schemas and enforced policies,
no model packages/imports/login/sampling, owner isolation, all six market/journey
cases and migration preservation on the integrated package. Record synthetic protocol,
live-source and actual configured-client evidence separately. A blocked source or
unavailable client remains a verification gap. No deployment, external publication,
license change or history rewrite is authorized by this document.
