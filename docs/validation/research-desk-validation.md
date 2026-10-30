# Research Desk validation

The 30 October review-fix release passed **1,578 tests** with three optional skips;
a fresh hash-locked desk installation passed **292 tests**. See the
[review fixes and remaining limits](review-resolution.md). Earlier milestones
below retain their original validation counts.

Checked locally on 29 October 2026 with Python 3.12. The public MCP catalog now
contains 66 tools. Twenty-five company research tools share the existing
authenticated server, owner identity and financial-fact database.

| Check | Result |
| --- | --- |
| Full local regression suite, retained real filings enabled | 1,460 passed; 3 optional integration skips |
| Standalone installation | `requirements/desk.txt` installed into a new virtual environment; dependency check passed |
| Standalone test profile | 101 tests passed before the final additional historical-cutoff case; all four dashboard cases subsequently passed |
| Actual MCP client over loopback HTTP | Synthetic filing-to-thesis, screening, peers, three valuation scenarios, guidance and watch registration passed |
| Historical live market check from the earlier reliability milestone | All six real-provider calls passed; the then-current 55 tools were discovered |
| Real Indian quarterly filing over authenticated MCP | NSE-hosted TCS report downloaded; 12 source-bound facts, financials, source health and original hash verified; currency explicitly confirmed |
| Retained real Indian/US filing checks | All 18 passed, separately and in the full suite |
| Offline retrieval failure/recovery demo | Both full and standalone installations passed; cached replay did not write facts or advance the live-check timestamp |
| Source reliability standalone test profile | 50 passed; source configuration/UI and later guard checks also passed |
| Actual browser | Synthetic financials/TTM loaded; screening and peer comparison displayed; source and synthetic labels retained |
| Persistent CLI demo | Two consecutive runs against the same SQLite database succeeded |
| Private setup | Shared owner/database, non-printed random token, private POSIX file permissions and no credential replacement verified |
| Direct public SEC check | HTTP 403; live discovery is not verified from this environment |

The full suite ran with `NUMBA_DISABLE_JIT=1`; the original market smoke ran with
normal JIT. One existing upstream Pydantic settings warning remains. Skipped
tests need disposable PostgreSQL or opt-in live data. The 18 retained real-filing
cases were enabled for this local run; those originals are not public Git fixtures.
GitHub CI separately runs the standalone profile on Linux/Windows and the full
backend profile with PostgreSQL, dependencies and real PNG chart export.

## What the checks establish

- Quarterly/annual/instant fact selection preserves currency, metric definition,
  reporting basis, source availability and revision ambiguity. QoQ/YoY calculations
  require compatible periods and definitions.
- TTM uses four contiguous additive quarters. Cumulative differences require a
  common source/document/content vintage; gaps and ambiguous revisions are
  refused. Derived values retain input IDs and source metadata. EPS, ratios and
  balance-sheet values are not summed.
- Rolling TTM thesis checks label overlapping windows and retain the original
  baseline. Missing evidence stays unknown. A previously future observation is
  reevaluated once its availability changes the result.
- Screening shows every criterion. Monetary and per-share thresholds require
  currency. Peer comparisons warn on differing periods/currencies. Cash
  conversion with nonpositive earnings remains unknown.
- DCF and reverse DCF use controlled Decimal precision. FCFF and FCFE are
  distinguished; operating-cash-flow proxies need explicit opt-in. Source input,
  modeled growth, discount/terminal assumptions, shares and net debt are visible.
- Guidance comparisons use exact periods, units and normalized bounds, including
  high-precision boundary values. Statements and management attribution remain
  caller-selected assertions.
- Filing ingestion reports partial failures and updates successful imports.
  Idempotent retries preserve facts and checkpoints. Watch polling is leased,
  bounded and owner-scoped; failure results remain visible without fabricated data.
- The standalone dashboard and original MCP can share a private configuration.
  Another authenticated owner cannot read that local research owner's records.

## Reproduce

```bash
python scripts/demos/demo_research_desk.py
python -m pytest -q tests/test_company_financials.py tests/test_research_analytics.py \
  tests/test_filing_monitor.py tests/test_research_dashboard.py \
  tests/test_research_desk_mcp.py tests/test_research_setup.py
```

The MCP test module needs the full server requirements. The standalone dashboard
profile uses `requirements/desk.txt`. With the authenticated server running and
the same private client environment sourced:

```bash
python scripts/demos/demo_research_desk.py --url http://127.0.0.1:8000/mcp --allow-synthetic-writes
python scripts/dev/smoke_test.py --live
```

## Boundaries

