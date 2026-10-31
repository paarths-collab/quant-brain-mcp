# Model-free release candidate: execution record

Date: 2026-10-31. Candidate version: 1.1.0. Baseline: `989e56d66b06a0804d128fd4a17560089c3fd466`.

The reviewed [P0–P9 plan](model-free-nse-us-release-plan.md) has been implemented as a private release candidate. This is not a claim that live providers or supported client products have been verified. No existing user database was migrated and no service was deployed.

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

## Remaining release gates and limits

- Runtime SEC checks need an explicitly configured application/contact identifier; NSE retrieval needs its configured permission. Neither has been bypassed. Directory-format research is not a runtime integration pass.
- Actual Codex/ChatGPT/other client journeys remain pending an authorized configured client and reachable endpoint. Local stdio/HTTP protocol checks are distinct from those client checks.
- The legacy portfolio endpoint cannot establish all required currency/notional inputs, so affected portfolio-risk fields remain explicitly unavailable. The deterministic internal calculator is tested; this is not a claim that every legacy risk field is now populated.
- The 52-week scanner uses dated coverage, at least 252 observations and conservative gap limits; it is not an exchange holiday calendar.
- BSE, new hosted OAuth, deployment and advanced automation remain deferred.
- License unchanged. Dependency inventory records remaining notice/platform coverage limitations; data-provider terms remain independent. No commercial clearance is asserted.

Delivery remains private GitHub artifacts only, 14-day retention. The delivery job uploads the same files verified in the backend job and requires a private repository/main push. A branch or pull-request run does not publish release artifacts. Release readiness is conditional on the pending source/client gates; do not advertise those integrations as verified.
