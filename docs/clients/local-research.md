# Local research without paid services

Run on your own computer with Python 3.12. No hosted database, broker account,
paid feed or embedded-model API key is required. Your MCP client has its own
account requirements; the server does not run a model.

Install the base runtime (or `requirements/research.txt` for PDF extraction), then
install the package:

```sh
python -m venv .venv
.venv/bin/python -m pip install -r requirements/research.txt
.venv/bin/python -m pip install --no-deps .
```

Use the corresponding Python executable on Windows. Configure your MCP client to
launch the installed `quant-brain-stdio` executable. Set `QUANT_RESEARCH_DB` to your
private local database and `QUANT_STDIO_OWNER` to a stable local owner name. Leave
`QUANT_YFINANCE_ENABLED=0` and `QUANT_EXCHANGE_FETCH_ENABLED=0` for local-only work.

## Local company workflow

1. Call `register_listings` with user-supplied identity. Example synthetic item:
   `{"exchange":"NSE","symbol":"SYNTH","entity_id":"IN:SYNTH","security_type":"EQUITY","name":"Synthetic Company","currency":"INR"}`.
   Pass an array under `listings`. US records use the actual issuer's ten-digit
   CIK (`US:0000000101` is a synthetic example), not a guessed identifier.
2. Search/resolve the local catalog. It contains only registered records and does
   not claim coverage of every listed company. Registration does not verify an
   exchange, security identifier, source URL or financial fact.
3. Import lawfully obtained supported filings, or record sourced facts with their
   exact reporting periods, availability dates, units and accounting basis.
4. Use market financials/readiness/peer tools. Missing facts remain unavailable;
   user-declared listing identity is kept separate from financial evidence.

`register_listings` is atomic and owner-scoped. Read-only mode rejects it. It does
not overwrite externally corroborated identities or silently reassign issuers.

## Optional Yahoo provider

```sh
.venv/bin/python -m pip install -r requirements/yfinance.txt
export QUANT_YFINANCE_ENABLED=1
```

Pass that setting to the launched MCP process; it is not automatically read from
`.env`. It opts into Yahoo calls, not direct NSE scraping or a paid service.
Provider terms remain applicable. yfinance is unofficial; data access, coverage,
freshness and continued availability are not guaranteed. No downloaded market
dataset is bundled or redistributed by this package.

`nse_search_companies(query, refresh=True)` requests bounded Yahoo discovery.
`nse_resolve_company(query, refresh=True)` checks one exact `.NS` provider symbol,
its NSE exchange and equity type; it never tries BSE or another symbol on failure.
Names require candidate selection. The result is labeled provider-reported,
not official NSE verification. Currency/security identifiers are not invented.
Then quote/history tools may use that confirmed mapping; stale identity must be
refreshed. Unknown observation times remain unknown and cannot trigger strict
freshness alerts. With the provider disabled or absent, market-data calls explain
what is unavailable while local research remains usable.

US directory discovery can use the free SEC public APIs with a privately configured
application/contact identifier. Yahoo corroboration for live US market data is
also optional. Local registered US issuers support imported research without either.

Direct exchange downloads remain separately permission-gated compatibility
operations. The local workflow does not need them. No hosting/deployment is part
of this setup. BSE and new hosted OAuth remain deferred.
