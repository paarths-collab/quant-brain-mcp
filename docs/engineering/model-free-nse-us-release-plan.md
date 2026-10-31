# Model-free NSE and US release plan

**Status:** implementation candidate prepared; see [execution and verification record](release-validation.md) for current evidence and pending release gates.  
**Baseline reviewed:** 989e56d66b06a0804d128fd4a17560089c3fd466.  
**Prepared and updated:** 2026-10-31, Asia/Calcutta.  
**Intended repository location:** docs/engineering/model-free-nse-us-release-plan.md.  
**Development models available:** Luna 6, Terra 6.1, Sol 6.1 and Astra.

This document preserves the reviewed P0–P9 scope and baseline findings. The original planning review preceded implementation; its historical statements below are not current verification claims. Implementation and current release gates are recorded separately in the execution record. No live deployment or public publication is authorized.

## Local-first amendment (2026-10-31)

The user subsequently selected a zero-paid-subscription local release. NSE listing
downloads are no longer mandatory; user-supplied local registrations and optional
Yahoo corroboration replace that requirement. The catalog is now 85 tools, adding
`register_listings`; yfinance installation and use are optional. Hosted services,
paid feeds and mandatory direct exchange access are excluded. Earlier official
NSE-directory acceptance cases are superseded by the local/provider checks in
[the local-first guide](../clients/local-research.md). Original financial,
ownership, migration and provenance requirements still apply.

## 1. Release objective and boundaries

Deliver one model-free MCP for supported NSE and US company research. The caller's assistant interprets questions and explains results; Quant Brain resolves identities, retrieves supported evidence, performs deterministic calculations and stores research. No embedded inference SDK, model account, model login, hidden model fallback or MCP sampling request may be required by any supported runtime path.

The first supported journeys are:

1. Company review.
2. Peer comparison.
3. Earnings changes.

Market-facing tools use nse_* and us_*. Evidence, calculation and stored-record operations can remain shared. US listing coverage starts with supported NYSE and Nasdaq equities, retaining the actual exchange, security and share-class identity. BSE is deferred.

Existing financial, valuation, thesis and evidence records remain readable. Existing deterministic capabilities must be preserved or explicitly mapped to their replacements before tool retirement. Historical model-generated reports retain their original provenance; they must not be relabeled as deterministically verified.

Delivery remains private GitHub build artifacts after successful CI, with the current 14-day retention. This plan does not authorize public repository visibility, package-registry publication, public plugin publication, live deployment, a license change or rewriting Git history. The README remains a short product overview. Detailed implementation, compatibility and migration instructions belong in engineering and client documentation.

A model used by a coding agent is a development choice. It must not become a dependency of the delivered MCP.

### Core release and hosted-client support

Hosted integrations requiring new authentication, including a new OAuth integration, are deferred. Existing authenticated HTTP and owner isolation remain required for the private core release.

A real client test may use an already authorized configured client and reachable endpoint where relevant. Creating, exposing or deploying an endpoint is outside this plan. If the required client or endpoint is unavailable, record the test as pending; do not substitute a protocol simulation or advertise that integration as verified.

## 2. Review evidence and refinements

Paths below are relative to src/quant_brain/ unless a repository directory such as tests/, requirements/, scripts/ or docs/ is specified.

The supplied numerical counterexamples and the statement about seven watchlist tests are carried forward from the supplied baseline review. This document update rechecked relevant source code, the catalog, branch identity and CI configuration. It did not rerun the application test suite, validate a live financial source or execute a real-client journey.

| Finding | Evidence | Planning consequence |
| --- | --- | --- |
| Deterministic filing and fact services import report types from the model workflow | core/filing_service.py; core/fact_service.py; core/research_workflow.py [S01][S29][S30] | Extract neutral schemas before removing execution; preserve serialized reports. |
| Report evidence URNs derive from the old internal tool catalog | ToolEvidenceURI and ALLOWED_TOOLS in core/research_workflow.py [S01] | Preserve valid historical URNs without importing the retired runtime catalog. |
| Reading an old research report/status can initialize or reconcile the legacy worker | ResearchService._recover_before_read() [S02] | Provide owner-scoped historical reads with no runtime initialization or recovery. |
| Facts already have a model-free enablement path | QUANT_THESIS_ENABLED in core/fact_runtime.py [S03] | Standardize this path instead of rebuilding facts. |
| Permission classification and read-only enforcement depend on exact names | core/tool_policy.py and mcp/server.py [S04][S05] | Require explicit policy entries for renamed tools and aliases; reject unclassified tools. |
| A false 200-day crossover is reproducible | Supplied previous close 99.75 > previous MA 99.50375, current close 101 > current MA 100.00375; scanner nevertheless reports crossover [S06] | Compare each close with its corresponding day's MA using unrounded values. |
| A short series can be described as a 52-week high | Supplied 60-observation counterexample; watchlist implementation [S06] | Define sufficient dated coverage, the price field measured and gap rules. |
| Existing watchlist tests missed these cases | Supplied review reports seven tests passing | Add independent counterexamples before the behavior change. |
| Quote-backed alerts ignore observation freshness | tools/trading/alerts.py [S07] | Establish quote eligibility before trigger/deactivation and retain trigger evidence. |
| Current fast_info quotes can have unknown observation time | market_timestamp=None and freshness_status=unknown in tools/trading/quotes.py [S08] | Under a strict freshness policy, affected alerts stay active and explicitly unevaluated. |
| Portfolio outputs blend individual risk statistics | mcp/legacy.py [S09] | Compute supported portfolio statistics from an aligned portfolio series. |
| Sector output overstates confidence/confirmation and misstates the window | tools/strategies/sector_pipeline.py [S10] | Make output describe actual computations, fetched window and bounded universe. |
| Catalog readiness can mean only one eligible stored fact | core/company_universe.py [S11] | Determine readiness for the requested task, metrics and periods. |
| Existing instrument resolver is NSE-job-specific | core/instrument_resolver.py [S12] | Do not treat it as an already-general issuer/listing resolver. |
| Price loading contains a cross-market suffix retry | core/data_loader.py [S13] | Remove or bypass this retry on every supported public and compatibility path. |
| Annual question planning rejects quarterly and TTM requests | core/filing_questions.py; typed period capabilities in core/company_financials.py [S14][S15] | Route to the appropriate typed workflow; preserve the annual planner's bounded scope. |
| Discovery supports one configured feed per owner/issuer | core/filing_discovery.py [S17] | Preserve existing configurations; no speculative BSE migration. |
| HTTP uses static bearer authentication and does not implement OAuth | docs/clients/mcp-clients.md [S18] | Defer integrations requiring new authentication; retain existing HTTP security and accurate client status. |
| Backend CI installs model-runtime dependencies | requirements/research.txt and .github/workflows/ci.yml [S21][S24] | Verify clean model-free installations without those dependencies masking imports. |
| Delivery rebuilds distributions after backend testing | .github/workflows/ci.yml [S21] | Promote tested bytes or test the final distributions; bind validation to checksums. |
| Distribution verification hardcodes the old tool count | scripts/dev/verify_distribution.py [S23] | Verify the approved catalog fixture, not a permanently fixed count of 66. |

