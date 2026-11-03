# How Quant Brain works

Quant Brain is an MCP server that researches listed companies from official
filings. You ask through any MCP client (Claude, Codex, Cursor and others); the
server finds the documents, reads the numbers, checks them against **your own
rules**, and shows where every number came from. It never gives buy or sell
advice and never places orders.

## 1. What it does, step by step

| Step | What happens | Main tools |
| --- | --- | --- |
| Find the company | Look up the official NSE (or SEC) listing and register it in your catalog. | `lookup_listed_companies`, `register_listings`, `nse_resolve_company` |
| Find the documents | Locate official results filings (see section 2). | `nse_load_results_history`, `nse_import_results_pages`, `nse_sync_company_filings` |
| Read the numbers | Extract revenue, profit and EPS with period, unit, basis and source location. | (inside the import tools) |
| Compare periods | Quarter-on-quarter, year-on-year and trailing-twelve-month changes, in exact decimals. | `nse_get_company_financials`, `compare_periods` |
| Evaluate | Check each company against your saved rules: pass, fail or unknown per rule. | `evaluate_with_rules`, `screen_companies` |
| Track an idea | Save a thesis with measurable assumptions and check it when new results arrive. | `create_thesis`, `evaluate_thesis` |
| Keep it current | A worker records new filings and checks your watches on a schedule. | `quant-brain-filing-worker`, `watch_company_filings` |

## 2. How documents are found

NSE's results feed lists only the latest filings, so older quarters drop out
within hours. Quant Brain tries these sources in order and records which one
found each document (`found_by`):

1. **Recorded NSE feed index.** Every time the feed is read (and on every
   filing-worker cycle), all companies' results links are saved. Free and never
   blocked; history builds up from the day you start.
2. **Search providers you configured.** Each has its own setting; enable several and
   compare them. Exa, Brave, Tavily, Serper and a custom search API return links
   directly; OpenAI and OpenRouter run a model that searches the web and cites
   pages; local SearXNG is free but public engines throttle it.
3. **Your MCP client.** If fewer than four quarters are stored, the result contains
   `client_search`: the queries to run and the exact link patterns accepted. A
   client that can search the web (such as Claude) finds the links and passes them
   to `nse_import_results_pages`.
4. **US companies** use SEC EDGAR through `us_sync_company_filings`.

Setup, settings and limits: [Loading past NSE results](../clients/results-history.md).
Check your providers: `python scripts/ops/check_search_providers.py --verify`.

## 3. How a document is checked before anything is stored

Whatever found the link, the server itself:

- accepts only official NSE Integrated Filing (Ind AS) results pages and XBRL files
  on `nsearchives.nseindia.com` (or SEC documents for US issuers);
- downloads the document itself (with `QUANT_EXCHANGE_FETCH_ENABLED=1`), or accepts
  its bytes from the client and labels them client-supplied;
- checks that the company name and NSE symbol inside the document match the
  company you asked about;
- reads only explicit values with explicit periods, units (lakh, crore, rupees) and
  consolidated/standalone basis; blank or ambiguous values are skipped, never guessed;
- stores each number with its source link, file hash and location inside the file.

A search provider or model can therefore only suggest links; it cannot add numbers.

## 4. Your rules

You decide what "good" means. Rules are saved per user and versioned:

| Tool | Use |
| --- | --- |
| `set_rules` | Create or replace a rule set (default name `default`). |
| `add_rules` | Add new rules. |
| `update_rules` | Change a threshold or label, or remove rules. |
| `get_rules` | See your rule sets, any version and the change history. |
| `evaluate_with_rules` | Evaluate companies against your latest (or a chosen) version. |

A rule is `{id, label, metric, operator (gte|lte), threshold, period, basis, currency}`.
Supported metrics include revenue, net_income, basic_eps, diluted_eps,
operating_income, net_margin, operating_margin, revenue_growth_yoy, cash_conversion
and debt_to_equity. Every change creates a new version; old versions stay
readable and re-runnable.

**Evaluating with your rules is the default.** `screen_companies` without `rules`
uses your saved `default` set. If you have no saved rules, the answer says adding
them is advised and shows example rules; nothing is saved until you confirm. Every
evaluation names the rule set, version and a hash of the rules and results, so the
same rules, companies and date always give the same answer. A company passes only
if every rule passes; missing data is *unknown*, never a pass.

## 5. How to inspect anything

| You want to know | Look at |
| --- | --- |
| Where a number came from | The fact's `source_id`, `source_locator` (row/column or XBRL tag) and `raw_value`; `get_fact` returns one fact. |
| Whether the downloaded file is unchanged | `get_filing_original` verifies the stored file's hash. |
| Which documents were imported or refused, and why | `imported` / `skipped` in the load or import result. |
| Which source found each document | `found_by` and `sources` in `nse_load_results_history`. |
| Whether a provider works | `scripts/ops/check_search_providers.py --verify`. |
| How a comparison was calculated | `comparisons[].calculation`: inputs, operation and checks. |
| Why a rule is unknown | `criteria[].reason` in `evaluate_with_rules`. |
| Source health for a company | `get_filing_source_status`. |

## 6. Example prompts

The server ships three MCP prompts your client can list: `setup_my_rules`,
`research_company` and `verify_claim` (plus `company_dashboard`). Or ask directly:

- "Help me set up my rules: I want profitable companies growing revenue at least
  10% a year with net margin above 8%. Show me the rules before saving."
- "Research Larsen & Toubro and TCS against my rules. Load missing quarters first
  and tell me which rule version you used."
- "My rules changed: raise revenue growth to 15%. Then re-evaluate BEL and HAL."
- "News says L&T won an ₹800 crore order. Check it against official filings and my
  rules. What is verified, what is assumed and what is missing?"
- "Which providers found L&T's filings, and did any document get refused?"

## 7. Not built yet

- The evidence graph (claims linked to supporting, contradicting or missing
  evidence) and opportunity discovery from news.
- Reading banks', insurers' and NBFCs' NSE results templates.
- Reading IFRS filings from the SEC (for example Infosys's 20-F).
- A web interface; Quant Brain is used through an MCP client.
- Prediction models and broker-data adapters (Kite, Kotak Neo).
