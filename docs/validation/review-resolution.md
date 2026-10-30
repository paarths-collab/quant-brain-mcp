# Review fixes and remaining limits

Validated on 30 October 2026. The current product remains a model-independent
self-hosted company research desk with 66 public MCP tools. The fixes retain the
requested financials, filings, thesis, screening, valuation and guidance workflows.

| Reviewed issue | Resolution |
| --- | --- |
| Negative values became positive | Supported Unicode minus signs and spaced parentheses retain their sign. Trailing minus and unbalanced forms are refused; the fact contract checks signs independently. |
| Unlabeled thesis and valuation amounts | Explicit units, scale selectors and normalized previews. A 500M to 100M change breaches an entered 450-million floor. |
| Publicly bound single-user dashboards | Repository defaults pin loopback, disable usage collection and hide tracebacks. Both entrypoints stop before database access if bound outside loopback. No shared login is claimed. |
| Watches filled archives and blamed SEC | Unrelated submissions metadata no longer creates originals on each poll. Retention only removes older unreferenced official versions; protected evidence and latest official caches survive. Local capacity has a distinct error and usage report. |
| macOS extraction memory amplification | Extraction now uses process-group memory monitoring, isolated Python mode, wall/CPU bounds and decoded-stream preflight before native scanning. Optional preprocessing has the same operator disable flag. This is resource control, not an OS sandbox. |
| Automated exchange access | NSE/BSE retrieval is off by default, including redirects. An operator needs separate permission before enabling it; permitted uploads remain supported. A flag does not grant data rights. |
| Public investment verdicts and trade sizing | Outputs use descriptive historical labels. Risk scenarios no longer issue automatic share counts, price targets, order values or exit instructions. The legacy tool names remain compatible. |
| Missing MCP annotations | All public, internal and workbench tools have explicit mutation/network annotations. Reads that materialize facts are conservatively writes. Optional read-only mode rejects writes before invocation. |
| Crypto with equity annualization | Common crypto symbols/pairs are rejected before provider calls and stock-only calculations. Equity simulations disclose 252-session and sizing assumptions. This is not a complete instrument master. |
| Telemetry privacy | Collection requires opt-in; new events use safe codes and no request identities, input values or raw exceptions. Existing operator records are not automatically erased. |
| Quarterly PDF titles and silent returns | More explicit aligned quarter/half-year/nine-month headings are admitted. Unsupported layouts report why they were skipped; ambiguous layouts remain refused. |
| Concept collisions and revisions | US total profit is distinct from parent-attributable net income. Changed revisions retain prior IDs and warnings. No automatic restatement or split adjustment is inferred. |
| Lost extraction qualifications | Currency assertions, inferred identity and relevant assurance/restatement qualifications survive in saved source provenance. Parser 3.2 and page/context identity prevent collisions; import deduplication respects parser upgrades. |
| Duplicate panel IDs and annual scope | PDF column positions distinguish panel facts. Annual earnings review excludes nonannual/future periods and selects the period start explicitly. |
| Malformed sources and trust labels | Malformed source fields produce per-document refusals. Missing PDF dependencies and resource failures have operational codes. Exact fetch hosts replace wildcard subdomains; old hash-checked originals remain readable without authorizing a new request. |
| XML, download bounds and NAT64 | Element limits apply during the first XML pass; feed and directory downloads are bounded before full buffering. Known NAT64 private-address embeddings are refused. |
| Demo pollution and absent removal | Remote synthetic writes require explicit opt-in and no fake filing watch is created. A local owner-scoped CLI removes watches/theses, refusing active worker leases. |
| Ambiguous CSV dates | Only unambiguous supported formats are accepted; numeric day/month ambiguity is refused. |
| Hosted dependency/resource mismatch | Separate hash-pinned desk, filing and PDF profiles. Install the minimal filing profile and disable native PDFs on memory-constrained hosts. Deployment must be verified separately. |
| Worker and backup operations | Hardened service template with explicit writable paths. Backups stream bytes, default to 1 GiB, and support a bounded operator override with a distinct size refusal. Live systemd operation is not claimed by unit tests. |
| Documentation drift | Current tool contracts/counts corrected, competitor self-scores removed, instructions shortened, and the walkthrough uses product-focused language. Historical validation counts remain labeled as historical. |

## Backend validation

- Current MCP-focused local suite: **1,574 passed, 21 optional checks skipped**.
  The deferred Next.js code and launcher tests are excluded. All 46 tracked
  Markdown files have valid relative links.
- Earlier backend baseline: **1,578 passed, three optional skips**. All 18 retained real
  filing checks were enabled. The skips require PostgreSQL or opt-in live market data.
- Fresh installation from the hash-pinned desk lock: **292 passed**, dependency
  consistency passed, and the research/thesis/reliability/self-host demos passed.
