# Thesis Watch

Save measurable assumptions behind a company thesis, evaluate new financial
evidence and see which selected rules changed. The MCP returns the numbers,
periods, source locations, exact arithmetic and remaining gaps behind each result.
This feature builds a durable comparison between research sessions rather than
requiring a fresh narrative answer every time.

## Product scope

The current release implements four tools on the existing authenticated server:

| Tool | Purpose |
| --- | --- |
| `create_thesis` | Save an immutable hypothesis and 1–20 numeric assumptions against baseline fact IDs. |
| `evaluate_thesis` | Append a dated checkpoint using new stored facts; report breaches, recoveries and missing evidence. |
| `get_thesis` | Retrieve the definition, latest report and recent history with embedded evidence. |
| `list_theses` | List the authenticated owner's saved thesis summaries. |

An assumption is `met`, `breached` or `unknown`. The overall result is `breached`
if any selected rule fails, otherwise `incomplete` if any cannot be evaluated,
otherwise `holding`. A breach can coexist with incomplete coverage; always show
coverage alongside status. These labels evaluate the chosen rules, not whether
the company is a good investment or the narrative hypothesis is true.

The four thesis tools evaluate stored evidence **on demand**. Separate filing
ingestion and sync tools can update owned theses after collecting permitted
filings. An optional local CLI worker can poll registered filing watches; it is
not installed or started by registering a watch or installing dependencies. An
operator must configure and run it separately. No notification delivery is
provided, and source truth is not guaranteed. The optional model research
workflow remains a separate feature.

## Quick demonstration

With Python 3.12 and `requirements/base.txt` installed:

```bash
python scripts/demos/demo_thesis_watch.py
```

The checked-in [example](../../examples/thesis-watch.json) contains **invented facts
for DEMO:ACME**, clearly labelled synthetic throughout. It needs no network,
account, model or broker. It demonstrates:

| Evidence | Revenue change from saved baseline | Margin | Result |
| --- | --- | --- | --- |
| Annual baseline | Revenue 100 crore | 25% | Defines the reference, not a checkpoint |
| Next annual period | 15% | 24% | Both rules met |
| Following annual period | 5% | 18% | Both rules newly breached |
| Following annual period | 20% | 22% | Both rules recovered |
| No observations supplied | Unknown | Unknown | Incomplete; earlier values are not silently carried forward |

The selected thresholds are revenue change **at least 10% since the saved
baseline**, and margin **at least 20%**. This is not a year-over-year forecast or
a rolling-baseline calculation. Rule thresholds are examples chosen by the user.

To keep the demo's state and export its complete evidence bundle:

```bash
python scripts/demos/demo_thesis_watch.py \
  --db .quant-brain/thesis-demo.sqlite3 \
  --output .quant-brain/thesis-evidence.json
```

The output file must be new. A repeated run can reuse the SQLite database;
source facts remain immutable and a new thesis is registered. Without `--db`,
the demo uses and removes a temporary database.

## Enable the real MCP tools

