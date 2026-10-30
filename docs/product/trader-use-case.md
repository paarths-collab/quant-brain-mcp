# Product use case: annual earnings evidence review

Quant Brain's focused document use case is an **annual earnings evidence check
for non-financial equity swing/position research in India and the US**. A trader
supplies an annual filing and an availability cutoff. The tool returns reported
figures, changes, cash/profit relationships, source locations, coverage gaps and
reproducible evidence for comparing the company’s reported financial statements.

## Why build this

Public trader discussions describe the work of collecting historical cash flows,
copying numbers into Excel, deciding which reporting basis to use, and understanding
why cash-flow patterns differ by sector. These are qualitative examples from an
older community discussion, not a representative survey or new customer interviews.
See [the cash-flow discussion](https://tradingqna.com/t/stock-picking-techniques-insights-from-cash-flow-statements-with-karthik-rangappa/11894)
and [time spent on fundamental checks](https://tradingqna.com/t/how-much-time-you-take-to-check-fundamental-of-stocks-what-should-be-idle-time/14437).

The SEC Chief Accountant's [cash-flow statement discussion](https://www.sec.gov/newsroom/speeches-statements/munter-statement-cash-flows-120423)
explains why investors examine differences between income and cash generation,
and identifies reporting quality and classification concerns. This supports a
source-backed cash/profit checklist; it does not establish a universal cash-flow
threshold or prove a trading strategy.

SEBI's [FY22–FY24 derivatives study](https://www.sebi.gov.in/reports-and-statistics/research/sep-2024/study-analysis-of-profits-and-losses-in-the-equity-derivatives-segment-fy22-fy24-_86905.html)
reports widespread individual losses and significant transaction costs. Those
findings motivate caution about trading claims. This filing feature does not
solve derivatives execution, overtrading or broker costs, and no improvement in
trading returns has been measured.

## What is implemented

`review_filing_earnings(document, company_type, as_of)` is a public MCP tool.
It requires authentication and research storage, uses no LLM, and saves an
owner-scoped evidence run. Retrieve it with `get_run_evidence(job_id)` or the
existing exporter. It is part of the [66-tool public catalog](tools.md); internal
research agents retain their existing restricted filing surface.

The caller must explicitly supply `company_type: non_financial` or `financial`.
The generic cash-conversion checklist refuses the financial profile: banks,
lenders and insurers need sector-specific interpretation. The profile itself is
a caller assertion; the tool does not independently classify the company.

For the latest one/two common annual periods present in the selected filing:

* Show revenue, reported profit and operating cash-flow changes where available.
* Calculate cash flow divided by reported profit and net-margin ratios.
* Flag profit rising while operating cash flow falls; cash flow below positive
  profit; negative operating cash flow; declining cash/profit conversion; or
  declining reported revenue, when supported by the applicable calculations.
* Preserve every flag's calculation IDs and source fact IDs. Rule version
  `annual_earnings_review_v1` is stored with the result.
* Keep zero-denominator and incompatible-period refusals visible. A loss-period
  cash/profit ratio is not interpreted as earnings quality.
* Mark missing core metrics or incomplete checks as partial coverage. An absence
  of flags is not a financial-health clearance.

These are observations about supplied statements. They do not establish business
causes, fraud, price direction, an earnings surprise or a suitable trade. Recent
quarters, current news and market expectations are not part of this annual review.
The result records statement age and these limits.

The profit metric is explicitly recorded: reported net income is preferred when
present; otherwise the separately named profit-after-tax metric is used. The
software does not silently combine separate accounting definitions. A supported
complete revenue-component block can produce an explicitly labelled derived sum,
with an equation and original component source locations.

## Local CLI

Install the research dependencies, including the pinned PDF extractor:

```bash
python -m pip install -r requirements/research.txt
```

Create a manifest with one document, its supported statement pages, identity and
availability. Omit question and comparisons for the defined checklist:

```json
{
  "documents": [{
    "market": "IN",
    "entity_id": "IN:HCLTECH",
    "entity_name": "HCL Technologies Limited",
    "path": "annual-report.pdf",
    "available_at": "2025-10-01T00:00:00+05:30"
  }],
  "as_of": "2026-01-01T00:00:00Z"
}
```

The example availability is a conservative assertion, not independently verified
publication timing. Omit `pages` for automatic primary statement discovery.
For US companyfacts, select an explicit accession in the document.

```bash
python scripts/ops/analyze_filings.py --manifest manifest.json \
  --db .quant-brain/earnings.sqlite3 --out-dir .quant-brain/earnings-pack \
  --earnings-review --company-type non_financial
```

Supported document/question analysis remains available through `inspect_filing`
and `analyze_filings`. PDF extraction now uses physical layout coordinates and
supports day-first/month-first statement dates and numeric Indian date columns.
Lookups, accounting basis, money scales, EPS units, historical availability and
source hashes retain their existing guards.

Public upload bodies retain the 8 MiB bound; larger original reports use reviewed
official URLs or the local CLI. HCLTech, Wipro, Asian Paints and ITC official hosts
are now on the reviewed HTTPS list. PDFs may be up to 40 MiB, with automatic
discovery across up to 1,000 source pages and up to 100 selected statement pages.
The original ITC report fits this expanded PDF bound. HTML/JSON retain 20 MiB. Scanned PDFs,
arbitrary layouts and unrecognized concepts remain unsupported.

## Earlier validation on 22 October 2026

The counts below describe the earlier manual-page run. Parser 3.1 adds automatic
discovery and auditable component revenue; see the filing workflow for its contract.

* Complete repository suite: **1,171 passed, two skipped, one existing dependency
  warning**. The skips require an unconfigured disposable PostgreSQL database.
* Additional original Indian filings: **28/28 checks** across HCLTech, Wipro and
  Asian Paints: 14 metric pairs checked through explicit selectors and again
  through document-plus-question planning. These are 14 pairs, not 28 independent
  company samples. Values, dates, units and growth were checked against a frozen
  oracle recorded independently from parser output.
* Real Indian earnings-review checks: **4/4**, including saved/exported review packs for
  all three issuers and a Wipro review through the local CLI. A separate real Apple
  earnings review and evidence export also passed for the US path.
* Public authenticated MCP/CLI matrix: **12/12**, including the large original
  HCLTech report fetched by official URL, persisted review metadata, owner
  isolation, the financial-profile refusal and the historical cutoff.
* The original Reliance/Apple cases remain a separate frozen regression corpus;
  its final four-round score and source verification are retained in the local
  comparison artifacts. Commercial products and host-model behavior were not
  newly benchmarked for this feature.

HCLTech and Wipro produce a profit-up/cash-flow-down review flag on the tested
annual periods. In that earlier run, Asian Paints produced partial coverage
because its statement lists revenue components without a printed total. Parser
3.1 closes this gap with a disclosed component sum; Total Income is still never
substituted for revenue.

The earlier failing live-price test is also repaired. Single-stock downloads and
probe recoveries remove non-finite/non-positive equity closes without filling
prices; entirely invalid rows become a provider failure. Multi-stock histories
preserve gaps rather than fabricate observations. The live dividend-return test
compares raw and adjusted prices on the same valid dates. Price-quality metadata
records dropped rows and the last valid bar; exchange-session completeness is not
asserted.

Every test batch finished before its corresponding repairs. Earlier failures, including the whole-report timeout and the subsequent PDF text-order regression,
source-byte hashes, independent expected values, actual results, evidence packs
and runtime details remain local outside Git. Those artifacts document the historical validation batches, not a current release or deployment state.

## What still needs validation

The next product validation is direct interviews and observed tasks with equity
traders: can they reproduce an answer from the pack, identify missing evidence,
and complete their existing review with fewer transcription errors? Measure
completion time and errors before claiming savings. A larger unseen filing set,
financial-sector policies, quarterly workflows, narrative evidence, independently
verified publication timing and execution/cost-aware trade planning remain future
work. This feature has no measured trading edge.


## Automatic-report validation on 22 October 2026

Parser 3.1 passed the complete repository suite: **1,187 passed, 2 skipped**, with
one existing dependency warning. The skips require a disposable PostgreSQL database.
**38/38** numeric/interface checks passed over 19 metric pairs from the full
Asian Paints, HCLTech, Wipro and ITC originals, each through selectors and question
planning with no page numbers. This covers four issuers, not 38 independent samples.

The public authenticated MCP/CLI matrix passed **18/18**, including original
423-page HCLTech, 520-page Wipro and 412-page ITC downloads from official URLs,
complete Asian Paints earnings-review coverage, US and mixed-market regression
checks, as-of and profile refusals, owner isolation and CLI exports. All four
Indian originals passed the CLI earnings review without page numbers.
**13 saved/exported evidence packs** passed **175 artifact checks** for hashes,
independent expected values, arithmetic, derivations and page provenance.

Each test batch completed before repairs. The failed collection, header regression,
identity/note-reference failures and sandbox localhost-socket errors were retained;
completed final batches passed. This evidence demonstrates the tested workflow,
not unseen-PDF coverage, competitor superiority or trading returns.