## 3. Shared decisions to settle in P0

### Identity and market boundaries

- Keep existing issuer IDs stable. Add separate listing IDs and provider-symbol mappings.
- Distinguish country, exchange, security and share class. A SEC issuer can have multiple securities/listings; one ticker must not be assumed per issuer.
- Attach financial facts to issuers and market observations to listings.
- Preserve unresolved legacy ticker-only data as readable records with an explicit unresolved state; never silently relabel it.
- Ambiguous matches require selection. Wrong-market inputs fail before price or filing retrieval.
- Remove cross-market suffix fallback. A failed US lookup must not silently return NSE information.
- Do not invent identifiers that the source does not supply.
- Preserve legitimate benchmark/index use in retained analytics, while keeping supported company-equity coverage explicit.

### Evidence and financial meaning

Preserve source IDs/URLs, provider, observation time, retrieval time, reporting period, publication/availability date, currency, unit, scale, accounting basis and calculation input references. Declare schema versions and distinguish reported facts, derived values, assumptions and unknowns.

Fresh retrieval does not establish fresh market observation. Unknown observation time remains unknown. Historical cutoffs must exclude evidence that was unavailable at the selected cutoff, under the project's documented availability policy.

Quarter, YTD, annual, TTM, per-share measures and point-in-time balances have distinct semantics. Do not infer currency from market or sum incompatible metrics.

### Readiness

Return the requested operation, usable inputs, missing or incompatible inputs, coverage limits and concrete supported next actions. Distinguish unavailable, unsupported, ambiguous, provider failure and permission/configuration limits. A company found in a directory is not automatically ready for financial analysis.

### Tool catalog and compatibility

Propose paired search, resolve, quote, history, filing discovery/sync, financials, readiness and peer-comparison entry points. Freeze exact names and schemas only after mapping existing capabilities.

Do not duplicate every shared operation merely to add a prefix. Do not advertise an endpoint without an implemented source route. The release need not contain exactly 66 tools; all 66 baseline operations must have an approved disposition.

Retire start_research explicitly. Never return an unrelated evidence-pack result under its old model-job contract. Preserve historical report reads without invoking the old runtime. Define a migration outcome for unfinished legacy jobs without silently resuming them or claiming they completed.

Appendix A provides the complete baseline inventory and candidate dispositions. These are proposals for P0 to settle, not a frozen replacement catalog.

### Permissions

Assign explicit mutation, network and destructive policy to every tool and retained alias. A read-sounding operation that archives evidence, materializes facts, writes a cache or reconciles jobs still has side effects.

Unknown policy names must fail registration or dispatch according to the agreed policy; they must not silently gain read-only privileges. Annotations are metadata and must agree with enforced behavior.

### Migration and rollback

P0 owns the migration design, synthetic baseline fixtures and preservation assertions. P2 implements the migration and executes its checks. This separates contract design from coding and removes the contradiction in the supplied P0 acceptance.

Document backup and rollback before changing stored data. State whether rollback after new-version writes requires restoring a backup; do not promise an arbitrary downgrade preserves those new writes.

### Coverage and source access

Freeze the actually supported input formats, metric definitions, source routes and operating-system constraints. Do not claim all NSE or US companies have complete financial coverage. Preserve rate limits, source permissions, explicit denials and cache age. A fixture test cannot substitute for a live-source result.

## 4. Development model allocation

These are proposed assignments, not repository-specific model benchmarks or claims that implementation agents have run.

| Model | Role in this plan | Starting effort |
| --- | --- | --- |
| Luna 6 | Approved wording corrections, repetitive configuration, packaging and documentation | High for focused code; Low for mechanical text edits |
| Terra 6.1 | Bounded fixes with explicit examples, clear skill instructions and client-facing checks | Medium; High for the watchlist edge cases |
| Sol 6.1 | Main implementation model for connected backend changes, adapters and integration | High; Medium for straightforward bounded work |
| Astra | Shared contracts, difficult financial reasoning, migrations, authorization and critical review | High; Extra High only where the difficulty warrants it |

Terra is a task-specific option, not a mandatory intermediate rung between Luna and Sol. Use Sol High as the default for substantive backend work. Current official guidance supports this broad allocation; actual quality must be assessed against each task's checks. [D01][D02]

Escalate Luna/Terra work to Sol when scope expands or the cause is unclear. Escalate Sol work to Astra for architectural decisions, consequential financial uncertainty or repeated failures without a coherent diagnosis. After two unsuccessful focused attempts, hand over the evidence and current diff instead of repeating the same approach.

Set subagent models and effort explicitly. Unconfigured agents may inherit the parent's settings. [D03]

## 5. Task index

Size describes reasoning, coordination and consequences of error, not line count or a promised duration. Model/effort assignments are development recommendations. No implementation task is complete.

| ID | Task | Size | Primary model | Dependencies |
| --- | --- | --- | --- | --- |
| P0 | Contracts, compatibility and migration design | Large | Astra High | None |
| P1 | Neutral schemas and embedded-execution removal | Medium | Sol High; Astra review | P0 |
| P2 | Stable identities, migration, model-free setup and enforced policy | Large package; Medium subtasks | Sol High; Astra design/review | P0, P1 for integration |
| P3 | Watchlist, alert and sector-signal correctness | Medium behavior; Small final wording | Terra High; Sol High; Luna approved edits | Reproduce now; P0 before contract/policy changes |
| P4 | Portfolio-risk semantics | Large | Astra method/review; Sol High implementation | Method specification; P0 contract |
| P5 | Strict NSE adapter and tools | Medium | Sol High | P0; P1/P2 for integration |
| P6 | US adapter and tools | Medium | Sol High | Same P0 contract; P1/P2 for integration |
| P7 | Task readiness and three complete journeys | Medium | Sol High | P0, P1, P2, P5, P6 |
| P8 | Shared guidance and actual client use | Medium | Terra High; Sol financial review; Luna packaging | Draft from P0; finalize against P2/P7 |
| P9 | Independent integration review and exact private delivery | Large integration; Medium checks | Astra High and Sol High | P1–P8 implemented and focused checks passed |

