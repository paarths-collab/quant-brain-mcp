# Financial fact contract

Financial claims are built from comparable, typed facts. The model may *request* a
computation; a deterministic engine performs it over fact IDs or refuses with a typed
error. Nothing here does I/O, reads a clock or uses floats.

Code: `src/quant_brain/core/financial_facts.py` (models, errors), `src/quant_brain/core/fact_engine.py` (operations).

## Objects

| Object | Purpose |
| --- | --- |
| `SourceSnapshot` | One retrieved document: provider or url, `retrieved_at`, optional `published_at`, sha256 `content_hash`, `document_id`, `rights_policy`. Retrieval time is not availability time. |
| `FinancialFact` | One typed number: entity, metric, `Decimal` value (or `None` plus a required `missing_reason`), `scale`, `kind`, `currency`, `raw_value`/`raw_unit` as extracted, period, fiscal convention, `basis`, `available_at`, `source_id`, `source_locator`, `extraction_status`. Immutable. |
| `Calculation` | Result of an approved operation: deterministic sha256 `id`, `inputs` echoing original units beside normalized values, `value` as a decimal string, `output_unit`, `checks_passed`, `warnings`, `as_of`, `conversion_policy`. |
| `ResearchReport` / `Claim` | Existing objects in `src/quant_brain/core/research_workflow.py`. A `calculation` claim should cite a `Calculation.id` as its method rather than carry prose arithmetic. |

`ConversionPolicy` carries explicit FX rates (`"USD->INR"`) with a required source and
as-of. There are no default or guessed rates, and inverse rates are not derived.

## Typed errors

All subclass `FactContractError` (`code`, `message`, `details`, `to_dict()`); `details`
names the offending fact ids.

| Code | Meaning | Raised when |
| --- | --- | --- |
| `insufficient_evidence` | Data absent or unusable | value is `None`, denominator or old value is zero |
| `not_available_as_of` | Not provably public yet | `available_at` is later than `as_of` or unknown; FX rate dated after `as_of` |
| `unit_mismatch` | Kinds not comparable | operands differ in kind; `pct_change` on a percent fact |
| `entity_mismatch` | Different entities | `entity_id` differs and `allow_cross_entity` is false |
| `fx_required` | Currencies differ | monetary operands differ and the policy has no explicit rate |
| `basis_mismatch` | Standalone vs consolidated | bases differ, or either is `unspecified` |
| `period_mismatch` | Periods not comparable | see period rules |
| `provider_rate_limited`, `provider_auth_failed`, `provider_unavailable` | Reserved for provider adapters | not raised by the engine |

Invalid facts (unknown scale/kind/currency, float or non-numeric value, naive datetime)
fail pydantic validation; they are never converted silently. Wrong operand count or an
unknown operation is a `ValueError`.

## Operations and check order

Approved: `ratio` (a / b, `ratio`), `difference` (a - b, ones or percentage points),
`pct_change` (`[old, new]`, (new - old) / |old| x 100, `percent`); `compare_periods(old, new)`
returns `pct_change` and `difference`.

Checks run in order: (1) availability as of `as_of` (aware datetimes; unknown
`available_at` is refused when `as_of` is given; `available_at == as_of` is allowed), run
first so a not-yet-public fact never leaks "missing" or "zero denominator" details;
(2) values present, denominator nonzero; (3) kind; (4) entity; (5) currency; (6) basis; (7) period.

Period rules: `ratio` needs identical start and end. `pct_change`, and `difference` of the
same metric, need the same metric and fiscal convention (warns when both are unspecified), comparable duration class
(month, quarter, half-year, year, or within 1 day; FY 365 vs 366 is fine, quarter vs year
is not) and non-overlapping periods (warns when the gap exceeds 1 day) (`pct_change` also requires old before new). A
same-metric `difference` inside one period needs `same_period=True`; different metrics
always need the identical period.

## Numeric bounds and precision

