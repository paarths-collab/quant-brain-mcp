# Local review and live-client validation — 2026-11-01

These are uncommitted local corrections relative to the merged release baseline
`2a3f954d520c407b245858ca20e981940282de48` (application code inherited from
`bad0797da616fba68ba01c0a213118cd86c11718`). They have not been published or
validated by a new hosted CI run. The repository stays private.

## Review corrections

- Fact/snapshot/calculation get/list paths use SQLite read-only connections;
  absent files/tables return missing results without initializing schemas.
  Thesis get/list paths use the same connection helper. Registered MCP `get_fact`
  regressions check a fresh path and preservation of an existing DELETE-journal
  database. This is not a claim that every service read is free of writes.
- Readiness scopes financial history and revision validation to the requested
  metric. Quarterly peer growth uses the same reported/derived financial rows
  as earnings-change readiness. Both market journeys test cumulative Q1/H1
  inputs yielding prior/current Q2 of 100/120 and 20% year-over-year growth.
- History errors preserve `invalid_input`, `no_data` and `provider_error`;
  only the provider error is retryable. Unclassified failures are explicitly
  unavailable without encouraging blind retries.
- Watchlist decisions use unrounded distance, volume and ATR values. Only
  returned display fields are rounded. Boundary tests cover the three supplied
  false-trigger cases.

## Actual Codex CLI live check

Client: Codex CLI 0.166.0-alpha.5.1; Python 3.12; macOS arm64; local stdio;
local owner scope; existing client login. The server runs from the editable local
source with optional yfinance 1.7.0 enabled. Direct exchange retrieval is disabled;
no SEC contact is configured. The isolated database starts empty. This run is not
an installed-distribution test, a desktop UI test, or a complete financial review.

Prompt scope: resolve Reliance `RELIANCE.NS` and Apple `NASDAQ:AAPL`, retrieve
latest available quote and one-year history, report sources, currencies and
observation/retrieval times, check revenue readiness if resolved, and preserve
all failures without fabricating identity or facts.

The initial seven actual MCP calls completed on 2026-11-01:

| Operation | Reliance, NSE | Apple, Nasdaq |
| --- | --- | --- |
| Resolve | Passed; Yahoo provider-reported identity | Blocked: SEC contact configuration required |
| Quote | Returned INR observation; freshness explicitly unknown | Blocked: no resolved listing |
| One-year history | Passed; 248 returned sessions, no truncation | Blocked: no resolved listing |
| Revenue readiness | Correctly unavailable: no stored facts | Not run; issuer unresolved |

Reliance history covers returned dates 2025-10-30 through 2026-10-30. This is not
proof of complete exchange-calendar coverage. Yahoo metadata is not official NSE
verification. Retrieval time is not observation time. No downloaded market dataset,
client recording, local database, credentials or personal contact is committed.
The exact local prompt/transcript are retained outside the repository for review.

US source verification remains pending a real, privately configured SEC
application/contact identifier. That requirement was surfaced, not bypassed.

A separate one-call Codex check used the generic `get_quote(["AAPL"])` tool.
It returned an AAPL quote in USD on Yahoo's Nasdaq exchange code, without an
error; observation time was null and freshness unknown. This establishes generic
Yahoo US quote connectivity only. It does not validate `us_*` listing identity,
price history, or filings. Eight actual MCP replies across the two runs were
independently inspected in the saved transcripts.

## Local regression results

Full suite with PDF process inspection available: **1,739 passed, 22 skipped**,
two dependency warnings. Skips are not verified integrations. The focused
watchlist/fact-store/MCP boundary suite passed **64 tests**, including an additional
ATR-gap boundary test added after full-suite collection. Repository syntax/link
checks and diff whitespace checks passed. No new hosted CI or final distribution
build was run for these uncommitted application changes.
