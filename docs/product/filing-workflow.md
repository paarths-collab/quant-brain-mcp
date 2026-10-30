# Filing-to-answer workflow

The workflow accepts an Indian or US filing, extracts supported monetary facts,
checks compatibility, calculates requested comparisons and saves a source-bound
answer pack. It uses no model calls. Omit `comparisons` and ask a supported English financial question to plan the
metric, annual periods and operation. The plan is returned in the evidence pack.
Explicit comparison selectors remain available. This is bounded statement analysis, not a
general investment recommendation or an independently audited extraction system.

## Accepted documents

* India: text-based annual income, cash-flow and balance-sheet PDFs with an explicit consolidated or
  standalone heading, currency/scale, dated year-end and positioned fiscal-year
  columns such as `2024-25` or dated balance-sheet columns. Independent
  side-by-side panels are parsed separately. Basic/diluted EPS uses currency per
  share and a scale of ones, regardless of the statement monetary scale. The document cover is checked for the supplied company
  name even when only statement pages are selected. INR may be established by an
  embedded rupee font when text extraction loses the glyph. The Indian identifier
  is caller-supplied; its ticker mapping is not independently resolved.
* US: SEC companyfacts JSON with an explicit **single accession number**, or SEC
  inline-XBRL HTML with standard US-GAAP concepts, whole-entity duration or instant contexts
  and monetary units. Company name and CIK must match the supplied identity.
  SEC JSON values retain their JSON-pointer location and accession. Segment facts,
  custom concepts and unsupported transforms are omitted rather than guessed.
* Public `quant_brain.mcp.http:app` accepts an authenticated request body up to 8 MiB,
  including base64 and metadata (roughly 6 MiB of combined uploaded bytes).
  Use official URLs or the CLI for larger documents, up to the parser's 40 MiB
  PDF limit (20 MiB for HTML/JSON). Internal/generic middleware retains a 1 MiB body limit;
  research roles should use URLs. Reverse proxies must allow the intended body
  size too. Concurrency admission and chunked-body bounds still apply.
* PDFs are limited to 40 MiB. Omit `pages` for automatic discovery across at most
  1,000 source pages and 10 million scanned text characters. At most 100 candidate
  statement pages receive coordinate extraction; visible primary headers are checked
  again. Discovery fails closed on its bounds, rather than silently truncating. The
  isolated child has a 45-second CPU and 70-second wall limit (Linux address-space
  ceiling: 768 MiB). Scanned/image PDFs still require OCR elsewhere.
* Automatic discovery prefers explicitly consolidated statements, then standalone.
  Supply document `basis` to request one, or name one basis in the question. A
  conflicting document/question basis is refused. Unknown/ambiguous basis is not
  guessed. Optional explicit `pages` remains available with the 100-page cap.
  Discovery policy, source/candidate/selected pages, issuer-identity audit-cover
  pages and pages contributing facts are retained in `run_metadata.page_selections`.
  Convenience currency translations and note/audit prose are excluded from facts.
* HTML and JSON retain the 20 MiB parser limit. Public upload bodies retain 8 MiB;
  larger original files use official URLs or the local CLI.

Supported income-statement metrics include revenue, net income and operating
income when their explicit supported labels/tags are present. Indian `Profit
After Tax` is a separate metric (`profit_after_tax`) from `Profit for the year`
(`net_income`): they can differ through associate/joint-venture income.
No arbitrary prose or table row is interpreted as a financial fact.

## Local CLI

Create a JSON manifest. Document paths are relative to that manifest. Paths are
accepted only by the CLI; remote MCP tools cannot read arbitrary server files.

```json
{
  "question": "How did annual revenue change?",
  "as_of": "2026-01-01T00:00:00Z",
  "documents": [{
    "market": "IN",
    "entity_id": "IN:RELIANCE",
    "entity_name": "Reliance Industries Limited",
    "path": "sources/statement.pdf",
    "source_url": "https://www.ril.com/ar2024-25/pdf/Consolidated-Financial-Statements.pdf",
    "pages": [8],
    "available_at": "2025-08-07T00:00:00+05:30"
  }],
  "comparisons": [{
    "operation": "compare_periods",
    "inputs": [
      {"document": 0, "metric": "revenue", "period_end": "2024-03-31"},
      {"document": 0, "metric": "revenue", "period_end": "2025-03-31"}
    ]
  }]
}
```

The example's availability is a conservative caller assertion, not a date proved
by the parser. Supply a defensible publication boundary for your own document.
The parser does not equate a signature/approval date with public availability.
For US JSON use `market: "US"`, `entity_id: "US:0000320193"`, company name
`Apple Inc.`, and `accession: "0000320193-24-000123"`. Its SEC `filed` dates
provide availability; the parser conservatively uses the **next midnight Eastern**
because the API does not establish intraday availability.