At plan creation, P0 is Ready for design and P3/P4 diagnosis is Ready. Contract-dependent behavior changes await their prerequisites. A task becomes Ready only after its scope and acceptance requirements are settled.

Work against approved interface fixtures may begin before a dependency's implementation is merged. Completion still requires integration with the actual dependency. This does not authorize competing edits to centrally owned files.

## 6. Assignable task cards

### P0 — Freeze contracts and compatibility mapping

- **Owner/model:** integration lead, Astra High; Extra High if needed for migration design.
- **Problem/result:** parallel adapters need compatible identity, response, policy and retirement decisions. Produce versioned contracts, the complete 66-operation mapping, migration design and independent contract fixtures.
- **Scope:** core/company_universe.py, core/instrument_resolver.py, core/financial_facts.py, core/tool_policy.py, mcp/server.py, docs/product/tools.md and proposed contract/migration documentation.
- **Dependencies:** none. Central registration, shared schemas, parser interfaces, migration coordination and dependency locks have one integration owner.
- **Acceptance:** reviewed examples distinguish two listings/share classes of one issuer, reject wrong-market inputs, preserve issuer IDs and specify unknown/partial outcomes. Every baseline operation has a proposed replacement or preservation path. Synthetic old-data fixtures and expected preservation assertions are specified. Backup/rollback and unfinished-job handling are explicit.
- **Boundary:** P0 settles design and fixtures. Executing an idempotent data migration belongs to P2. Design for later BSE support without building it or requiring speculative source migrations.

### P1 — Extract neutral schemas and remove embedded model execution

- **Size/model:** Medium; Sol 6.1 High; Astra reviews compatibility and retirement boundaries.
- **Problem/result:** deterministic services depend on report definitions housed in the model workflow. Extract neutral schemas and remove every supported path that initiates embedded agent/model execution.
- **Scope:** core/research_workflow.py, core/filing_service.py, core/fact_service.py, core/research_evaluation.py, core/research_service.py, core/research_store.py, core/research_runtime.py, core/research_graph.py, core/research_tools.py, mcp/internal.py, mcp/server.py and cli/research.py. A neutral report-model module is a proposed addition.
- **Dependencies:** P0.
- **Required behavior:** move the report type and its validation dependencies together; preserve claim/evidence IDs, enum meanings and historical internal-tool URNs without importing an execution catalog. Historical model-review provenance remains historical. New deterministic reports explicitly set market, currency, timezone and verification basis; old NSE/INR defaults must not misclassify US data.
- **Acceptance:** deterministic filing/fact operations work without model packages. Old reports remain owner-scoped and readable. Reading reports/status never initializes or recovers a model worker, launches Codex, asks for model login or requests sampling. start_research is explicitly retired. Unfinished model jobs receive the documented retirement/interruption outcome without fabricated results or deleted history.

### P2 — Implement identities, migration, model-free setup and enforced policy

- **Size/model:** Large integration package divided into bounded subtasks. Astra High reviews identity/migration and authorization boundaries; Sol High implements. Luna handles approved setup-documentation edits.
- **Problem/result:** the agreed contracts must become a safe installed runtime. Add listing identity, preserve stored research, enforce every tool's policy and remove model dependencies from supported setup.
- **Scope:** core/company_universe.py, core/instrument_resolver.py, core/data_loader.py, core/financial_facts.py, relevant stores/migrations, core/fact_runtime.py, core/tool_policy.py, core/diagnostics.py, mcp/server.py, mcp/stdio.py, mcp/http.py, supported CLI/worker commands, scripts/ops/setup_research_desk.py, requirements/ and pyproject.toml.
- **Dependencies:** P0 contracts; P1 neutral schemas for integrated compatibility checks. One integration owner coordinates central registration, shared schemas, migration scripts, parser interfaces and dependency locks.

**P2a — Identity and migration; Sol High, Astra review.** Keep issuer IDs stable and add distinct listing/security/provider mappings. Preserve unresolved legacy ticker-only records with explicit unresolved status. Remove cross-market suffix retry from public and compatibility paths. Test multiple share classes, wrong-market requests before retrieval, ambiguity and provider failure. Execute the P0 synthetic baseline migration; rerun safely, restart and verify facts, sources, archives, reports, theses, watches, feeds and ownership. Exercise failed/interrupted migration and the documented rollback. State whether new-version writes require backup restoration for rollback. No speculative BSE or multi-feed migration.

**P2b — Catalog and policy; Sol High, Astra review.** Register the approved tool surface and aliases with explicit mutation, network and destructive policy. Unknown policy names fail registration/dispatch. Test real enforcement as well as annotations: read-only mode blocks prohibited persistence, including archives, derived facts and cache/state updates. Every new wrapper preserves owner scope and market validation. Settle all 66 baseline dispositions. Replace old count-based assertions with the exact approved catalog fixture.

**P2c — Setup and packaging foundation; Sol High.** Standardize the existing model-free fact enablement path and define legacy configuration handling without reactivating inference. Inventory entry points and retire model-auth helpers explicitly. Remove model-runtime installation from clean CI/setup profiles so it cannot hide accidental imports. Preserve configuration/database locations or migrate them explicitly. Retain supported deterministic workers and optional processing dependencies with accurate platform restrictions.

- **Acceptance:** a clean installed package, launched outside the checkout without model SDKs/accounts/credentials/runtime executables, supports deterministic stdio, authenticated HTTP and the declared CLI/workbench/worker paths. Diagnostics describe actual capabilities and missing data-source/optional dependencies without model access. Dependency checks pass. Old reports read without worker recovery. New tool names cannot bypass read-only or ownership rules.
- **Boundary:** model names in historical records, development guidance and client examples are legitimate. Inspect runtime dependencies/imports/behavior rather than banning model-name strings. P9 performs final integrated installed-package and exact-artifact verification.


### P3 — Correct watchlist, alert and sector-signal behavior

