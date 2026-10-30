# Filing reliability

Filing sync checks available sources, records gaps, and keeps previously stored evidence when a provider fails. A source-bound fact is still unverified: a hash identifies retained bytes and a locator identifies the extracted row, but neither independently audits an issuer's accounts. A recent retrieval does not establish that every disclosure has been found or that the reported financial period is current.

## Configure sources and sync

On the authenticated MCP server, enable `QUANT_THESIS_ENABLED=1` and use the same owner and database as the Research Desk. Call `configure_filing_sources(entity_id, documents)` with zero to four reviewed official HTTPS document URLs. An empty list removes the configured links. Each entry uses the [filing document schema](../product/filing-workflow.md): supply `url`, `market`, `entity_id`, `entity_name`, a timezone-aware `available_at` and `expected_period_end` in `YYYY-MM-DD` format. Include `accession`, `pages` or `basis` when needed for that filing. For a PDF whose currency symbol cannot be read as text, `currency_hint` can record an operator-confirmed `INR` or `USD`; verify the unit on the source page first. A source currency that conflicts with the hint is refused. A configured `source_url`, if provided, must match `url`. URLs must be on the code's reviewed official-host allowlist, with no credentials, query or fragment; redirects are checked too. Upload a document when its URL cannot be used.

This configuration was exercised against the [NSE-hosted TCS filing](https://nsearchives.nseindia.com/corporate/TCS_CORPCS_12012026155209_Post_BM_SE_Letter_final.pdf). Page 8 uses a drawn rupee symbol, so the example supplies currency only after checking the rendered source:

```json
{
  "entity_id": "IN:TCS",
  "documents": [{
    "market": "IN",
    "entity_id": "IN:TCS",
    "entity_name": "Tata Consultancy Services Limited",
    "url": "https://nsearchives.nseindia.com/corporate/TCS_CORPCS_12012026155209_Post_BM_SE_Letter_final.pdf",
    "available_at": "2026-01-13T00:00:00+05:30",
    "expected_period_end": "2025-12-31",
    "basis": "consolidated",
    "pages": [8],
    "currency_hint": "INR"
  }]
}
```

The expected period must match the latest period extracted from the report, so a new report at an old URL is rejected if it does not match the configured period. On the first successful import, the source configuration pins the document hash atomically with its facts. Changed bytes are refused for the same publication time and report period until the revision is reviewed and the publication metadata updated. Changing extraction pages, company-name spelling or a currency hint does not bypass that pin.

The availability time for a configured document is a caller assertion and must be checked against the release. `sync_company_filings` checks recent SEC 10-K/10-Q filings for US CIKs, configured document links and any configured issuer feed. The SEC default is eight filings, with a maximum of twelve. Set `QUANT_SEC_USER_AGENT` to an application or organization name and public contact before SEC access. Individual configured links cover only those documents; a separately configured feed can discover new URLs.

For example, the official [NSE RSS directory](https://www.nseindia.com/static/rss-feed) lists the [Integrated Filing – Financials feed](https://nsearchives.nseindia.com/content/RSS/Integrated_Filing_Financials.xml). Configure it with `configure_filing_feed` using a canonical issuer ID, the full issuer name, `market="IN"` and `feed_timezone="Asia/Kolkata"` for its timezone-free dates. The feed contains multiple issuers; discovery matches entries to the configured name, examines at most 32 entries and returns at most eight candidates or review items. `discover_company_filings` reports candidates without importing facts; sync retrieves and validates supported documents. Unrecognized layouts, missing dates and ambiguous evidence require review. Discovery covers only the configured feed and does not guarantee all filings were found.

Feed publication time and first observation are recorded separately, with the original feed archived and hashed. For an automatically discovered document, availability cannot precede either the feed observation or the first observation of the document bytes. An explicit historical `as_of` therefore cannot backdate newly discovered evidence. Omit `as_of` for a live refresh, or supply it to enforce an earlier cutoff. No guessed dates are used.

`lookup_listed_companies` searches cached official NSE or SEC directory metadata, while `register_companies` selects issuers for the owner’s catalog. Listing or registration does not establish financial coverage: supported filings must be ingested before facts can be used. Directory failures and cached-only responses are reported, and the returned source hash and cache age describe the evidence used.

Use `get_filing_source_status(entity_id)` to inspect the last check, attempts, coverage, last successful live check, stored fact count, latest reported period and latest fact availability. Sync reports `live_checked`, `partial`, `cached_only`, or `failed` according to what succeeded. Compare retrieval time, disclosure availability and financial period separately. Existing facts remain available after a failed check; failure does not establish that a later disclosure does not exist.

## Offline recovery and original documents

`sync_company_filings` defaults to `allow_cached=false`. Set `allow_cached=true` to permit an eligible saved official document to be replayed after a live retrieval failure; `max_cache_age_hours` defaults to 24 and accepts 1–8760. Access-denied responses do not trigger cache replay. A cached result retains its original retrieval time, is marked `cached_only` when no live import succeeded, and does not by itself create a new thesis checkpoint. The scheduled watch worker uses the default without cache replay. A live source alongside cached or failed sources can produce a `partial` check. Cache reuse covers configured document retrieval, not a substitute for SEC discovery.

Retained originals are owner- and issuer-scoped. `get_filing_original(entity_id, archive_id)` verifies the stored bytes and returns metadata, byte count and SHA-256, not the document itself. To export an original locally to a **new** private file:

```bash
python scripts/ops/export_filing_original.py --db .quant-brain/research.sqlite3 \
  --owner local-research --entity-id IN:TCS --archive-id ARCHIVE_ID \
  --output ./filing-original.pdf
```

The destination must not already exist. Handle the exported document under its source's terms; do not add downloaded reports to a public repository. Local archive limits and source receipts are described by the implementation; an archive does not verify the correctness of parsed values.

The archive currently permits 500 distinct originals and 160 MiB per owner, with unchanged downloads deduplicated. Reaching capacity refuses new archival writes rather than evicting cited evidence. Export and plan storage before reaching that bound. POSIX exports use mode `0600`; Windows file privacy depends on the account's filesystem permissions. A one-shot filing worker exits unsuccessfully for degraded, failed or lost-lease checks so a scheduler can detect the problem.

Run `python scripts/demos/demo_filing_reliability.py` for the synthetic, offline failure and recovery demonstration. It uses invented data and does not establish live provider access.

## Extraction and live-validation limits

SEC companyfacts and inline XBRL support bounded annual, quarterly and year-to-date durations. Supported Indian Ind-AS XBRL instances include the NSE integrated financial filing taxonomy where issuer identity, context, basis and units agree; unsupported or conflicting contexts are skipped or refused. Indian text-based PDFs support annual statements and a narrow interim statement layout with explicit aligned three-, six-, nine-, twelve-month or year-ended headings, readable dates, explicit basis and units, and March fiscal-year ends. The parser refuses ambiguous periods and does not label year-to-date values as quarterly. Not every issuer or report layout is supported, scanned PDFs are not OCRed, and extracted facts need review against the source.

An authenticated MCP run retrieved the NSE TCS original, checked its retained hash and extracted 12 revenue and profit facts. Its December 2025 quarter revenue of ₹67,087 crore and profit for the period of ₹10,720 crore matched the rendered statement. This validation required the caller-confirmed `currency_hint="INR"`; without it the parser refused the unreadable currency and it warns when the hint is used. This is one operator-assisted layout check, not universal issuer coverage.

The official Apple Q4 FY2025 PDF was retrieved, but its mixed quarterly and annual PDF layout was refused without facts. SEC, Microsoft and Infosys live probes returned HTTP 403, so those routes remain unverified in this environment.

Automated exchange access is now off by default. The operator permission gate,
finite storage/retention rules, separate capacity errors and backup sizing are
documented in [self-host operations](selfhost-operations.md). Cached originals and
permitted uploads do not require another exchange request.
