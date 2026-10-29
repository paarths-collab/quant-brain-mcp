# Research Desk

The Research Desk works with owner-scoped, sourced financial facts. It provides company financials, explainable screens and peer comparisons, valuation scenarios, guidance reviews, and SEC filing watches. It does not need a model SDK for these functions. Facts and management statements remain unverified; caller-selected rules and scenarios are not investment recommendations.

## Local setup

Use Python 3.12. For the local dashboard install `requirements_desk.txt`. For the original MCP server install both `requirements.txt` and `requirements_desk.txt`. The separate agent research features retain their own model setup and gates.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements_desk.txt
python scripts/setup_research_desk.py
source .quant-brain/research-desk.env
python -m streamlit run research_dashboard.py --server.address 127.0.0.1
```

Setup creates `.quant-brain/research-desk.env` exclusively with private permissions, a token for owner `local-research`, `QUANT_THESIS_ENABLED=1`, the local SQLite database, and `127.0.0.1:8000`. An existing file is reused, not overwritten. Source **the same file** in the dashboard and MCP terminals so they share the owner and database. A different authenticated owner intentionally sees separate data.

To run the MCP server in another terminal:

```bash
source .venv/bin/activate
python -m pip install -r requirements.txt -r requirements_desk.txt
source .quant-brain/research-desk.env
python fastmcp_server.py
```

Try the free synthetic journey with `python scripts/demo_research_desk.py`. It uses invented data. To exercise the original server, use `python scripts/demo_research_desk.py --url http://127.0.0.1:8000/mcp` after sourcing the same environment; the client reads `QUANT_CLIENT_TOKEN`. The demo makes no external provider calls.

## Financials and comparisons

Upload supported source-bound facts or filings, then query at an aware, nonfuture `as_of`. SEC companyfacts and inline XBRL support annual, 10-Q quarterly and YTD durations. Supported Indian PDF tables are annual only; quarter dates are not guessed. The selector normalizes monetary scales to currency ones, preserves source IDs, selects revisions available at the cutoff, and refuses ambiguous definitions, units or currencies. QoQ compares adjacent quarters; YoY compares aligned quarters. Missing or incompatible evidence is explicit.

TTM sums four contiguous additive flow quarters, never EPS, percentages or balance-sheet values. A standalone quarter can be derived from cumulative figures only when compatible evidence has the same source, declared document vintage, or content hash; differing vintages are not silently combined. Derived facts retain source IDs and are saved for thesis use. A gap prevents a TTM result.

Screens evaluate up to 25 supplied entities against up to 20 caller-selected rules, with pass, fail or unknown and evidence. Derived metrics include margins, cash conversion, revenue growth and debt-to-equity. Monetary and EPS inputs require explicit currency; no FX rate is guessed. Peer comparisons retain periods and warn about mismatched windows or currencies.

## Valuation and guidance

DCF scenarios use caller-supplied assumptions and a sourced positive annual or TTM cash flow. Choose FCFF (firm value less net debt) or FCFE (equity value directly). Up to nine scenarios and a bounded reverse-DCF calculation are supported. An operating-cash-flow proxy requires explicit opt-in; it is not free cash flow because capital expenditure has not been deducted. Results are conditional calculations, not forecasts.

Record a management guidance range with its source and locator, then review matching reported actuals for the exact annual or quarterly target period. Missing, future or incompatible actuals remain unknown; the source and management attribution are assertions, not independently verified.

## SEC watches

Set `QUANT_SEC_USER_AGENT` to an operator identification with full contact information before SEC access. `sync_company_filings` discovers recent SEC 10-K/10-Q filings for a US CIK: default eight, maximum twelve. Upload ingestion remains available for supported disclosures. Registration of a watch does not start a worker.

```bash
source .quant-brain/research-desk.env
export QUANT_SEC_USER_AGENT='Your organization contact@example.com'
python scripts/monitor_filings.py --owner local-research --db .quant-brain/research.sqlite3 --interval 60
```

Omit `--interval` for one poll. Up to 25 watches per owner are supported; a poll claims at most three with ten-minute leases. SEC HTTP requests have a 35-second total deadline plus one five-second read allowance. Results update thesis history and watch state; no Telegram or email is sent. SEC live access in this environment returned HTTP 403, so live access was not verified here. Fixture and protocol pipelines and uploaded-document parsing were exercised; provider failures remain explicit.