- **Size/model:** Medium behavior package with Small final wording edits. Terra High owns the specified watchlist fixes; Sol High owns alert policy/state and sector behavior; Luna handles final approved labels/documentation.
- **Problem/result:** misleading crossovers, history/confidence labels and missing quote freshness can produce unsupported signals or consume alerts.
- **Scope:** tools/trading/watchlist.py, tools/trading/alerts.py, tools/trading/quotes.py, tools/strategies/sector_pipeline.py, relevant adapters, corresponding tests and tool descriptions.
- **Dependencies:** independent reproductions can begin immediately. Public output and alert-policy changes use P0 contracts; central policy/registration changes coordinate with P2.

**Watchlist acceptance.** Compare previous close with previous MA200 and current close with current MA200. Use unrounded values in predicates; round only display fields. Independently check false and genuine upward/downward crossings, equality, near-threshold rounding and insufficient history. The supplied sequence [1.0] + [100.0] repeated 198 times + [99.75, 101.0] gives previous MA 99.50375 and current MA 100.00375: both closes are already above their corresponding averages, so it must not produce a new upward crossover. Commit the full dated fixture and its expected outcome before changing behavior.

Define what the 52-week high measures, the trailing date window, trading-session assumptions and gap policy. A count of 252 observations does not establish dated coverage, and a 60-observation series cannot justify a 52-week claim. Handle unsorted/duplicate dates and material missing history explicitly.

**Sector acceptance.** Remove candidate-count confidence. Advertised criteria must be evaluated; otherwise describe only the actual implemented scoring/selection. Report the actual fetched window, bounded universe, missing/stale inputs and failures. Apply P0's response migration policy to changed fields. A newly calibrated confidence method or additional strategy gates are separately scoped features.

**Alert acceptance.** Establish a documented eligible-observation policy covering observation timestamp, retrieval timestamp, provider delay, age and market/session context. Unknown/stale quotes do not consume one-shot alerts by default: leave them active and explicitly unevaluated. Fresh/delayed acceptance follows the agreed policy. Return and retain supporting observation/retrieval metadata. Preserve atomic concurrent-poll deduplication and owner isolation; an eligible trigger occurs once.

- **Known limitation:** current fast_info quotes may have unknown observation time. A strict policy intentionally leaves those alerts unevaluated until an eligible timestamped route exists. A new download must not be relabeled as a new market observation.
- **Release condition:** affected retained public tools pass these checks or expose an explicit unavailable result under the approved compatibility contract.


### P4 — Calculate portfolio statistics from a supported portfolio series

- **Size/model:** Large; Astra High defines methodology and independently reviews it; Sol High implements bounded components.
- **Problem/result:** replace blended constituent statistics with valid calculations for a clearly defined supported portfolio.
- **Scope:** mcp/legacy.py, shared risk functions, portfolio callers and tests.
- **Dependencies:** P0 portfolio contract.
- **Required decisions:** holdings/weights, rebalancing, price adjustment, reporting currency, aligned dates, benchmark, horizon, confidence level, percentile convention, estimator and minimum sample/coverage.
- **Acceptance:** independently derived fixtures cover one asset, identical assets, offsetting returns, input reordering, missing histories, insufficient overlap and benchmark mismatch, known benchmark relationships and constant-return series. Do not average constituent R-squared into portfolio R-squared. Review alpha/beta outputs and benchmark context. Unsupported currency combinations or missing FX inputs return explicit limits.
- **Partial coverage:** never silently renormalize a subset and apply that result to the entire portfolio notional. A supported subset scenario must disclose its scope and inputs.
- **Training/holdout acceptance:** preserve existing training-versus-holdout separation and prohibit future-data leakage. A zero-variance or otherwise undefined diagnostic is explicitly unavailable, not a fabricated successful result.
- **Boundary:** correct, explicitly mark unavailable, or map affected outputs before release. A comprehensive multi-currency risk platform is not required.

### P5 — Implement supported NSE tools and adapter

- **Size/model:** Medium; Sol High; separate worker from P6.
- **Problem/result:** expose explicit NSE operations using the shared identity, evidence and calculation contracts.
- **Scope:** proposed markets/nse/ and mcp/market_tools/nse.py (locations to settle in P0), NSE fixtures/tests, and existing listing-directory, quote/history and filing functionality. Central registration changes go through the integration owner.
- **Dependencies:** stable P0 contracts. Integrated model-free acceptance requires P1/P2; work may begin against approved identity fixtures.
- **Acceptance:** every advertised route has a real implementation and explicit coverage. Resolve supported listings accurately; reject US/ambiguous inputs before retrieval. Exercise lookup -> listing resolution -> quote/history -> supported filing acquisition -> financial output on redistributable fixtures. Cover successful/empty responses, permission denial, rate limiting, stale cache and partial failures. Distinguish a valid halted or barless listing from provider failure. Preserve listing-bound prices and issuer-bound financials. A permitted live check records source, time, result and limits separately from fixtures.
- **Boundary:** operator source permissions remain enforced. Do not bypass exchange restrictions, claim all NSE listings have facts, or imply BSE support.

### P6 — Implement supported US tools and adapter

- **Size/model:** Medium; Sol High; independent worker from P5.
- **Problem/result:** expose explicit US operations for supported NYSE/Nasdaq equities while retaining actual exchange and share-class identity.
- **Scope:** proposed markets/us/ and mcp/market_tools/us.py (locations to settle in P0), US fixtures/tests, directory/SEC identity mapping, quotes/history and supported filing discovery/retrieval. Reuse SEC retrieval/rate limiting and supported parsing; central registration remains with the integration owner.
- **Dependencies:** the same stable P0 contracts as P5. Integrated model-free acceptance requires P1/P2.
- **Acceptance:** one issuer can resolve to multiple supported securities/listings without guessing one ticker. Provider-symbol punctuation is handled by explicit mappings. A CIK is an issuer identifier and must not be treated as a security/share-class identifier. Unsupported exchanges/assets and ambiguity have clear outcomes. Wrong-market requests do not retry as NSE. Distinguish listing metadata from financial coverage and SEC issuer facts. Apply source identification/rate-limit rules and retain provenance.
- **Verification:** use positive, ambiguous, missing-data, provider-denied, stale-cache and partial-failure fixtures, plus separately recorded permitted live checks.
- **Boundary:** supported NYSE/Nasdaq coverage is a bounded claim; it does not imply every security or every reporting metric is available.

### P7 — Add task readiness and complete the three research journeys

