# Model-free release candidate: execution record

## Current merged baseline — 2026-11-01

PR [#5](https://github.com/paarths-collab/quant-brain-mcp/pull/5) is merged at
`2a3f954d520c407b245858ca20e981940282de48`. The
[main CI run](https://github.com/paarths-collab/quant-brain-mcp/actions/runs/41224047135)
passed: 1,729 backend tests passed, 19 skipped; repository checks, Linux/Windows
workbench checks, installed wheel/source protocol checks, chart export and exact
artifact verification passed. Private artifact upload also succeeded with 14-day
retention. The repository remains private. No service deployment or public package
publication was performed.

The catalog contains **85 registered entries**, including two retired execution
controls; this count does not mean 85 working research capabilities. Earlier
84-entry and draft/local-only statements below describe historical candidates.
The recorded 17-call stored-data Codex run used candidate `333b38d…`, not this
merged SHA. CI protocol checks and real-client checks have distinct evidence.

The following candidate records are retained as history and are superseded by
this section for merge/publication status. Live verification and subsequent local
review corrections are recorded separately; they do not inherit this CI result.

Date: 2026-10-31. Candidate version: 1.1.0. Baseline: `989e56d66b06a0804d128fd4a17560089c3fd466`.

The reviewed [P0–P9 plan](model-free-nse-us-release-plan.md) has been implemented as a private release candidate. This is not a claim that live providers or supported client products have been verified. No existing user database was migrated and no service was deployed.

## Local-first amendment

The user selected local operation with no paid data or hosting requirement.
The current candidate adds `register_listings` (85 tools total), local NSE search
and resolution, and an optional Yahoo provider disabled by default. Base and
workbench installation profiles no longer install yfinance. Optional provider
installation uses `requirements/yfinance.txt`; use also requires explicit
`QUANT_YFINANCE_ENABLED=1`. Direct NSE directory access is no longer a release
prerequisite. Existing permission-gated compatibility downloads remain opt-in.

Local assertions remain unverified; optional Yahoo corroboration records Yahoo
provenance, checks exact exchange/symbol/equity type and cannot silently remap
an issuer or change a known security identifier. Financial research on owned
imported facts does not depend on that provider. New local registration is
atomic, owner-scoped, rejected in read-only mode, and cannot downgrade a
provider-confirmed identity.

The prior implementation evidence and hashes below refer to the earlier
84-tool candidate. They do not identify the amended distribution. The amended source suite passed 1,726 tests with 22 optional checks skipped;
83 focused checks passed in a clean environment without yfinance installed.
The final wheel and source archive passed installed protocol verification without
yfinance; real PNG export passed. Codex CLI completed 17 actual MCP calls,
including local listing registration/resolution, all three stored-data journeys
for each market and an explicit provider-disabled quote refusal. See the
[exact revision/hash evidence](local-first-verification.json). No live provider
request or desktop UI test was performed. This amendment remains local; the
existing private PR has not been updated or merged.

## Implementation and evidence

| Task | Candidate result | Verification |
| --- | --- | --- |
| P0 | Versioned contracts, complete 66-tool baseline dispositions and exact 84-tool target | Catalog and registration checks |
| P1 | Neutral report schemas; embedded execution retired; historical reports and provenance retained | Clean environment suite, worker-free reads and ownership regressions |
| P2 | Issuer/listing separation, explicit backup-first migration, fail-closed permissions, model-free setup | Migration replay/rollback/restore, original records and read-only enforcement fixtures |
| P3 | Unrounded dated crossovers; conservative 52-week coverage; per-quote alert eligibility; honest sector outputs | Independent numerical fixtures; PostgreSQL alert tests |
| P4 | Aligned portfolio calculator with explicit currency, benchmark and sample requirements | Numerical and edge-case fixtures; unsupported legacy risk outputs explicitly unavailable |
| P5/P6 | Separate NSE/US adapters and nine tools each; no cross-market fallback | Directory/identity/source fixtures; runtime live sources pending |
| P7 | Task-specific readiness and three research journeys in each market | Actual registered MCP tools against controlled fixtures, including missing/incompatible evidence |
| P8 | Shared guidance, optional research skill, client setup documentation | Skill validation and sequencing review; actual-client journeys pending |
| P9 | Single build, exact catalog and installed protocol verification, checksummed private artifacts | Local suite passed; final distribution verification and hosted CI recorded with the candidate artifact evidence |

Full clean-environment suite: **1,738 passed, 22 skipped**, with two dependency warnings. The 22 skipped optional checks are not counted as verified. Three PostgreSQL alert tests passed separately against a disposable local database. Development-script checks: **21 passed**. Repository syntax/link checks, actionlint, skill validation and diff whitespace checks passed during integration.

A fresh critical review found and corrected stale listing confirmation, conflicting security identity, insufficient 52-week coverage, inherited batch freshness, degraded sync/peer readiness, and chart permission classification. Dedicated regression coverage is included. Existing historical report verification metadata remains unchanged.

## Exact candidate evidence

Local validation used implementation revision `4a6164621e18190c41f11119b83a1d05d762e277`, Python 3.12.14, pytest 9.1.1, and macOS/Darwin 27 on arm64. A fresh environment excluded the retired model packages. The wheel replaced the editable installation before artifact checks. These hashes identify that locally tested candidate, not a later CI rebuild:

| Artifact | SHA-256 |
| --- | --- |
| `quant_brain_mcp-1.1.0-py3-none-any.whl` | `2cc54ae6896f4b4eff0f81089de8ccc9a1a73275a4689aeef9405ec00183b478` |
| `quant_brain_mcp-1.1.0.tar.gz` | `f5219cea69b7f948e1cca9c37db5e06889e04bfb2f9f720b5ac350ad98828126` |

Both archives passed `verify_distribution.py --installed --source-install --expected-revision <implementation-revision>`: exact catalog, absence of model dependencies, package resources, deterministic stdio and authenticated HTTP calls, owner isolation and read-only enforcement. The source archive was rebuilt and installed offline for its own protocol checks. `pip check` passed. `smoke_test.py` passed registration, HTTP health/lifespan and real PNG export. No live provider was used by these checks. CI generates its own revision/hash manifest and verifies those exact bytes before any eligible private artifact upload.

The candidate is proposed in draft PR [#5](https://github.com/paarths-collab/quant-brain-mcp/pull/5); consult its checks for current hosted CI status. This documentation update does not assert that CI has completed.

Implementation used Astra High for contracts and independent critical review, Sol High for backend/adapters/integration checks, and Terra High for bounded watchlist/guidance work. Separate worktrees were integrated by the lead. Process deviation: numerical regression fixtures and implementation were committed together, rather than making the requested separate pre-change fixture commit. The independently supplied expected values and additional review regressions are retained in the tests.

## Remaining release gates and limits

- Optional runtime SEC checks need a configured application/contact identifier. Direct NSE downloads are not needed by the local-first release. Neither provider permissions nor disabled-provider controls have been bypassed; live source checks remain separate from the local candidate.
- Actual Codex CLI local stored-data journeys now passed as recorded above. Live-source client journeys, the desktop UI, ChatGPT and other clients remain unverified. Protocol harnesses alone do not establish those integrations.
- The legacy portfolio endpoint cannot establish all required currency/notional inputs, so affected portfolio-risk fields remain explicitly unavailable. The deterministic internal calculator is tested; this is not a claim that every legacy risk field is now populated.
- The 52-week scanner uses dated coverage, at least 252 observations and conservative gap limits; it is not an exchange holiday calendar.
- BSE, new hosted OAuth, deployment and advanced automation remain deferred.
- License unchanged. Dependency inventory records remaining notice/platform coverage limitations; data-provider terms remain independent. No commercial clearance is asserted.

Delivery remains private GitHub artifacts only, 14-day retention. The delivery job uploads the same files verified in the backend job and requires a private repository/main push. A branch or pull-request run does not publish release artifacts. Release readiness covers only verified local routes; do not advertise pending provider routes as verified.
