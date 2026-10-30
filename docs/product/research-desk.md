# Research Desk

Install the selected requirements profile, then install the application with
`python -m pip install --no-deps -e .` before using the commands below. See the
[installation and migration guide](../repository-layout.md#install-and-run).

The Research Desk works with owner-scoped, sourced financial facts. It provides company financials, explainable screens and peer comparisons, valuation scenarios, guidance reviews, and SEC filing watches. It does not need a model SDK for these functions. Facts and management statements remain unverified; caller-selected rules and scenarios are not investment recommendations.

## Optional legacy interface

The primary workflow uses the authenticated MCP server or CLI. See the
[client guide](../clients/mcp-clients.md). The Streamlit setup below is retained
for existing local installations; the proposed Next.js interface is deferred.

## Legacy local setup

Use Python 3.12. For the local dashboard install `requirements/desk.txt`. For the original MCP server install both `requirements/base.txt` and `requirements/desk.txt`. The separate agent research features retain their own model setup and gates.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements/desk.txt
python scripts/ops/setup_research_desk.py
source .quant-brain/research-desk.env
python -m streamlit run src/quant_brain/ui/research.py --server.address 127.0.0.1
```

Setup creates `.quant-brain/research-desk.env` exclusively with private permissions, a token for owner `local-research`, `QUANT_THESIS_ENABLED=1`, the local SQLite database, and `127.0.0.1:8000`. An existing file is reused, not overwritten. Source **the same file** in the dashboard and MCP terminals so they share the owner and database. A different authenticated owner intentionally sees separate data.

SEC identification belongs to the self-hosting user. It is optional and is not a
signup, application API key or shared developer email. Configure it locally:

```bash
python scripts/ops/setup_research_desk.py --configure-sec
source .quant-brain/research-desk.env
source .quant-brain/research-sec.env
```

The command prompts for the user's contact email and saves only the SEC User-Agent
in a separate private file. Leave the prompt blank to skip SEC access. Existing
contact and authentication files are never replaced; edit the private SEC file
locally when changing contact details. Source both files in the dashboard, MCP and
worker terminals and restart their processes after configuration changes. The
project does not collect this address or commit it to GitHub; SEC receives it with
requests. Each self-hosted installation uses its operator's configured contact.

To run the MCP server in another terminal:

```bash
source .venv/bin/activate
python -m pip install -r requirements/base.txt -r requirements/desk.txt
source .quant-brain/research-desk.env
python -m quant_brain.mcp.http
```

Try the free synthetic journey with `python scripts/demos/demo_research_desk.py`. It uses invented data. To exercise the original server, use `python scripts/demos/demo_research_desk.py --url http://127.0.0.1:8000/mcp --allow-synthetic-writes` after sourcing the same environment; the client reads `QUANT_CLIENT_TOKEN`. The demo makes no external provider calls.

## Financials and comparisons

Upload supported source-bound facts or filings, then query at an aware, nonfuture `as_of`. SEC companyfacts and inline XBRL support annual, 10-Q quarterly and YTD durations. Supported Indian Ind-AS XBRL instances require matching issuer identity, context, basis and units. Supported Indian text PDF tables include annual statements and a bounded interim layout with explicit, aligned three-, six-, nine- and twelve-month or year headings and March fiscal-year ends. Ambiguous dates and layouts are refused; a year-to-date column is not treated as a quarter. An authenticated MCP run extracted the NSE TCS December 2025 statement after the operator confirmed its drawn rupee symbol with `currency_hint="INR"`; without the hint, currency is refused. The selector normalizes monetary scales to currency ones, preserves source IDs, selects revisions available at the cutoff, and refuses ambiguous definitions, units or currencies. QoQ compares adjacent quarters; YoY compares aligned quarters. Missing or incompatible evidence is explicit.

TTM sums four contiguous additive flow quarters, never EPS, percentages or balance-sheet values. A standalone quarter can be derived from cumulative figures only when compatible evidence has the same source, declared document vintage, or content hash; differing vintages are not silently combined. Derived facts retain source IDs and are saved for thesis use. A gap prevents a TTM result.

Screens evaluate up to 25 supplied entities against up to 20 caller-selected rules, with pass, fail or unknown and evidence. Derived metrics include margins, cash conversion, revenue growth and debt-to-equity. Monetary and EPS inputs require explicit currency; no FX rate is guessed. Peer comparisons retain periods and warn about mismatched windows or currencies.

## Valuation and guidance

DCF scenarios use caller-supplied assumptions and a sourced positive annual or TTM cash flow. Choose FCFF (firm value less net debt) or FCFE (equity value directly). Up to nine scenarios and a bounded reverse-DCF calculation are supported. An operating-cash-flow proxy requires explicit opt-in; it is not free cash flow because capital expenditure has not been deducted. Results are conditional calculations, not forecasts.

Record a management guidance range with its source and locator, then review matching reported actuals for the exact annual or quarterly target period. Missing, future or incompatible actuals remain unknown; the source and management attribution are assertions, not independently verified.

## Filing sources and watches

Set `QUANT_SEC_USER_AGENT` to an operator identification with full contact information before SEC access. `sync_company_filings` discovers recent SEC 10-K/10-Q filings for a US CIK: default eight, maximum twelve. It also processes up to four reviewed document URLs configured with `configure_filing_sources` and candidates from an owner-configured issuer RSS/Atom feed. The [NSE integrated financial filing feed](https://nsearchives.nseindia.com/content/RSS/Integrated_Filing_Financials.xml) is one official source; configure it with the issuer’s full name, canonical ID and `feed_timezone="Asia/Kolkata"`. Discovery is bounded and checks issuer identity; unsupported entries remain review items. First-seen feed and document times prevent newly discovered evidence from being backdated. Omit `as_of` for a live refresh or provide a cutoff for point-in-time use. `get_filing_source_status` shows checks, periods and gaps.

Use `lookup_listed_companies` to search archived official NSE or SEC issuer directory metadata, then `register_companies` to select issuers for the owner’s catalog. A directory listing or registration is not evidence of available financial facts, and catalog screens report missing facts as unknown. Upload ingestion remains available for supported disclosures. Registration of a watch does not start a worker. See [filing reliability](../ops/filing-reliability.md) for feed limits, cache behavior and retained originals.

```bash
source .quant-brain/research-desk.env
export QUANT_SEC_USER_AGENT='Your organization contact@example.com'
python scripts/ops/monitor_filings.py --owner local-research --db .quant-brain/research.sqlite3 --interval 60
```

Omit `--interval` for one poll. Up to 25 watches per owner are supported; a poll claims at most three with ten-minute leases. SEC HTTP requests have a 35-second total deadline plus one five-second read allowance. Results update thesis history and watch state; no Telegram or email is sent. The NSE TCS source was retrieved and parsed with operator-confirmed currency. The Apple Q4 FY2025 PDF was retrieved but its mixed-period layout was refused. SEC, Microsoft and Infosys live probes returned HTTP 403; those routes remain unverified here. Provider failures remain explicit.

### Local dashboard and synthetic demo boundaries

Both Streamlit dashboards require an explicit loopback bind. The repository configuration defaults to `127.0.0.1`, disables Streamlit usage statistics, and hides exception details. A non-loopback override stops the app before research state is accessed. If launching outside the repository directory, pass `--server.address 127.0.0.1 --browser.gatherUsageStats false --client.showErrorDetails none`. These are single-user apps without shared-user authentication.

The CLI demos use disposable temporary databases by default. Remote `--url` mode refuses to run without `--allow-synthetic-writes`; use that option only with a dedicated disposable demo database/owner because it persists invented facts and theses. The research demo never registers a filing watch for a synthetic issuer, so it does not leave a provider polling job behind.

Thesis threshold and valuation amount inputs show explicit scales and their normalized engine values. Value/difference thresholds use currency ones or count after conversion; percentage changes use percent, not a monetary scale. Shares, net debt and market cap have separate count/money scale controls.