- **Size/model:** Medium; Sol High; Astra reviews uncertain financial definitions.
- **Problem/result:** replace one-fact readiness with task-specific eligibility and correctly route company review, peer comparison and earnings changes.
- **Scope:** core/company_universe.py, core/company_financials.py, core/earnings_review.py, core/research_analytics.py, core/filing_questions.py, core/filing_parser.py, shared readiness contracts and typed market/workflow entry points. The integration owner coordinates financial-engine edits.
- **Dependencies:** P0, P1, P2 and P5/P6 contracts/implementations. Contract fixtures can support early development.
- **Acceptance:** required metrics/periods/basis/currency/cutoff determine readiness. Missing peers remain visible as unknown. Quarterly values are not substituted with YTD values. TTM requires compatible contiguous additive quarters. Historical cutoff rules and corporate-action/per-share restrictions remain enforced. Unsupported requests return actionable, supported next steps.
- **Routing:** preserve the bounded annual natural-language planner. Route quarterly/TTM work to existing typed period capabilities instead of deleting refusal conditions.
- **Parser scope:** implement only justified, independently checked metric/format gaps required for declared release examples. Broader capex/FCF/debt/share extraction is separately scoped. Existing manually supplied facts and deterministic valuation remain usable.
- **Output:** result, scope, evidence/calculation references, assumptions, unknowns and completion status. Every supported number is bound to source facts and calculation inputs.
- **Boundary:** these are direct tool sequences. A durable orchestration engine is not required for the three release journeys.

### P8 — Package shared skills and client integrations

- **Size/model:** Medium; Terra High owns workflow instructions and client verification; Sol High reviews the financial sequencing against P7; Luna High packages approved content.
- **Problem/result:** make the three working journeys discoverable and repeatable in the caller's assistant.
- **Scope:** resources/mcp-instructions.md, core/dashboard_prompt.py, docs/clients/, proposed canonical SKILL.md/references and small client-specific configuration/metadata.
- **Dependencies:** draft from P0; finalize against P2's actual catalog and P7's working journeys.
- **Acceptance:** maintain one authoritative workflow source with market routing references. Every referenced tool exists. Instructions preserve units, periods, evidence, unknowns and real mutation policies. The MCP works without skills. Skills never ask the server to invoke a model, login to a model or request sampling.
- **Prompt boundary:** company_dashboard currently reads stored research and excludes discovery/ingestion. Preserve this scope or add a separately named broader workflow; do not silently expand it.
- **Actual-client acceptance:** verify at least one complete journey in an actually configured client. Record its market, inputs, tool calls and outcome. Protocol simulations do not count as that client test. Each additional client/journey support claim needs its own evidence.
- **Clients:** provide distinct tested-or-pending entries for Codex, Claude Code, local Claude Desktop where supported, Hermes Agent and hosted ChatGPT. Record versions, transport and authentication. Examples use installed entry points and private credential references. Respect actual OS/extraction constraints.
- **Boundary:** valuation/thesis recipes remain conditional on their input and operational checks. Hosted integrations requiring new authentication are deferred. No plugin publication, new hosting or live deployment occurs.

### P9 — Independent integration review and exact private delivery

- **Size/model:** Large verification/integration package, split into bounded checks. Fresh Astra High review covers financial, migration and ownership changes; Sol High covers ordinary integration, CI and package verification. Luna prepares approved release notes and settled documentation.
- **Problem/result:** isolated passing patches do not establish a usable installed MCP. Verify the integrated revision, its preserved data and the exact files delivered.
- **Scope:** full diff; contract/policy tests; migration and journey fixtures; tests/test_universal_mcp_stdio.py; deterministic replacements/successors for tests/test_research_http.py; existing Linux/Windows jobs and PostgreSQL ownership tests; scripts/dev/build_release.py; scripts/dev/verify_distribution.py; scripts/dev/smoke_test.py; .github/workflows/ci.yml; engineering/client documentation and release validation record.
- **Dependencies:** P1–P8 implemented with focused checks passed. Reviewers receive the original task, actual diff, fixtures and observed results.

**Installed runtime and compatibility.** Install the built package in a clean environment and run from outside the checkout. Exercise actual stdio initialization/tool listing/tool calls and authenticated HTTP calls with deterministic operations. Replace old fake-model/start_research test journeys while retaining useful authentication and ownership assertions. Verify the exact approved tool catalog and every baseline disposition; a different count is acceptable only when the reviewed mapping explains it.

**Correctness and ownership.** Run the relevant integrated suite, existing Linux/Windows jobs and PostgreSQL checks. Preserve documented platform-specific extraction limits; successful Windows workbench checks do not imply unsupported processing features work on Windows. Verify all six market/journey protocol cases, retained valuation/thesis/worker behavior, historical record reads and migration/restart/rollback expectations. Check missing authentication, wrong owner and read-only enforcement for every new mutating operation. No supported path may import/require the retired model SDK, request model login, launch the embedded model runtime, use a fallback or send sampling requests.

**Exact delivered bytes.** The baseline backend tests one build and delivery builds again. Promote the tested distributions, prove byte-identical reproducibility by checksum, or run required checks on the final rebuilt files. Bind the delivered wheel/source archive to the tested revision/version and SHA-256 records using build-info.json and SHA256SUMS. Inspect and install the final wheel; verify the source archive and included instructions/resources. Do not claim an independently rebuilt artifact was tested merely because its source commit matches.

**Private delivery and documentation.** Required repository/workbench/backend CI gates must succeed. Preserve main/non-pull-request private artifact delivery and 14-day retention. Exclude private databases, credentials, environment files and raw operational logs. Keep README concise; place detailed compatibility, limitations and migration/rollback guidance in engineering/client docs. No registry/public release publication, live deployment, visibility/license change or history rewrite.

**Validation record.** Record fixture/protocol, live-source and actual-client evidence separately, including final hashes and relevant environment/version details. Unknown, skipped, blocked or inaccessible checks remain explicit verification gaps. An actual configured client journey is required by P8; do not mark P8 complete using a mock. Candidate readiness covers only the clients and source routes whose support claims are justified.


## 7. Three primary journey acceptance cases

| Journey | Positive completion | Required negative/partial case |
| --- | --- | --- |
| Company review | Resolve issuer/listing; establish required coverage; retrieve/import permitted supported evidence; return comparable financial history with references. | Missing prior period or cash-flow input is shown explicitly; no unsupported growth or completeness claim. |
| Peer comparison | Resolve each company; select compatible definitions/periods/basis; compute through the shared engine; show source/input references. | Keep a peer with missing inputs visible as unknown; no silent currency conversion or incompatible-period comparison. |
| Earnings changes | Select supported current/prior periods; derive eligible quarters correctly; calculate deltas and retain provenance. | Do not present nine-month YTD as one quarter, infer a cause from a changed number, or bypass per-share/corporate-action restrictions. |

