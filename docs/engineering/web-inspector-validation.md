# Local web search and inspector verification — 2026-11-01

Scope: optional free local SearXNG discovery, bounded original-source retrieval,
frozen local research runs, evidence/calculation inspection and explicit failure
recovery. No paid search API, embedded model, public hosting or repository
visibility change is included. The earlier five review corrections are included.

## Actual client checks

Codex CLI 0.166.0-alpha.5.1, local stdio, existing client login, owner-scoped
isolated local SQLite database. The server initially runs from editable source;
installed-distribution checks are recorded separately. Yahoo, direct exchange
retrieval and SEC contact configuration are disabled/absent in these web tests.

- Main client journey: **13 actual MCP calls**, including one rejected fact
  schema followed by corrected calls. Created a run, searched Apple and Reliance
  official domains, fetched both investor-relations pages, recorded explicitly
  synthetic fixtures, calculated 20% growth, inspected inputs/formula/source
  evidence, attached owned references and inspected the complete saved run.
- Live sources: Apple and Reliance investor-relations pages. Both returned
  hashed source text and located extracted passages. Apple text was largely
  navigation; Reliance text was truncated; publication dates were not extracted.
  These are successful retrievals, not complete financial-statement ingestion.
- Calculation: independent synthetic revenue 100/120 produces 20% growth.
  Synthetic fixtures are never attributed to Apple, Reliance or fetched pages.
- Failure-injection client journey: **4 actual MCP calls** with the search
  endpoint deliberately pointing to a closed loopback port. The exact Apple
  domain-filtered query returned owned cached results explicitly stale/partial,
  preserving original retrieval time. A Reliance query without domain filters
  used the live Wikipedia API, explicitly partial and `wikipedia_only`. Both
  fallback actions were present in the saved run's activity.
- The saved transcripts were independently checked for actual tool completions,
  snapshot presence, calculated output and fallback/coverage labels. Transcripts,
  downloaded source text, local database, generated secrets and personal paths
  remain outside Git and distributions.

## Automated scope

Regression tests cover provider degradation, deduplication/domain filtering,
exact-query/filter cache matching, owner isolation, transient source retry,
same-URL stale snapshots, permission/SSRF/redirect refusal, capacity/opt-in limits,
atomic attachment, calculation input/source references, read-only MCP enforcement,
read inspection without schema creation, private packaged setup export and the
Streamlit evidence/calculation/error views. The exact MCP catalog is 91 entries,
including the two retained retirement controls.

The service image is the official SearXNG image pinned by digest. A live search
also demonstrated one engine CAPTCHA while remaining engines returned results;
degraded coverage was labelled partial. No provider availability guarantee is
made. The inspector records workspace actions, not all external assistant calls
or private reasoning, and does not certify a final assistant narrative.

See [setup, security boundaries and fallbacks](../clients/web-research.md).

Final editable-source suite: **1,752 passed, 22 skipped**, two dependency warnings.
Repository syntax/link checks and diff whitespace checks passed. The 42-test
release/catalog gate suite and 12-test web workspace suite passed separately.
Skipped optional checks are not represented as verified integrations. Built
artifact and installed-client results will be recorded after the source snapshot
is committed and built; no hosted CI or remote publication is asserted here.


## First built candidate

Revision `d6eac75843ff41a2e1851b17a616c821c63aa45a` built cleanly. The exact
wheel and source archive passed installed stdio/HTTP checks, 91-entry catalog,
model-dependency absence, owner separation, read-only enforcement, packaged
search setup export, and offline source rebuild/install. `pip check` passed.
The installed environment excluded yfinance. Artifact hashes:

| Artifact | SHA-256 |
| --- | --- |
| Wheel | `47df163e32c113aa7cec9f747ae416bd180c66bf7fdf8985d9c9f16c855b5300` |
| Source archive | `2fdf53862b8632240843f1d76c44f8ebb09aa1d8e107361ea71382fea23e17cb` |

An additional **13 actual Codex MCP calls** exercised the installed wheel,
including one refused malformed fact and corrected calls. Live discovery returned
partial coverage due to engine degradation; both official page fetches succeeded
(Reliance truncated), and the independent synthetic calculation and all inspector
operations passed. This exposed a diagnostic gap: engine degradation lacked a
reason. A subsequent bounded engine/reason category field addresses that gap;
these first-candidate hashes identify the earlier tested bytes, not that change.


## Final tested application revision

Revision `e1802ae21434d6dd3ef9fb284a013dad03e50b56` includes the bounded engine
failure categories. Full suite: **1,752 passed, 22 skipped**, two dependency warnings.
Both final archives passed installed wheel/source protocol, packaged resources,
owner isolation, read-only and revision/hash verification. `pip check` passed.

The final installed-wheel Codex run completed **9 actual MCP calls**, exercising
all six new tools. Both official-domain searches returned results with healthy
engine diagnostics (`engine_failures=[]`), both source fetches returned hashed
text, and the inspector exposed the original synthetic 20% calculation and its
separate source evidence. This run checked Apple investor relations and Reliance
financial reporting; neither yielded a known publication date. Untruncated text
still does not establish complete financial coverage. Failure-category cases are
covered by controlled regressions; the final live search itself was healthy.

The [machine-readable final evidence](web-inspector-verification.json) records
the exact final artifact hashes and check scope. This evidence-only record does
not change application code or assert a new hosted CI run. The repository remains
private; application and evidence commits are local.