Fact values and FX rates take str/int/Decimal only (no floats, NaN, Infinity, non-ASCII
digits) with at most 30 significant digits and an adjusted exponent in [-30, 30]; anything
else is a validation error. Arithmetic runs at 80 digits, so add, subtract and multiply are
exact for bounded operands (including FX products) and only division results are rounded
to the engine's precision (80 significant digits). Operands differing in their last (30th)
digit therefore still give a nonzero `pct_change`. Any `decimal.DecimalException` inside
`calculate` surfaces as `insufficient_evidence`.

## Identity and immutability

The `Calculation.id` hashes, per input, the fact id, entity, metric, kind, scale, currency,
raw text and unit, exact `value`, normalized value, period, fiscal convention and basis,
plus operation, equation version, conversion policy and `as_of` (in UTC). The same fact id
twice in one call is refused (`ValueError`). `Calculation.inputs`/`warnings`/`checks_passed`
are tuples of read-only mappings and `ConversionPolicy.fx_rates` is a read-only copy.

`raw_value` stays beside the number: if it contains exactly one number (a leading minus or
parentheses mean negative) it must equal `value`; otherwise it is provenance only.

## Missing stays missing

A confirmed zero is a value; `None` carries a reason and is never coerced to 0.
`fact_coverage` counts zeros as present, lowers coverage for missing facts, keeps their
reasons, and returns `None` (unknown) for empty input.

## Not implemented / limits

Verified against `src/quant_brain/core/fact_provider.py`, `src/quant_brain/core/fact_service.py`, `src/quant_brain/core/fact_engine.py`,
`src/quant_brain/core/fact_runtime.py`, `src/quant_brain/core/research_tools.py` and `src/quant_brain/mcp/server.py`:

- **Bounded filing extraction is implemented.** [Filing workflow](../product/filing-workflow.md) parses supported Indian annual-statement PDFs and US SEC companyfacts JSON/inline XBRL, including original source locations. It does not support every layout, OCR or custom taxonomy. Extracted facts remain unverified; no independent source audit is claimed.
- **The generic FactProvider seam still has no live adapter.** The filing workflow ingests explicit documents/official URLs rather than configuring an automatic fundamentals provider in `src/quant_brain/core/fact_runtime.py`. `record_fact` remains caller-supplied and unverified.
- **Research roles can inspect filings.** `inspect_filing` is on the internal allowlist and performs source-bound extraction plus guarded arithmetic read-only. The five stored fact tools remain external-only; `analyze_filings` persists a separate owner-scoped run. Legacy `start_research` remains NSE-only.
- **No FX rate source.** Only explicit rates in `ConversionPolicy` are used, with the
  `fx_rate_source` and `fx_rate_as_of` the caller supplies. Without one, cross-currency
  operands raise `fx_required`. Inverse rates are not derived.
- **No reconciliation of standalone and consolidated figures.** Differing bases raise
  `basis_mismatch`; nothing is adjusted.
- **No restatement workflow.** A revised figure needs a new fact id; different content under
  an existing id is refused (`src/quant_brain/core/fact_store.py`).
- **No live provider reliability data.** Nothing measures provider availability or latency;
  the cache windows are fixed constants.

## Storage and service

Code: `src/quant_brain/core/fact_provider.py`, `src/quant_brain/core/fact_store.py`, `src/quant_brain/core/fact_service.py`.

**Providers.** A `FactProvider.fetch(FactRequest)` returns a `ProviderResult` that is either
facts (with the `SourceSnapshot`s they cite) or a confirmed-empty answer carrying a reason,
or it raises `ProviderRateLimited`, `ProviderAuthFailed` or `ProviderUnavailable`. It never
returns facts on failure. `FactRequest` is `entity_id`, `metric`, explicit `period_start` and `period_end` (facts carry
no period label, so a label could not be verified) and an optional aware `as_of`; all of it, `as_of` included, is
the cache key. A result for a different entity, metric or period is treated as a provider
failure and never returned.