Run each case for NSE and US. A stored-data example and an example requiring a supported import/sync route should be distinguished. The release claim must describe the routes actually verified.

## 8. Execution order and coordination

1. **Foundation:** P0 design; reproduce P3/P4 cases in parallel. P1 extraction starts after its schema/retirement boundary is settled. No market worker invents shared contracts.
2. **Implementation:** after P0 freezes the needed contracts, run NSE and US Sol workers in separate worktrees. Rotate the third worker between core P1/P2 work and Terra's bounded P3 fixes. The lead owns shared-file integration. Four slots means at most the lead plus three workers.
3. **Journeys:** integrate P1/P2/P5/P6, finish P7 and validate P8 against the actual tools. P3/P4 fixes must pass before exposing the affected analytics in a candidate release.
4. **Review/delivery:** P9 checks the integrated revision and the exact build. Commits and remote writes follow the user's current authorization and publishing identity rules; planning itself creates neither.

Use one branch/worktree per independent implementation task. Workers hand shared-file changes to the integration owner instead of editing those files concurrently. Consequential review is a fresh task that receives the original requirements, actual diff, independent fixtures and test results.

Select workers for currently ready tasks; all four model types do not need to run simultaneously. Set the actual model and effort explicitly.

Track each task as **Ready -> In progress -> Implemented -> Verified -> Integrated**, with artifact delivery recorded separately. Record the actual model/effort, base/final revision, changed files, commands/results, synthetic/live/client evidence, limitations and integration owner. No implementation task is claimed complete in this document.

## 9. Verification matrix and current status

All implementation checks below are **Not run** in this planning update.

| Check | Fixture/protocol evidence | Live-source evidence | Actual-client evidence |
| --- | --- | --- | --- |
| NSE company review | Not run | Not run | Not run |
| NSE peer comparison | Not run | Not run | Not run |
| NSE earnings changes | Not run | Not run | Not run |
| US company review | Not run | Not run | Not run |
| US peer comparison | Not run | Not run | Not run |
| US earnings changes | Not run | Not run | Not run |
| Legacy facts/reports/theses after migration | Not run | Not applicable | Not run where exposed |
| Watchlist and portfolio numerical regressions | Not run | Separate source check | Relevant caller checks pending |
| Alert freshness and atomic state changes | Not run | Timestamped source check pending | Relevant caller checks pending |
| Codex local integration | Not run | Separate route check | Not run |
| Claude Code / local Desktop | Not run; separate client entries required | Separate route check | Not run |
| Hermes Agent integration | Not run | Separate route check | Not run |
| Hosted ChatGPT requiring new authentication | Deferred | Deferred; no new deployment authorized | Not verified; no support claim |
| Exact delivered wheel/source archive | Not run | Not applicable | Installed-package checks pending |

For each executed check, record tested commit and artifact hash, client/version or test runner, OS/runtime, transport, authentication method, fixture/source reference, timestamp, expected result, observed result and limitations. Store credentials privately; never include them in evidence or artifacts.

Use Passed, Failed, Blocked, Not run or Not applicable with an explanation. Mark limitations at the level of the specific feature/source/client; do not convert a partial result into a universal compatibility claim.

## 10. Release gate

The core private artifact release requires:

- All 66 baseline operations have an approved disposition and the new catalog matches its fixture.
- Supported entry points operate without embedded model dependencies or inference.
- Historical records remain readable, with original ownership and provenance.
- Migration/idempotence/rollback checks meet the documented contract.
- NSE and US identity boundaries and supported source routes are explicit.
- Retained affected watchlist, alert, sector and portfolio outputs pass their correctness checks or are explicitly unavailable under the compatibility map.
- The three advertised research journeys pass installed-package protocol acceptance for both markets.
- Relevant live-source and actual-client claims have their own recorded evidence; unsupported/unverified claims are excluded.
- Required skills/instructions and client configuration are included in the chosen artifacts.
- Required CI gates pass against the exact files delivered; hashes and build provenance match.
- Private artifact delivery and 14-day retention remain intact.

Hosted integrations requiring new authentication are deferred. Existing authenticated HTTP checks and the actual configured-client journey required by P8 remain core gates. A blocked live source or unavailable client is a verification gap; do not mark the corresponding task/support claim complete.

## 11. Deferred work and remaining release decisions

| Follow-up | Scope | Suggested model allocation when prioritized |
| --- | --- | --- |
| F1 — Additional markets and source discovery | BSE, additional US exchanges and genuinely required multi-source discovery/migrations | Astra contract review; Sol implementation |
| F2 — Durable research jobs | Resumable company reviews, progress, cancellation, retries and execution receipts | Astra design; Sol implementation |
| F3 — Hosted authentication and distribution | New OAuth, new hosting, public plugins or published client packages | Astra auth design/review; Sol integration; separate deployment/publication authorization |
| F4 — Broader financial input coverage | Debt/capex/share-count formats and definitions; more complete valuation journeys | Astra financial semantics; Sol bounded parser work |
| F5 — Monitoring inbox and external notifications | New delivery channels, notification state and user controls | Sol; Astra review where consequential |
| F6 — Hosted visual experience | Additional dashboards or client UI | Terra visible experience; Sol backend; separately scoped |

Preserve current explicit-input valuation, thesis, worker and evidence capabilities. Deferral applies to additional coverage or new delivery channels, not deletion of working deterministic functionality.

Final new-tool names, compatibility duration, version increment and freshness thresholds remain P0/P3 implementation-design decisions. Freeze them before dependent changes.

VectorBT and provider-data terms remain a separate release review. This plan does not change those dependencies or equate their terms with the project's MIT license. Consult the pinned [dependency and data-rights review][S31] and retain required notices for the actual delivered dependencies. No new commercial clearance is implied.

The candidate is ready only when the three core journeys pass for both markets, stored research survives the transition, all retained capabilities are accounted for, and installed-package/security/calculation checks pass. Blocked live sources and unavailable clients remain explicit gaps.

## 12. Task handoff template for Codex

Use this template after selecting an approved task:

> Task ID and title:  
> Baseline/worktree:  
> Model and reasoning:  
> Problem and concrete expected result:  
> Relevant files and ownership:  
> Prerequisites and approved contracts:  
> Existing behavior/records to preserve:  
> Acceptance fixtures and checks:  
> Allowed scope and delivery boundary:  
> Handoff: changed files, relevant checks and outcomes, limitations, diff/commit reference.

