# Loading past NSE quarterly results

NSE's *Integrated Filing – Financials* feed lists only the latest filings across
all companies, so a company's older quarters drop out of it within hours. Quarter-
on-quarter and year-on-year comparisons need those older quarters.
`nse_load_results_history` finds and imports them. `nse_import_results_pages`
imports links your MCP client found itself.

Every source below only **finds links**. The server then downloads each document
from NSE (or accepts its bytes from the client), checks that it is an official NSE
Integrated Filing (Ind AS) results page or XBRL file, and checks the company name
and NSE symbol inside it before storing anything. A search provider or model can
therefore never add numbers of its own.

## Pick your sources

Everything is off by default. Each source has its own setting, so you can enable
several and compare them.

| Source | Setting | Account / cost | Notes |
| --- | --- | --- | --- |
| NSE downloads (required for all NSE sources) | `QUANT_EXCHANGE_FETCH_ENABLED=1` | None | Enable only if NSE's terms permit your use. |
| Recorded NSE feed index | — (on with the setting above) | None | Every feed read records all companies' results links. Run the filing worker to keep recording; history builds up from the day you start. |
| Local SearXNG | `QUANT_SEARXNG_URL=http://127.0.0.1:8888` | None | Free. Public engines behind it throttle bursts (CAPTCHA, "too many requests"); the server pauses between queries. Loopback addresses only. |
| Exa | `EXA_API_KEY` | Exa account | Domain-restricted search. |
| Brave Search API | `BRAVE_SEARCH_API_KEY` | Brave account; card for verification | Monthly free credit at the time of writing. |
| Tavily | `TAVILY_API_KEY` | Tavily account | Domain-restricted search. |
| Serper (Google results) | `SERPER_API_KEY` | Serper account | |
| OpenAI web search (agentic) | `OPENAI_API_KEY`, optional `OPENAI_SEARCH_MODEL` | OpenAI account; paid tokens + searches | A model searches repeatedly and cites pages; only cited/listed official links are used. Default model `gpt-5.5`. |
| OpenRouter web search (agentic) | `OPENROUTER_API_KEY`, optional `OPENROUTER_SEARCH_MODEL` | OpenRouter account; paid tokens + searches | Uses the `web` plugin restricted to `nsearchives.nseindia.com`. Default model `openrouter/auto`. |
| Any other search API | `QUANT_CUSTOM_SEARCH_URL` (https URL containing `{query}`), optional `QUANT_CUSTOM_SEARCH_HEADER="Header-Name: value"` | Depends on the API | NSE results links are taken from anywhere in its JSON or text response. |
| Your MCP client (e.g. Claude) | — | Whatever your client uses | When fewer than four consolidated quarters are on file, the result contains `client_search`: queries, accepted URL patterns and the `nse_import_results_pages` call to make. |

`QUANT_SEARCH_PROVIDERS` (optional) sets the order or a subset, for example
`tavily,searxng`. Without it, configured providers run in this order: exa, brave,
tavily, serper, custom, openai, openrouter, searxng. Agentic providers make one model
request per company; the others make three short queries.

Keys are read only from the environment, sent only to that provider's own API
address, and never logged or returned. Keep them in your private deployment
environment, never in Git.

## Check that your providers work

```sh
python scripts/ops/check_search_providers.py            # every configured provider
python scripts/ops/check_search_providers.py --providers exa,searxng --verify
python scripts/ops/check_search_providers.py --company "Tata Consultancy Services Limited" --symbol TCS
```

It prints, per provider, the queries made, results returned, official NSE results
documents found and any errors. `--verify` downloads the newest document each
provider found and confirms it reads for that company. Nothing is stored and keys
are never printed. A provider showing `0` documents with no error usually means
the engine returned nothing (common when free engines throttle).

## Compare providers

Pass `providers` and `compare=true` to run each selected provider and see what
each found:

```json
{"entity_id": "IN:LT", "providers": ["exa", "searxng"], "compare": true}
```

`result.sources.search.providers` lists, per provider, the queries made, results
returned, official results documents among them and any errors.
`imported[].found_by` shows which source found each document.

## What a load returns

- `imported`: each document with its periods and basis, for example
  `2026-04-01..2026-06-30 (consolidated)`.
- `skipped`: documents refused, with the reason (another company, standalone when
  consolidated was requested, unreadable, download refused).
- `quarters_on_file`: consolidated quarters now stored.
- `sources`: feed-index matches and per-provider search statistics.
- `client_search`: present when fewer than four consolidated quarters are stored.

## SEC filings

US issuers use the existing `us_sync_company_filings` with
`QUANT_SEC_USER_AGENT` (your application name and contact; SEC has no accounts or
keys). Indian companies that also file with the SEC (Form 20-F/6-K) report under
IFRS; the SEC reader supports US GAAP only, so use the NSE sources above for them.

## Limits

- Search finds only what engines index. A missing quarter is not proof that no
  filing exists.
- NSE's template for banks, insurers and NBFCs differs and is not read yet.
- Results pages from early 2025 sometimes leave profit blank; blank rows are
  skipped, never guessed.
- Availability time comes from the submission stamp in NSE's archive file name
  (India time).
