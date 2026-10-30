# Filing-to-answer validation

> This page records the earlier explicit-selector milestone. For the current
> document-plus-question implementation, four-round comparison and the latest
> full-suite failure disclosure, see [filing-question-validation.md](filing-question-validation.md).

Checked 22 October 2026 (Asia/Kolkata). All work remains local.

The final full suite completed with **1,093 passed, 2 skipped, 1 dependency warning**.
Both skipped tests require an explicitly configured disposable PostgreSQL database;
that database was not configured. The full run used `NUMBA_DISABLE_JIT=1` to avoid
unrelated compilation overhead. The filing parser and Decimal calculator do not
use Numba. Earlier focused parser/calculator/real-document tests also ran with JIT enabled.

The final authenticated MCP HTTP test completed **8/8 cases** using real public
filing inputs, the production `quant_brain.mcp.http` entry point, SQLite storage and pack export:

| Case | Result |
|---|---|
| Unauthenticated request | Rejected with HTTP 401 |
| Reliance PDF URL through read-only inspection | Computed; no fact/run database created |
| Reliance PDF + Apple SEC data uploaded through HTTP | Four comparisons computed |
| The same documents fetched by official URL | Four comparisons computed; eight calculations saved |
| Retrieve saved evidence and export | Two source documents; valid pack hash |
| Another authenticated owner reads the run | Refused; no contents exposed |
| Apple figures requested before the filing was available | Refused; excluded values absent from pack |
| Reliance standalone versus consolidated figures | Refused with `basis_mismatch` |

The pack includes 15 extracted facts and eight calculations. Indian raw values
were independently checked against the rendered statement. US raw values were
checked against exact SEC JSON pointers and the selected accession. Growth was
independently recomputed using Decimal arithmetic in the real-input tests.

## Failures found by completed end-to-end runs

1. Large uploads initially failed with HTTP 413 because the middleware had a
   1 MiB body cap. The production public entry point now has a bounded 8 MiB cap
   (about 6 MiB combined raw upload bytes after base64 and metadata). Generic and
   internal defaults remain 1 MiB. Header and chunked-body bounds have regression tests.
2. After upload worked, ingesting the same bytes by URL caused an immutable source
   metadata conflict. Acquisition channel is now part of source identity. Upload
   and official-download records share their byte hash without overwriting each
   other. Both ingestion orders have regression tests.

Each test run finished before the corresponding repair. The final full suite and
all eight real HTTP cases then passed.

## Sources and limits

India: [Reliance consolidated statements](https://www.ril.com/ar2024-25/pdf/Consolidated-Financial-Statements.pdf),
PDF page 8, plus [standalone statements](https://www.ril.com/ar2024-25/pdf/Standalone-Financial-Statements.pdf),
PDF page 9. INR is established from the embedded rupee font. `Profit After Tax`
and `Profit for the year` are separate metrics. The supplied Indian publication
boundary is a conservative caller assertion, not independently verified by the parser.

US: [SEC companyfacts for Apple](https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json),
restricted to accession `0000320193-24-000123` (2024 Form 10-K). The API's filing
date is conservatively converted to the following midnight Eastern. A direct
request for the original SEC inline-HTML document was blocked by the source;
inline-XBRL parsing has synthetic tests, not a successful live HTML test here.

Supported annual formats work; scanned PDFs, unknown layouts, unsupported concepts
and ambiguous comparisons refuse. All extracted inputs remain `unverified`;
calculations and exact source locations are reproducible, but extraction is not
an independent audit. These few filings are integration evidence, not an accuracy,
coverage, speed, trading-performance or competitive benchmark. No live model
research job or hosted deployment was tested.

## Local files and reproduction

The raw sources, database, test runner and packs are under ignored
`.quant-brain/filing-validation/`. They are not vendored as public Git fixtures.
`source-ledger.json` records original URLs and byte hashes; retained positive-test
source hashes match the saved pack.

From the repository root, rerun document checks with:

```bash
QUANT_REAL_FILINGS_DIR=.quant-brain/filing-validation/sources \
  PYTHONDONTWRITEBYTECODE=1 python -m pytest -q -p no:cacheprovider \
  tests/test_filing_workflow.py tests/test_real_filing_inputs.py
```

Reproduce the CLI answer pack using a fresh output directory:

```bash
python scripts/ops/analyze_filings.py \
  --manifest .quant-brain/filing-validation/manifest.json \
  --db .quant-brain/filing-validation/cli-rerun.sqlite3 \
  --out-dir .quant-brain/filing-validation/cli-rerun
```

Rerun the real-network HTTP matrix using a fresh output directory:

```bash
python .quant-brain/filing-validation/http_e2e.py \
  --output .quant-brain/filing-validation/http-rerun
```

The HTTP runner uses ephemeral dummy authentication within its own process and
contacts official public sources. It does not call a model or publish anything.