- Real protocol tests exercise stdio and authenticated HTTP, owner separation,
  host checks, tool annotations and model-independent initialization.
- Native tests cover repair/OCR, encrypted and damaged fixtures, compressed-stream
  amplification, timeouts, process cleanup and source integrity.
- An existing upstream Pydantic settings warning remains. Public fixtures are
  synthetic; retained official sources and private configuration are not committed.

### Merged MCP checks, 30 October 2026

PR #2 was merged before PR #3. The final combined revision `0499c90` passed all
[main-branch CI jobs](https://github.com/paarths-collab/quant-brain-mcp/actions/runs/41006715773),
including Linux/Windows demos and the full backend job. The local run passed
1,563 tests with 21 optional skips; installed dependency consistency also passed.

Independent MCP SDK sessions exercised real stdio and loopback HTTP connections
without a dashboard. Both discovered 66 tools and retrieved the company research
prompt. Synthetic US filings exercised financials, thesis breaches, guidance
misses, screening, peer comparison and DCF scenarios. An Indian XBRL upload retained
its exact INR amount, scale and quarter dates; source hash verification, cutoff
filtering, currency mismatches and duplicate imports passed. Missing/wrong HTTP
tokens, cross-owner access and read-only enforcement were checked. Separate demos
verified outage/cache handling and backup verification/restoration; PNG export
also passed. These synthetic workflows do not establish live SEC/NSE access.

Live authenticated market checks passed for AAPL and TCS.NS: quotes, company
profiles, momentum, trend, SMA backtests and historical risk calculations.
Additional MSFT and INFY.NS checks passed for ATR/Bollinger volatility, RSI
backtests and a minimum-volatility portfolio. The original news adapter reported
empty lists for both extra symbols; direct diagnosis found HTTP 404 from Yahoo's
ticker-news endpoint, silently converted to an empty list by yfinance. Yahoo's
separate search route returned MSFT articles and no INFY.NS articles. The RSS
route returned HTTP 429 and was not adopted as a fallback.
The adapter now checks the bounded search route when needed, requires exact
ticker associations and distinguishes available articles, no coverage and
unavailable/invalid source responses. All 23 quote/news regression tests passed;
the complete local suite passed 1,574 tests with 21 optional skips. A subsequent
authenticated MCP check returned three MSFT articles and explicit `no_coverage`
for INFY.NS. This search result describes current provider coverage, not the
absence of real-world company news.
The default maximum-Sharpe optimizer explicitly rejected the
portfolio's estimated returns relative to its risk-free rate; switching objectives
is a separate research choice. Its training sample (30 October 2024 to 25 March
2026) estimated annualized arithmetic returns of approximately -6.60% for MSFT
and -18.57% for INFY.NS, both below the installed optimizer's default 0% risk-free
rate. That is a valid refusal on historical inputs, not a forecast or a failure
of the successful volatility/backtest tools. Live results describe that check, not guaranteed
future provider availability, quote freshness or investment performance.

The [MCP-only deployment guide](../ops/deploy-mcp.md) covers a persistent Linux host,
the optional systemd user unit, resource limits and post-deploy acceptance checks.
Its exact service start command was run with substituted temporary paths and a
free loopback port: private setup, authentication, 66 tools and database health
passed. A separate worker one-shot used the same isolated database successfully.
No hosted service or systemd installation was provisioned by these local checks.

Shared SEC pacing refreshes its grant clock after database work and fails closed
when a commit crosses the deadline; delayed-operation regressions cover both paths.
The Next.js interface, launcher and frontend CI job are deferred and excluded from
this change. MCP tools, financial calculations and source controls remain supported.

## Operational and product limits

There is no universal guarantee for every issuer or PDF layout. Extraction is
unverified, historical coverage is bounded and source terms still apply. Document
assurance markers are warnings, not independently verified per-column audit status.
Formal restatement reconciliation, corporate-action adjustment and a full security
master remain outside the supported calculation contract. Competing revenue concepts
continue to refuse ambiguous matches rather than guessing a priority. Do not convert refusals
into guessed values.

Live SEC access requires the installation's own identification and permitted
network. Recurring checks require an installed worker. The service template is
not automatically enabled. Storage remains bounded; protected evidence is not
silently deleted to keep a watch running. Older imports are not rewritten: review
records affected by ambiguous signs and reimport their retained originals.

Public dashboard authentication, HTTP OAuth, hosted deployment, a tester feedback
ledger and an expanded demand/benchmark program are separate product work. Tool
annotations do not substitute for auth or operator authorization. The older small
V1 scope is not the current feature set; the research desk features are retained.

See [operator controls](../ops/selfhost-operations.md), [PDF processing](../ops/document-processing.md)
and the [current tool contract](../product/tools.md). NSE's
[terms of use](https://www.nseindia.com/static/nse-terms-of-use) restrict systematic
or automated collection; an accessible URL is not permission to automate it.