```bash
python scripts/ops/analyze_filings.py --manifest manifest.json \
  --db .quant-brain/filing-runs.sqlite3 --out-dir .quant-brain/answer-pack
```

The command writes `evidence.json` and `evidence.md`. Outputs are not overwritten.
Exit 0 means all comparisons computed; 2 means a completed pack has refusals;
1 means invalid input, source failure or an unavailable output.
The evidence pack's SHA-256 detects changed contents; it does not prove authorship.

## MCP and research integration

* `inspect_filing(document, comparisons, as_of)` is read-only and is available to
  the internal research roles as well as authenticated external callers. The quant
  role is instructed to use it for supplied filing comparisons and retain its
  refusal codes and source locations. It returns extracted facts and reproducible
  calculations, without database writes or LLM calls.
* `analyze_filings(documents, comparisons, as_of, question)` accepts up to three
  documents and twenty comparisons and saves an owner-scoped completed run.
  It requires `QUANT_THESIS_ENABLED=1` or the existing `QUANT_RESEARCH_ENABLED=1` setup. `get_run_evidence(job_id)` and
  `scripts/ops/export_evidence_pack.py` can retrieve/export it. Filing runs have their
  own table, so legacy worker restart recovery cannot invalidate completed runs.
* MCP document dictionaries use `content_base64` for bytes, or `url` for bounded
  retrieval from reviewed official hosts. `source_url` describes an uploaded
  document's origin but does not authenticate it. URL downloads use public DNS
  pinning and revalidate redirects. A blocked site produces an explicit provider
  failure; it is never silently replaced by a scraper, model answer or fake fact.
* A comparison selects exactly two inputs by zero-based document index, metric
  and period end. `basis`, `currency`, and `period_start` can disambiguate.
  Operations are `ratio`, `difference`, `pct_change` and `compare_periods`.
  The last returns both absolute difference and percentage change.

## What is enforced

Availability is checked against the explicit `as_of`, or now if absent. Unknown
or late figures cannot enter returned/stored facts, report excerpts or calculations.
Missing values remain missing; a dash is not treated as zero. Conflicting matches
are refused. Accounting-concept changes require reconciliation, rather than a
silent alias substitution. Basis, entity, currency and period checks use the
existing Decimal engine. Cross-currency and cross-entity comparisons are refused;
this workflow does not fetch FX rates. A 52/53-week comparison is allowed only
with the explicitly extracted convention and carries an extra-week warning.

Run, facts, snapshots, calculations and links commit atomically. A failed save
leaves no partial run. Repeated identical imports reuse immutable fact content.
Changed source bytes, publication metadata or acquisition channel have a different source identity.
Uploading a file and later downloading the same bytes creates distinct acquisition
records sharing the same content hash; neither overwrites the other.
SEC revisions require an explicit different accession. There is no automatic
restatement reconciliation or current-to-historical substitution.

All extracted facts retain `extraction_status: unverified`. Reports use
`verification_basis: deterministic_extraction` and claim state
`source_extracted_calculated` for arithmetic and `source_extracted` for lookups; they never populate AI-verified claim IDs.
The pack preserves the original source hash, raw units, exact locations,
normalized inputs, equations, warnings and refusals. This establishes how the
answer was produced, not that issuer disclosures are true or that every PDF
layout is supported.

Legacy `start_research` still accepts NSE tickers. India/US support here is for
document-based analysis; it does not silently expand the legacy market resolver
or validate global stock symbols. A live six-role model run is a separate test.

## Validation

`tests/test_filing_workflow.py` uses authored synthetic fixtures for unit tests.
Real filing downloads and answer packs belong under ignored `.quant-brain/`,
not in Git fixtures. Check exact raw values/locations independently before using
a real pack as evidence of extraction accuracy. A couple of successful company
filings establish a bounded integration test, not a general accuracy benchmark.


## Document plus question (parser 2.1)

`analyze_filings(documents, question=...)` and
`inspect_filing(document, question=...)` accept omitted or empty `comparisons`.
The same CLI manifest can omit that field. The planner is a bounded, deterministic
English financial grammar, with no model calls. It supports reported metric
lookups, annual growth/absolute changes, same-period differences and net/gross/
operating margin ratios. It exposes `run_metadata.question_plan` with its selectors,
assumptions and method. Ambiguous requests return a reviewable clarification;
valuations, forecasting and arbitrary narrative research remain unsupported.