**Cache.** `FactProviderCache` (thread-safe, LRU-bounded, injectable clock) keeps three
outcomes apart: `found` (TTL 900 s), `empty` (300 s) and `failure` (short: rate-limited 30 s,
unavailable 15 s, auth-failed 120 s, because a revoked credential will not recover in
seconds and retrying only burns quota). A cached failure is re-raised as a fresh exception of
the same type with the same message and details; it is never returned as an empty result, and
an empty result is never raised as a failure. Failures never populate `found`. After expiry
the provider is retried and a success replaces the failure. The cache is per provider and
credential (the key has no owner).

**Store.** `FactStore(path=None)` uses the `QUANT_RESEARCH_DB` file like `ResearchStore`
(WAL, foreign keys, busy timeout, `BEGIN IMMEDIATE` writes, mode 0600, created on first use,
nothing at import or construction). Tables, all `PRIMARY KEY (owner, id)` with an index on
`(owner, job_id)`:

| Table | Columns |
| --- | --- |
| `fact_snapshots` | `owner, id, job_id, payload JSON, created` |
| `facts` | `owner, id, job_id, entity_id, metric, payload JSON, created` |
| `fact_calculations` | `owner, id, job_id, payload JSON, created` |

Every read and write is owner-scoped; another owner's rows read as `None` or empty.
Snapshots, facts and calculations are immutable: re-adding identical content is a no-op
(the first `job_id` link is kept), different content under an existing id raises
`ValueError` (a revision needs a new id). Bounds: 5000 facts, 5000 calculations and 5000
snapshots per owner, 64 KiB per payload, 2000 characters per string, 200 for ids, owner and
job id; exceeding one raises `ValueError`. Payloads are validated through the pydantic
models on read; a corrupted row raises `FactStoreError`, never partial data. A confirmed
zero and a missing value (`None` plus `missing_reason`) round-trip unchanged.

**Service.** `FactService(store, provider, cache, research_store)` raises typed
`FactContractError`s. `record_fact` requires the fact's snapshot to be supplied or already
stored for that owner (no provenance, no fact: `insufficient_evidence`) and keeps
`extraction_status` as given (default `unverified`). `get_fact` returns the fact, its
snapshot and `normalized_value` (decimal string) or the `missing_reason`; unknown ids and
other owners' ids both give `insufficient_evidence` "fact not found". `fetch_fact` goes
through provider and cache: found facts are stored; confirmed empty raises
`insufficient_evidence` "provider confirmed no data"; failures re-raise the typed provider
error; nothing is stored or invented in either case, and with no provider configured it
raises `provider_unavailable`. `calculate_metric` and `compare_periods` load facts by id
(all must belong to the owner), run the engine and save each `Calculation` idempotently
(`save=True`). `coverage` counts unknown ids as missing with reason "not found". 
`get_run_evidence` requires a research job owned by the caller (other owners' jobs look
identical to unknown ones) and returns evidence, source retrievals and retrieval counts (from
`evaluate_report`), claims, verification, trace and warnings only when the job is completed
with a report; otherwise those sections are `null` and `report_available` is false. Facts,
calculations and `fact_coverage` linked by `job_id` are always included.

**Job links.** A fact, snapshot or calculation is immutable and can serve several jobs, so
job membership lives in `fact_job_links(owner, job_id, kind, id)` (primary key on all four;
kind is `snapshot`, `fact` or `calculation`). It is written idempotently whenever a row is
added with a `job_id`, including when the row already exists, and by `FactStore.link`.
`list_facts`/`list_calculations(job_id=...)` and `get_run_evidence` read through it. A saved
`calculate_metric`/`compare_periods` with a `job_id` also links its input facts and their
snapshots; `save=False` links nothing. The `job_id` column on the row records only the first
writer.

**Atomic fetch.** `FactStore.add_batch` stores all snapshots, facts and links of one provider
result in a single transaction; any conflict stores nothing. When `request.as_of` is set,
returned facts whose `available_at` is unknown or later than `as_of` are dropped before
storing; if none remain, `fetch_fact` raises `not_available_as_of` (naming the excluded ids)
and the cached provider result is left as found, not turned into a failure. Ids are stripped
on reads as on writes; an empty id is a `ValueError`. A completed job whose stored report no
longer validates raises `insufficient_evidence` "stored report is invalid". Cached provider
failures are rebuilt from their code with the base `Provider*` class, so provider subclasses
with custom constructors are safe.