Instructions to include:

- Implement the selected task against this plan and the approved contracts.
- Keep the supported MCP runtime model-free; model choices apply only to development.
- Preserve owned records and financial/source provenance.
- Coordinate changes to shared registration, schemas, migrations and dependency locks with the integration owner.
- Use independent expected results for financial defects and relevant behavioral checks.
- Report unavailable source/client access explicitly.
- Do not publish packages/plugins, expose an endpoint, deploy, alter visibility/license or rewrite history.
- Stop the selected task at a reviewable implementation/verification handoff; final artifact delivery follows the release gates.

## Appendix A — All 66 baseline public tools

This inventory was extracted from the baseline server registrations. Candidate dispositions below must be settled in P0. They do not freeze replacement names or imply that new endpoints exist. Shared tools that resolve or fetch market data must use explicit listing/market contracts internally; retaining a name never preserves ambiguous cross-market fallback.

| # | Baseline public tool | Candidate disposition / required follow-up |
| --- | --- | --- |
| 1 | generate_optimized_verdict | Replace/map deterministic analysis explicitly; preserve supported calculations, correct portfolio mode in P4, settle market-specific public entry points. |
| 2 | get_company_profile | Market-specific profile entry points only where the adapter supplies supported data. |
| 3 | get_quote | Paired market quote entry points; preserve observation/freshness metadata. |
| 4 | build_trade_plan | Preserve deterministic calculation with explicit listing identity and source policy; settle public placement in P0. |
| 5 | scan_watchlist | Market-specific watchlist entry points using the corrected shared scanner. |
| 6 | price_alert | Preserve owned alert state operations with explicit listing identity and P3 consumption policy. |
| 7 | get_news | Market-specific source route(s) with actual coverage and timestamps; no unsupported paired promise. |
| 8 | find_sector_stock_pipeline_tool | Preserve supported market-specific pipeline; correct claims/window/universe in P3. |
| 9 | analyze_sector_intelligence_tool | Preserve supported market-specific sector analysis; declare actual coverage. |
| 10 | backtest_macd_momentum | Retain shared deterministic strategy calculation; require explicit listing/source context and preserve fees/timing/history semantics. |
| 11 | backtest_macd_trend_follower | Retain shared deterministic strategy calculation; require explicit listing/source context and preserve fees/timing/history semantics. |
| 12 | backtest_mean_reversion_rsi_bb | Retain shared deterministic strategy calculation; require explicit listing/source context and preserve fees/timing/history semantics. |
| 13 | backtest_rsi_mean_reversion | Retain shared deterministic strategy calculation; require explicit listing/source context and preserve fees/timing/history semantics. |
| 14 | backtest_sma_crossover | Retain shared deterministic strategy calculation; require explicit listing/source context and preserve fees/timing/history semantics. |
| 15 | backtest_trend_crossover | Retain shared deterministic strategy calculation; require explicit listing/source context and preserve fees/timing/history semantics. |
| 16 | backtest_volatility_breakout | Retain shared deterministic strategy calculation; require explicit listing/source context and preserve fees/timing/history semantics. |
| 17 | generate_chart_pack | Map chart operations/aliases to preserved canonical behavior; explicit data identity and artifact-write policy. |
| 18 | generate_charts | Map chart operations/aliases to preserved canonical behavior; explicit data identity and artifact-write policy. |
| 19 | plot_charts | Map chart operations/aliases to preserved canonical behavior; explicit data identity and artifact-write policy. |
| 20 | analyze_momentum | Retain shared deterministic analytics with explicit listing/source, periods and coverage; no cross-market fallback. |
| 21 | analyze_technical_levels | Retain shared deterministic analytics with explicit listing/source, periods and coverage; no cross-market fallback. |
| 22 | analyze_trend | Retain shared deterministic analytics with explicit listing/source, periods and coverage; no cross-market fallback. |
| 23 | analyze_volatility | Retain shared deterministic analytics with explicit listing/source, periods and coverage; no cross-market fallback. |
| 24 | analyze_volume | Retain shared deterministic analytics with explicit listing/source, periods and coverage; no cross-market fallback. |
| 25 | analyze_statistics | Retain shared deterministic analytics with explicit listing/source, periods and coverage; no cross-market fallback. |
| 26 | start_research | Retire model execution explicitly; do not repurpose its job-start contract. |
| 27 | get_research_status | Preserve/map owner-scoped historical status reads without worker recovery. |
| 28 | get_research_report | Preserve/map owner-scoped historical report reads without model initialization. |
| 29 | cancel_research | Retire legacy execution control under the unfinished-job migration policy; preserve historical outcomes. |
| 30 | record_fact | Retain shared owned fact ingestion and validation; explicit mutation policy. |
| 31 | get_fact | Retain shared owner-scoped fact access and provenance. |
| 32 | compare_periods | Retain shared typed comparison; enforce compatible periods and actual persistence policy. |
| 33 | calculate_metric | Retain shared deterministic arithmetic and input provenance; enforce actual side effects. |
| 34 | get_run_evidence | Retain shared owner-scoped evidence access and legacy references. |
| 35 | inspect_filing | Retain shared document/evidence operation with explicit source permissions and side-effect policy. |
| 36 | analyze_filings | Retain deterministic filing analysis with neutral report schemas. |
| 37 | review_filing_earnings | Retain bounded annual review; route quarterly/TTM elsewhere through P7. |
| 38 | create_thesis | Retain shared owned thesis creation and explicit mutation policy. |
| 39 | evaluate_thesis | Retain deterministic rule evaluation/checkpoint behavior and provenance. |
| 40 | get_thesis | Retain owner-scoped thesis reads. |
| 41 | list_theses | Retain owner-scoped thesis listing and pagination. |
| 42 | get_company_financials | Market-specific financial entry points over the shared typed engine; map existing issuer-based access. |
| 43 | ingest_company_filings | Preserve shared ingestion with explicit issuer/source context and owner policy. |
| 44 | sync_company_filings | Market-specific synchronization entry points with explicit source permissions. |
| 45 | configure_filing_sources | Retain owned source configuration; preserve existing records and boundaries. |
| 46 | get_filing_source_status | Retain shared source-health access; separate coverage from worker health. |
| 47 | get_filing_original | Retain owner-scoped original/archive access. |
| 48 | watch_company_filings | Retain owned watch configuration; no implicit scheduler start. |
| 49 | poll_filing_watches | Retain explicit deterministic polling with network/mutation policy and deduplication. |
| 50 | configure_filing_feed | Retain owned single-feed configuration; no speculative BSE migration. |
| 51 | list_filing_feeds | Retain owner-scoped feed listing. |
| 52 | discover_company_filings | Market-specific discovery routes; preserve source permissions and actual coverage. |
| 53 | register_companies | Retain catalog registration with explicit issuer/market identity; registration creates no financial coverage. |
| 54 | search_companies | Preserve owned issuer-catalog search; distinguish it from market listing-directory search. |
| 55 | lookup_listed_companies | Paired supported market listing-directory entry points. |
| 56 | screen_universe | Preserve owned fact-based screening with task readiness and explicit universe coverage. |
| 57 | preprocess_filing | Retain supported optional preprocessing and review/provenance flags; explicit side effects. |
| 58 | get_preprocessed_filing | Retain owner-scoped preprocessing-result access. |
| 59 | ingest_preprocessed_filing | Retain reviewed-input ingestion restrictions and source/provenance assertions. |
| 60 | get_system_status | Retain/extend deterministic capability/health reporting without model checks. |
| 61 | list_filing_watches | Retain owned watch listing and accurate operational state. |
| 62 | screen_companies | Preserve explicit financial screening; map overlap with screen_universe without losing behavior. |
| 63 | compare_peers | Market-specific peer entry points over a shared comparable-facts engine; preserve existing owned access. |
| 64 | valuation_scenarios | Retain shared deterministic scenario calculations with explicit assumptions and missing-input rules. |
| 65 | record_guidance | Retain owned sourced guidance records and units/periods. |
| 66 | review_guidance | Retain deterministic sourced review; enforce its actual persistence behavior. |