The demonstration data and SEC response fixtures are invented and labelled
synthetic. The real market smoke uses provider-returned prices; it does not
establish that those prices are real time. No cloud model, broker order or
Telegram/email delivery was invoked.

SEC discovery and scheduled-check logic are implemented and exercised against
synthetic HTTP response shapes. The endpoint denied the direct live check here.
Operators must configure accepted identification and verify access in their
environment; the adapter never substitutes invented live results. It covers
recent supported US filings, not the entire SEC archive. Reviewed issuer/exchange
report links provide independent document routes for US and Indian issuers, but
do not themselves discover new URLs. Configured RSS/Atom feeds now discover supported new report links, with conservative first-seen availability and retained feed proof. Bounded Indian interim extraction passed on the
[NSE-hosted TCS filing](https://nsearchives.nseindia.com/corporate/TCS_CORPCS_12012026155209_Post_BM_SE_Letter_final.pdf),
with a caller-confirmed INR unit because the rupee symbol is graphical. Default
currency detection refuses that document. Microsoft and Infosys routes returned
403. Apple's official report downloaded successfully but its mixed annual/quarterly
PDF layout was refused; it is not presented as supported US PDF extraction.

Source binding, arithmetic checks and tests do not independently audit an issuer,
prove management statements, validate investment returns or verify the hosted
deployment. The local dashboard is a single-user interface bound to loopback;
the authenticated MCP is the separately controlled remote interface.

## Model-independent self-host extension

The current catalog has **66 tools**. A real SDK MCP client initialized the updated
HTTP server, received the model-independent instructions, and used the official
NSE directory and integrated financial filing feed for Kalpataru Limited. The new
report URL was discovered automatically and eight consolidated XBRL facts were
retained. The September 2026 quarter returned revenue INR 4,371,700,000 and net
income INR -706,700,000; repeating the sync added zero fact IDs. Original report
and feed bytes have separate retained hashes. Availability uses the later of
first observation and document retrieval, rather than backdating new evidence.

Real subprocess MCP tests initialize both the canonical stdio launcher and legacy
entrypoint with separate owner identities. No model SDK or model API key is used.
Client support for MCP transports and authentication still determines which
commercial or local model application can connect; HTTP OAuth login is not
implemented. The HTTP endpoint uses operator-provisioned bearer tokens.

A live authenticated MCP request also downloaded the official TCS report, repaired
it, and OCR-processed page 8. It returned `needs_review` with original and derived
hashes; no OCR facts were imported.

Optional native PDF tests passed against installed pikepdf, pypdfium2 and
Tesseract: encrypted PDFs, wrong passwords, damaged cross-references, image-only
OCR, resource limits, child-process cleanup and CLI password privacy. OCR remains
review material and does not create financial facts. See the
[processing guide](../ops/document-processing.md) for supported operating systems and
caller-asserted review semantics.

The deterministic self-host journey covers feed discovery, import, a saved thesis
change, catalog screening, backup verification and restore into a new database.
Worker checks cover heartbeat, stale detection, bounded retries and shutdown.
The worker is supplied as a CLI and optional service template; passing these
checks does not mean a recurring service has been installed. Shared SEC pacing
is tested across real processes using the same configuration directory.

The latest full local run passed **1,460 tests with three optional skips**, including
all 18 retained real-source checks. The isolated lean environment passed **208 tests** and all five synthetic demos;
its dependency check passed. This used existing pinned packages; a fresh local
package install was blocked by package-index DNS. GitHub CI checks fresh installs.
A focused run also passed **41 tests**, including the final empty-feed regression. These are development checks; the source originals
and private runtime configuration are excluded from the repository. Live SEC access
still requires the self-host operator's own identification and permitted network.

### Local dashboard and synthetic demo boundaries

Both Streamlit dashboards require an explicit loopback bind. The repository configuration defaults to `127.0.0.1`, disables Streamlit usage statistics, and hides exception details. A non-loopback override stops the app before research state is accessed. If launching outside the repository directory, pass `--server.address 127.0.0.1 --browser.gatherUsageStats false --client.showErrorDetails none`. These are single-user apps without shared-user authentication.

The CLI demos use disposable temporary databases by default. Remote `--url` mode refuses to run without `--allow-synthetic-writes`; use that option only with a dedicated disposable demo database/owner because it persists invented facts and theses. The research demo never registers a filing watch for a synthetic issuer, so it does not leave a provider polling job behind.

Thesis threshold and valuation amount inputs show explicit scales and their normalized engine values. Value/difference thresholds use currency ones or count after conversion; percentage changes use percent, not a monetary scale. Shares, net debt and market cap have separate count/money scale controls.