## Run record and claim states

`ResearchReport` carries three server-computed, optional fields (reports stored earlier still
validate; the model-facing `Findings`/`Claim` schemas are unchanged and never contain them):

- `as_of`: aware datetime, defaults to `created_at`. The research workflow does **not** enforce
  as-of on model web research; only the fact engine does. `run_metadata.not_checked` says so.
- `run_metadata`: server-known facts only: `workflow` (depth, role labels run), `invocation_count`,
  `max_invocations`, `tool_allowlist_size`, `runtime` (`kind` codex/scripted/unknown by runtime
  class, `model` only if the runtime exposes one, else null), `cost_usd: null` with
  `cost_basis: "not_measured"`. No code version is recorded. Null means unknown.
- `claim_states`: claim id -> `state`, `reasons`, `evidence_retrieval` (`retrieved`, `failed`,
  `not_attempted`, `no_record`, `tool_evidence`). States, in precedence order: `unverified` (not in
  the auditor's `verified_claim_ids`), `withheld` (verified, but the final outcome is
  `insufficient_evidence`), `downgraded_failed_source`, `downgraded_tool_failure` (the claim cites a
  `urn:tool:quant_internal:<tool>` whose observed MCP call failed or did not complete, from the
  same execution events as the partial-execution warning; the reason names the tool),
  `downgraded_unretrieved_source`, `model_reviewed_verified`. The last is still an AI reviewer assessment, not attestation. A claim
  outside `verified_claim_ids`, or one with a `failed` retrieval, cannot hold it. Validation also
  requires `evidence_retrieval` keys to be evidence the claim cites, and a non-empty
  `claim_states` to cover every claim (empty stays valid for older reports). `as_of` may be
  earlier than `created_at` (historical questions). `runtime.model` is kept only if it matches
  `[A-Za-z0-9._:/@+-]{1,100}`, else null. States are derived after the existing
  outcome/confidence/warning logic and change none of it.

`get_run_evidence` returns all three as `as_of`, `run_metadata`, `claim_states`; they are null
unless the job is `completed`. The evidence pack export forwards all three (`pack_version` 1.1).

## Evidence pack export

`scripts/ops/export_evidence_pack.py --owner OWNER --job-id ID --out PATH [--markdown PATH] [--db PATH] [--force]`
writes the output of `get_run_evidence` for one job as a JSON pack (`pack_version` "1.1"). It
adds `generated_at` (UTC), a `limitations` list and a `sha256` over the canonical JSON of the
body (sorted keys, compact separators, without the `sha256` field), so edits are detectable.
Nothing is recomputed or fetched. Unknown jobs, other owners' jobs (same "not found" message)
and jobs that are not `completed` write no files and exit non-zero. Existing output files are
refused unless `--force`. The optional Markdown is a view of the same data, with the sources'
retrieval state, calculations in their original units, coverage as numerator/denominator, and the report's `claim_states`
and `run_metadata.not_checked` stated plainly. Version 1.1 adds `as_of`, `run_metadata` and `claim_states`
(null for jobs without a report); `verify_pack` still verifies version 1.0 packs, which lack them.


### Statement and per-share dimensions (equation version 1.2)

FinancialFact adds `period_type` (duration by default for existing records, or
instant with equal start/end dates) and `kind: per_share` with required currency
and scale ones. EPS raw/output units are currency/share. Calculations echo and
hash period type. They refuse mixing instant and duration operands or per-share
and ordinary monetary kinds. Annual snapshot changes compare ordered distinct
instant dates without pretending those balances are income-period amounts.
Existing stored records decode with the duration default; they are not rewritten.

`fiscal_year` is optional and records the named reporting year when it can be
established, separately from period-end calendar year. It participates in the
calculation identity and input echo. Missing labels do not prevent exact-date
selectors, but named fiscal-year question planning refuses to guess them.