For example: “How did operating cash flow change from FY2023 to FY2024?” or
“What was diluted EPS in FY2024?” A question without years uses the latest one
or two annual periods inside the selected filing, and records that assumption.
For multiple issuers, growth is calculated separately in each issuer's currency;
no raw cross-company/currency subtraction is invented. A question's explicit
as-of cutoff is enforced, and conflicting argument/question cutoffs are refused.

US companyfacts can supply market, CIK and registrant name automatically. Select
an accession in the document, name the accession in the question, or explicitly
name a unique filing vintage such as “the 2024 10-K”. Multiple possible original/
amended filings require clarification. A generic FY2024 metric question never
silently chooses the latest revision. Indian documents still need market IN and
a defensible availability boundary; a supported audit-cover heading can supply
the name. A generated IN:DOC_ identifier identifies this document's company name;
it is not a verified exchange ticker. Unknown availability remains excluded.

Balance-sheet facts carry `period_type: instant` and equal start/end dates.
Annual income/cash flow/EPS carries `duration`. Instant/duration arithmetic needs
an explicit averaging policy and is refused in this workflow. EPS carries
`kind: per_share`, currency and scale `ones`; it cannot be combined with ordinary
money. US instant dates must be anchored by an annual duration in the same
accession. Fiscal 52/53-week flow comparisons keep their existing warning.

The whitelist now includes cash-flow metrics, R&D, gross profit and cost of
revenue, plus balance-sheet assets/liabilities/equity/cash and basic/diluted EPS
when explicitly reported with supported labels/tags. This does not imply every
issuer layout or custom concept is covered. Lookups use operation `lookup` with
one selector; existing arithmetic operations still require two.


Named fiscal years are distinct from calendar end-years. US companyfacts uses one
unambiguous reporting `fy` at the selected filing's latest annual statement end
as an anchor, then maps comparative annual periods by their date distance. It
does not label every comparative number with the reporting filing's `fy`. This
supports US retailers whose FY2024 ends in calendar 2025. Inline XBRL needs an
unambiguous `dei:DocumentFiscalYearFocus` for named-FY planning. If the label cannot
be established, use an exact period end or clarify; calendar-year, quarterly,
forecast, CAGR and unsupported aggregation requests are never silently answered
with an unrelated annual value. Fiscal labels are echoed in calculation inputs.

The question planner preserves the direction of “subtract X from Y” and “Y minus X”
for two same-period metrics. Mixed operations, unsupported percentage-of wording,
margin changes and ordered year subtraction require clarification or explicit
selectors. A temporal “difference between” follows the reported new-minus-old
comparison convention. Planner method version 2 is saved with the selectors.

## Annual earnings checklist

`review_filing_earnings` adds a defined non-financial company checklist with source-linked flags and explicit partial coverage. The local CLI supports `--earnings-review --company-type non_financial`. See [the use case and validation](trader-use-case.md). PDF parser 3.2 uses coordinate-based text extraction and supports day/month-first dates and numeric Indian date columns; money, EPS, basis and availability guards remain in force.


## Revenue components and automatic reports

When a primary annual statement presents `Revenue from operations` as a heading
with exactly `Revenue from Sale of Products`, `Revenue from Sale of Services` and
`Other Operating Revenue`, the parser can derive the total. The component block
must close at Other Income/Total Income, with all three numeric components in
each period, one basis/currency/scale and no unknown or duplicate component.
Dashes are unknown, never zero. An explicit reported revenue total takes precedence.
Other Income and Total Income are never substituted for revenue.

The derived revenue fact is labelled `derived revenue from operations`, uses a
`derived:` source locator, and remains unverified. `run_metadata.derivations`
retains the sum equation and all component fact IDs; those facts retain original
PDF row/page/column locations and the original full-file hash. Lookup and growth
answers explicitly disclose the derived sum. Cutoffs remove both unavailable
facts and their derivation metadata. Completed earnings reviews reuse one parsed
input instead of downloading/parsing the report twice.

This is an annual filing evidence workflow for India and US equities. It supports
checking revenue/profit/cash conversion before further company research. It does
not establish earnings surprises, recurring profit, trading signals or investment
returns. Continuing/discontinued-operation warnings require analyst attention.

Parser 3.2 preserves supported Unicode negative signs and refuses ambiguous signs.
New fact/source identities identify the parser version. Existing facts are not
rewritten: review older imports affected by ambiguous signs and reimport their
retained originals. Changed values remain revision candidates; no automatic
restatement reconciliation or split adjustment is performed. Caller currency and
identity assumptions, along with extracted assurance qualifications, remain in
the saved snapshot provenance. Cross-document EPS comparisons are refused when
split/bonus consistency has not been independently established.