Complete the [local authenticated server setup](../ops/getting-started.md#run-the-original-mcp-server-locally)
once. Before starting the server, set:

```bash
source .quant-brain/local.env
export QUANT_THESIS_ENABLED=1
export QUANT_RESEARCH_DB="$PWD/.quant-brain/theses.sqlite3"
python -m quant_brain.mcp.http
```

`QUANT_THESIS_ENABLED=1` enables thesis tools, stored fact tools and deterministic
saved filing workflows. It does not enable research agents, sign in to Codex or
consume model allowance. Fact/thesis tools need the base requirements; install
`requirements/research.txt` additionally for supported PDF/filing extraction.

Only against a dedicated disposable database/owner, exercise the synthetic
scenario through the actual MCP protocol. Remote mode refuses to write without
the explicit `--allow-synthetic-writes` option:

```bash
source .quant-brain/local.env
python scripts/demos/demo_thesis_watch.py --url http://127.0.0.1:8000/mcp --allow-synthetic-writes
```

The command uses the private client token, initializes MCP, discovers the tools,
records the synthetic facts, creates and evaluates a thesis, then retrieves its
history and list. A failure exits nonzero. All synthetic entries are stored
under the owner identified by the bearer token; use a separate test owner or
local database for demonstrations.

## Use real evidence

1. Call `analyze_filings` with a supported annual disclosure and explicit
   comparisons or a supported financial question. It returns saved `facts` with
   IDs and source locators. Alternatively, use `record_fact` with the full typed
   fact and source snapshot contract. Manual entry remains unverified.
2. Register the baseline fact IDs with `create_thesis`. `entity_id` must exactly
   match the facts; filing issuers use `IN:` or `US:` identities. A market ticker
   such as `TCS.NS` is not automatically resolved to a filing issuer.
3. Save a subsequent supported disclosure or sourced facts, then submit one
   `fact_id` per `assumption_id` to `evaluate_thesis`.
4. Read `coverage`, every assumption's status, arithmetic and evidence, plus
   `changes.new_breaches`, `changes.recoveries` and `changes.became_unknown`.
   Retrieve later with `get_thesis`; its latest report carries the same evidence.

For example, after recording a baseline revenue fact named `revenue-fy2023`:

```json
{
  "entity_id": "IN:EXAMPLE",
  "title": "Revenue expansion thesis",
  "hypothesis": "Revenue will remain at least 10% above the saved annual baseline.",
  "as_of": "2024-06-01T00:00:00Z",
  "assumptions": [{
    "id": "revenue-growth",
    "label": "Revenue change since baseline at least 10%",
    "baseline_fact_id": "revenue-fy2023",
    "measure": "pct_change",
    "operator": "gte",
    "threshold": "10"
  }]
}
```

Use the returned `thesis.id` with `evaluate_thesis`:

```json
{
  "thesis_id": "<returned thesis id>",
  "as_of": "2025-06-01T00:00:00Z",
  "observations": [{"assumption_id": "revenue-growth", "fact_id": "revenue-fy2024"}]
}
```

These are request examples, not real issuer facts. Source ingestion, accounting
identity and availability must be established before registering them.

## Rules and arithmetic

| Measure | Calculation | Threshold unit |
| --- | --- | --- |
| `value` | New fact's raw numeric value × its scale factor | Money in currency ones; percent in percent; ratio/count/per-share in their declared units |
| `pct_change` | `(new − baseline) / abs(baseline) × 100` | Percent; positive non-percent baseline required |
| `difference` | `new − baseline`, after scale normalization | Same underlying units; percent differences use percentage points |

Operators are `gte` (at least) and `lte` (at most), with inclusive boundaries.
Thresholds and financial values are decimal strings; binary floats, NaN,
infinity and oversized numbers are refused. For a monetary threshold of one
crore INR, specify `"10000000"`, not `"1"`. This release performs no FX conversion
inside a thesis check.

Supported periods include annual and quarterly durations, derived trailing-twelve-month (TTM) periods, and instant balances. Baseline and observation must have compatible entities, metrics,
definitions, kinds, currencies, basis, fiscal conventions and period classes.
New annual and quarterly observations must follow the baseline without overlap. Rolling TTM windows may overlap; the report warns about overlap and compares against the fixed baseline.

Missing, foreign, future, incompatible and unavailable observed facts produce
`unknown`, never a fabricated value or a passing rule. Future fact payloads are
excluded from the returned evidence. A missing baseline prevents registration.

## History, ownership and availability

- Theses and checkpoints are scoped to the authenticated owner. Unknown and
  foreign thesis IDs have the same not-found response. Internal research agents
  do not receive these four write-capable tools.
- Definitions are immutable; register a new thesis to change thresholds or the
  hypothesis. Reports retain their input facts and source metadata.
- Repeating the same thesis, normalized `as_of` and observation mapping returns
  the original checkpoint. A different checkpoint must advance `as_of`.
  Concurrent writers cannot silently fork the history; a losing writer retries.
- Observations cannot move backwards in period. Different revisions for the
  same observed period require strictly later availability; ambiguously dated
  or older revisions are refused, including after a missing-evidence checkpoint.
- `as_of` must be timezone-aware and cannot be in the future. Known public
  availability and source-publication dates must precede it. These dates are
  supplied/extracted metadata, not independent attestation of publication.
- Server-generated `created_at` records actual registration/evaluation time.
  A historical `as_of` does not prove a hypothesis was written at that time,
  and this feature is not a historical decision-replay engine.
- There are at most 100 theses per owner and 100 checkpoints per thesis.
  `get_thesis` returns the last three checkpoints by default; `history_limit`
  accepts 1–10 and includes `total_checkpoints` and `history_truncated`.
  `list_theses(limit)` accepts 1–100 and returns summaries.
- SQLite transactions, immutable facts and stored payload hashes detect ordinary
  data corruption. They do not make the history tamper-proof against a database
  administrator. A corrupted record fails closed.

## Verification

On 29 October 2026, the full local suite passed **1,268 tests**, with 21 explicit
optional integration skips. The 31 feature cases passed, including 24 src/quant_brain/core/demo
cases in the separate lean dependency environment. The real Python MCP client
completed the synthetic journey against the running authenticated HTTP server
(15 tool calls). The original market smoke also passed all six real-provider
calls with 41 tools discovered. One existing upstream Pydantic settings warning
remains. Synthetic transitions are a functional check, not a real investment
outcome or a live filing-collection test.

Run the feature checks:

```bash
python -m pytest -q tests/test_thesis_engine.py tests/test_thesis_service.py \
  tests/test_thesis_mcp.py tests/test_thesis_demo.py
```

Tests cover Decimal arithmetic, scale normalization, threshold transitions,
missing/future evidence, unsupported periods, stale revisions, source links,
owner isolation, retries, quotas, concurrent writers, corruption, deterministic
filing extraction into thesis checks, and the original authenticated MCP HTTP
surface. The CLI demo additionally supports a real socket-based MCP check above.
These results do not establish live automatic disclosure collection, model
research quality, investment performance or the hosted service's deployed state.

SEC filing watches can update owned theses when the separately run worker polls due watches. Registration does not start a worker or send notifications. See the [Research Desk guide](research-desk.md). The original synthetic annual demo above remains available.

### Local dashboard and synthetic demo boundaries

Both Streamlit dashboards require an explicit loopback bind. The repository configuration defaults to `127.0.0.1`, disables Streamlit usage statistics, and hides exception details. A non-loopback override stops the app before research state is accessed. If launching outside the repository directory, pass `--server.address 127.0.0.1 --browser.gatherUsageStats false --client.showErrorDetails none`. These are single-user apps without shared-user authentication.

The CLI demos use disposable temporary databases by default. Remote `--url` mode refuses to run without `--allow-synthetic-writes`; use that option only with a dedicated disposable demo database/owner because it persists invented facts and theses. The research demo never registers a filing watch for a synthetic issuer, so it does not leave a provider polling job behind.

Thesis threshold and valuation amount inputs show explicit scales and their normalized engine values. Value/difference thresholds use currency ones or count after conversion; percentage changes use percent, not a monetary scale. Shares, net debt and market cap have separate count/money scale controls.