## Appendix B — Source references

Repository sources are pinned to the reviewed commit. Client/model documentation supports integration choices; it is not evidence that this repository completed a client test.

- [S01] — src/quant_brain/core/research_workflow.py
- [S02] — src/quant_brain/core/research_service.py
- [S03] — src/quant_brain/core/fact_runtime.py
- [S04] — src/quant_brain/core/tool_policy.py
- [S05] — src/quant_brain/mcp/server.py
- [S06] — src/quant_brain/tools/trading/watchlist.py
- [S07] — src/quant_brain/tools/trading/alerts.py
- [S08] — src/quant_brain/tools/trading/quotes.py
- [S09] — src/quant_brain/mcp/legacy.py
- [S10] — src/quant_brain/tools/strategies/sector_pipeline.py
- [S11] — src/quant_brain/core/company_universe.py
- [S12] — src/quant_brain/core/instrument_resolver.py
- [S13] — src/quant_brain/core/data_loader.py
- [S14] — src/quant_brain/core/company_financials.py
- [S15] — src/quant_brain/core/filing_questions.py
- [S16] — src/quant_brain/core/filing_parser.py
- [S17] — src/quant_brain/core/filing_discovery.py
- [S18] — docs/clients/mcp-clients.md
- [S19] — src/quant_brain/resources/mcp-instructions.md
- [S20] — src/quant_brain/core/dashboard_prompt.py
- [S21] — .github/workflows/ci.yml
- [S22] — scripts/dev/build_release.py
- [S23] — scripts/dev/verify_distribution.py
- [S24] — requirements/research.txt
- [S25] — src/quant_brain/core/http_security.py
- [S26] — src/quant_brain/core/filing_monitor.py
- [S27] — pyproject.toml
- [S28] — tests/test_research_http.py
- [S29] — src/quant_brain/core/fact_service.py
- [S30] — src/quant_brain/core/filing_service.py
- [S31] — legal/dependency-review.md
- [D01] — https://learn.chatgpt.com/docs/models
- [D02] — https://learn.chatgpt.com/docs/model-selection
- [D03] — https://learn.chatgpt.com/docs/agent-configuration/subagents
- [D04] — https://learn.chatgpt.com/docs/build-skills
- [D05] — https://developers.openai.com/plugins/build/auth
- [D06] — https://code.claude.com/docs/en/skills
- [D07] — https://hermes-agent.nousresearch.com/docs/user-guide/features/skills

[S01]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/src/quant_brain/core/research_workflow.py
[S02]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/src/quant_brain/core/research_service.py
[S03]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/src/quant_brain/core/fact_runtime.py
[S04]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/src/quant_brain/core/tool_policy.py
[S05]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/src/quant_brain/mcp/server.py
[S06]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/src/quant_brain/tools/trading/watchlist.py
[S07]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/src/quant_brain/tools/trading/alerts.py
[S08]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/src/quant_brain/tools/trading/quotes.py
[S09]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/src/quant_brain/mcp/legacy.py
[S10]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/src/quant_brain/tools/strategies/sector_pipeline.py
[S11]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/src/quant_brain/core/company_universe.py
[S12]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/src/quant_brain/core/instrument_resolver.py
[S13]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/src/quant_brain/core/data_loader.py
[S14]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/src/quant_brain/core/company_financials.py
[S15]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/src/quant_brain/core/filing_questions.py
[S16]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/src/quant_brain/core/filing_parser.py
[S17]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/src/quant_brain/core/filing_discovery.py
[S18]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/docs/clients/mcp-clients.md
[S19]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/src/quant_brain/resources/mcp-instructions.md
[S20]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/src/quant_brain/core/dashboard_prompt.py
[S21]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/.github/workflows/ci.yml
[S22]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/scripts/dev/build_release.py
[S23]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/scripts/dev/verify_distribution.py
[S24]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/requirements/research.txt
[S25]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/src/quant_brain/core/http_security.py
[S26]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/src/quant_brain/core/filing_monitor.py
[S27]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/pyproject.toml
[S28]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/tests/test_research_http.py
[S29]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/src/quant_brain/core/fact_service.py
[S30]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/src/quant_brain/core/filing_service.py
[D01]: https://learn.chatgpt.com/docs/models
[D02]: https://learn.chatgpt.com/docs/model-selection
[D03]: https://learn.chatgpt.com/docs/agent-configuration/subagents
[D04]: https://learn.chatgpt.com/docs/build-skills
[D05]: https://developers.openai.com/plugins/build/auth
[D06]: https://code.claude.com/docs/en/skills
[D07]: https://hermes-agent.nousresearch.com/docs/user-guide/features/skills

[S31]: https://github.com/paarths-collab/quant-brain-mcp/blob/989e56d66b06a0804d128fd4a17560089c3fd466/legal/dependency-review.md

