# Document-question workflow validation

> Historical comparison milestone. The live-price failure below is now repaired. See [current trader workflow validation](trader-use-case.md) for the latest full suite and additional Indian issuers.

Checked 22 October 2026. Local repair branch only; no publishing.

The supported filing workflow accepts an Indian annual statement PDF or a US SEC
companyfacts/inline-XBRL document plus a bounded financial question. It returns
visible selectors, exact source locations, typed units/periods, guarded Decimal
calculations or a clarification/refusal. See [filing-workflow.md](filing-workflow.md).

## Final completed checks

| Check | Observed result |
|---|---|
| Filing, question planner, real-input, fact engine and server-tool regression files | 207 passed, one existing dependency warning |
| Authenticated public MCP and CLI document-plus-question matrix | 8/8 passed |
| Additional Microsoft SEC companyfacts checks | 8/8 passed |
| Additional Home Depot checks, including FY2024 ending February 2025 | 9/9 passed |
| Persisted evidence exports across four Quant rounds | 104 packs verified |
| Whole repository suite | 1,153 passed, **1 failed**, 2 skipped, one existing dependency warning |

The whole-suite failure is the existing live Coca-Cola dividend-return smoke test.
It failed again in isolation. A direct provider diagnostic found 501 rows with
500 non-null closing prices and a missing final close, making both endpoint
returns NaN. This remains a live-price loader/test issue outside the filing
workflow. The suite is not reported as fully passing. Both skips require a
configured disposable PostgreSQL database. Earlier full-suite checkpoints before
the final eight wording regressions passed 1,146 tests.

Tests used NUMBA_DISABLE_JIT=1; the filing parser/calculator does not use Numba.
The public MCP matrix uses the production ASGI app and SQLite with ephemeral
dummy authentication. It exercises upload, question-only planning, lookups,
multiple metrics/issuers, historical cutoff, owner isolation, retrieval and CLI
export. Hosted deployment, reverse proxy, TCP serving and a model research run
were not tested.

## Same four comparison rounds

The original 26 questions and source bytes were frozen: 18 numeric requests,
seven required refusals and one question-only planning request. The corpus is
Reliance FY2025 consolidated/standalone PDFs and Apple's SEC companyfacts
snapshot, selecting accession 0000320193-24-000123.

| Round | Quant correct numeric | Safe refusals | Question-only plan | SEC EDGAR native shared US comparisons | Cyanheads + separate calculator |
|---|---:|---:|---:|---:|---:|
| 1 | 18/18 | 7/7 | 1/1 | 0/8 | 8/8 |
| 2 | 18/18 | 7/7 | 1/1 | 0/8 | 8/8 |
| 3 | 18/18 | 7/7 | 1/1 | 0/8 | 8/8 |
| 4 | 18/18 | 7/7 | 1/1 | 0/8 | 8/8 |

Quant previously answered 10/18 numeric requests and 3/8 shared US requests;
it now answers 18/18 and 8/8. All seven refusal codes match the expected code.
Cyanheads' correct values use later re-reportings: 0/8 pairs came from the
requested original accession. Its growth is calculated by disclosed benchmark
glue; its server returns series. MarkItDown converted all three documents each
round and exposed both numeric tokens for all 14 metric pairs. Token presence
is not financial QA accuracy.

Peers were pinned to sec-edgar-mcp 1.1.0, cyanheads secedgar-mcp-server 0.15.13,
markitdown-mcp 0.0.1a4 and MarkItDown 0.1.4. Their four fully completed runs are
retained as unchanged fixed baselines; final Quant runs use four fresh processes
and databases after the last Quant-only wording repair. The trace-lineage ledger
makes that timing explicit. SEC replay uses identical frozen bytes; cyanheads
receives lossless complete concept histories. No peer algorithm was modified.
No paid or authenticated company product was benchmarked for answer accuracy.

## Completed failures and repairs

All batches finished before the corresponding implementation repair. Original
failures and earlier completed cohorts remain in local validation artifacts.

* Expanded statement coverage fixes the eight original missed requests: Indian
  assets, operating cash flow and basic EPS; US assets, operating cash flow, R&D,
  gross profit and diluted EPS.
* Instant facts and currency-per-share facts now have distinct dimensions. EPS
  never inherits a crore statement scale. JSON pointers escape currency/shares.
* Additional scope checks found annual answers being substituted for quarter,
  forecast and CAGR questions. Those requests now clarify/refuse.
* Named fiscal-year checks found calendar end-year substitution. The parser now
  uses an unambiguous reporting-year anchor and comparative date distance.
* Arithmetic wording checks found reversed subtract-from operands and mixed
  operation precedence. Direction is corrected; unsupported arithmetic clarifies.

## Boundaries

This is evidence of a repair on a known corpus, not an independent accuracy
leaderboard. Repeated rounds measure consistency. The successful Indian issuer
is Reliance. Additional official TCS, HUL and Infosys URLs returned HTTP 403;
those are source-access failures, not parser successes. More issuers/layouts,
OCR, custom concepts, US PDFs, open-ended narrative questions, independently
verified Indian publication dates, restatement/FX policies and hosted/model
validation remain outside this supported flow. US real-input checks use SEC
JSON; inline-XBRL has synthetic tests.

All extracted facts remain unverified. A source hash and reproducible equation
establish content consistency and calculation lineage, not issuer truth.

## Reproduce focused checks

With the local real-source directory configured:

```bash
QUANT_REAL_FILINGS_DIR=.quant-brain/filing-validation/sources \
  PYTHONDONTWRITEBYTECODE=1 NUMBA_DISABLE_JIT=1 \
  python -m pytest -q -p no:cacheprovider \
  tests/test_filing_workflow.py tests/test_filing_questions.py \
  tests/test_real_filing_inputs.py tests/test_fact_engine.py tests/test_server_tools.py
```

Local logs, raw runs, source ledgers, comparison drivers and scorecards are
retained outside Git. Do not add personal runtime paths or downloaded fixtures
to public commits. The locked protocol SHA-256 is
570542a5d487723334b919e6b28e5e7550033191ce76d0777844349a73185a3a.
