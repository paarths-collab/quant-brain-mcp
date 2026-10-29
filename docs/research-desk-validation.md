# Research Desk validation

Checked locally on 29 October 2026 with Python 3.12. The public MCP catalog now
contains 55 tools. Fourteen company research tools share the existing
authenticated server, owner identity and financial-fact database.

| Check | Result |
| --- | --- |
| Full local regression suite, retained real filings enabled | 1,374 passed; 3 optional integration skips |
| Standalone installation | `requirements_desk.txt` installed into a new virtual environment; dependency check passed |
| Standalone test profile | 101 tests passed before the final additional historical-cutoff case; all four dashboard cases subsequently passed |
| Actual MCP client over loopback HTTP | Synthetic filing-to-thesis, screening, peers, three valuation scenarios, guidance and watch registration passed |
| Existing live market check | All six real-provider calls passed; 55 tools discovered |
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
python scripts/demo_research_desk.py
python -m pytest -q tests/test_company_financials.py tests/test_research_analytics.py \
  tests/test_filing_monitor.py tests/test_research_dashboard.py \
  tests/test_research_desk_mcp.py tests/test_research_setup.py
```

The MCP test module needs the full server requirements. The standalone dashboard
profile uses `requirements_desk.txt`. With the authenticated server running and
the same private client environment sourced:

```bash
python scripts/demo_research_desk.py --url http://127.0.0.1:8000/mcp
python smoke_test.py --live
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
do not discover new URLs. Bounded Indian interim extraction passed on the
[NSE-hosted TCS filing](https://nsearchives.nseindia.com/corporate/TCS_CORPCS_12012026155209_Post_BM_SE_Letter_final.pdf),
with a caller-confirmed INR unit because the rupee symbol is graphical. Default
currency detection refuses that document. Microsoft and Infosys routes returned
403. Apple's official report downloaded successfully but its mixed annual/quarterly
PDF layout was refused; it is not presented as supported US PDF extraction.

Source binding, arithmetic checks and tests do not independently audit an issuer,
prove management statements, validate investment returns or verify the hosted
deployment. The local dashboard is a single-user interface bound to loopback;
the authenticated MCP is the separately controlled remote interface.
