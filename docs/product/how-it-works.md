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

You decide what "good" means. Rules are saved per user, versioned, and **only change
when you accept a change**.

**How rules get in.** Either you state them ("profit above zero, revenue growth at
least 10%"), or you ask the assistant to suggest some. Both create a **draft** that
shows exactly what would change. Then you:

- **accept** it: it becomes the next version and every later evaluation uses it;
- **reject** it: your rules stay as they were;
- **edit** it: ask for a different version; the new draft replaces the old one.

If your app supports MCP approval dialogs (stdio connections such as Claude Code or
Claude Desktop), Quant Brain shows the yes/no dialog itself, so the assistant cannot
approve for you; the result records `approved_via: user_dialog`. Otherwise (for
example the stateless HTTP server) the assistant must ask you in chat and call
`accept_rules` only after you say yes; that is recorded as
`assistant_reported_user_approval`. Drafts expire after seven days, and a draft made
against an older version cannot overwrite newer rules.

| Tool | Use |
| --- | --- |
| `set_rules` | Propose a new or replacement rule set (default name `default`). |
| `add_rules` | Propose new rules. |
| `update_rules` | Propose a changed threshold or label, or removed rules. |
| `delete_rules` / `delete_rule_set` | Propose deleting some rules, or a whole set (also needs your acceptance). |
| `accept_rules` / `reject_rules` | Decide a pending draft (only on your explicit answer). |
| `get_rules` | See your rule sets, any version, the change history and pending drafts. |
| `evaluate_with_rules` | Evaluate companies against your latest accepted (or a chosen) version. |

**What a rule can say.**

- A threshold: `{id, label, metric, operator (gte|lte), threshold, period, basis, currency}`.
  Metrics include revenue, net_income, basic_eps, diluted_eps, operating_income,
  net_margin, operating_margin, revenue_growth_yoy, cash_conversion and debt_to_equity.
- A technical-indicator rule: `{id, label, indicator, params, operator, threshold}`,
  for example *price at least 0% above its 200-day average*
  (`indicator: price_vs_sma, params: {length: 200}, operator: gte, threshold: "0"`).
  Indicators: `rsi`, `price_vs_sma`, `price_vs_ema`, `sma_fast_vs_slow` (golden
  cross), `return_pct`, `volatility_pct`, `drawdown_from_high_pct`,
  `macd_histogram` and `adx`. They use daily adjusted prices from the company's
  confirmed Yahoo symbol (resolve the listing with `nse_resolve_company`,
  `refresh=true`; requires `QUANT_YFINANCE_ENABLED=1`), cut at the evaluation date.
  Each result names the symbol and last trading session used. Without prices the rule
  is *unknown*.
- A group: `{id, label, all_of: [...]}` (every rule) or `{id, label, any_of: [...]}`
  (at least one), nested up to three levels, e.g. *profitable AND (growth ≥ 10% OR
  margin ≥ 15%)*.
- A tier on each top-level rule: `must` (default) decides pass or fail; `nice` is
  reported but never decides the result.
- Separate named sets for different goals, e.g. `long-term` and `short-term`.

**Run specific rules.** `evaluate_with_rules(..., rule_ids=["profitable", "uptrend"])` checks only
those rules (at least one must be a `must` rule); the result names which rules ran.

**Permanent rules.** With `QUANT_RULES_DATABASE_URL` set to a PostgreSQL database (a free Neon or
Supabase database works), rule sets, drafts and workflows are stored there and survive
restarts (this is separate from `DATABASE_URL`, which only serves alerts and telemetry).
Without it they live in the server's local file, which a host without a persistent disk loses on
every restart; rule reads, drafts and evaluations say which storage is in use.

**Evaluating with your rules is the default.** `screen_companies` without `rules`
uses your saved `default` set. Without saved rules Quant Brain never evaluates: it prepares
a **starter draft** of example rules and asks you to accept, edit or reject it; nothing is
active until you accept. Every evaluation names the rule set, version and a
hash of rules and results, so the same rules, companies and date always give the same
answer. A company passes only if every `must` rule passes; missing data is *unknown*,
never a pass. Pending drafts are listed but never applied.

## 5. Saved workflows

A workflow is your saved research recipe: which companies, which of your rule sets,
and which steps, run in one call with `run_workflow`.

| Step | What it does |
| --- | --- |
| `load_history` | Loads missing past NSE results (feed index, configured search). |
| `financials` | Latest revenue and profit with quarter and year changes, each with its fact ID. |
| `evaluate_rules` | Evaluates against your rule set (latest accepted or a pinned version). |
| `compare_peers` | Side-by-side metrics for the workflow's companies. |
| `theses` | Status of your saved theses for those companies. |

Every run stores an immutable report with the workflow version, rule-set version,
evaluation date, per-step results and a hash, plus **what changed since the previous
run** (a company moving from fail to pass, a new rule version, new quarters). No model
runs inside a workflow, so a run is repeatable. Tools: `save_workflow`,
`get_workflows`, `run_workflow`, `get_workflow_runs`. Scheduled runs are not built yet.

## 6. How to inspect anything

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

## 7. Example prompts

The server ships three MCP prompts your client can list: `setup_my_rules`,
`research_company` and `verify_claim` (plus `company_dashboard`). Or ask directly:

- "Help me set up my rules: I want profitable companies growing revenue at least
  10% a year with net margin above 8%. Show me the rules before saving."
- "Research Larsen & Toubro and TCS against my rules. Load missing quarters first
  and tell me which rule version you used."
- "Suggest rules for a 3-year investor who dislikes debt. Show me the draft; I'll
  accept or edit it."
- "Raise my revenue growth rule to 15%." (you'll be asked to accept the draft)
- "Add a must rule: price above its 200-day average, and a nice rule: RSI at most 70."
- "Save a monthly workflow for L&T, TCS and BEL: load history, financials, my rules,
  peer comparison. Run it and tell me what changed since last month."
- "News says L&T won an ₹800 crore order. Check it against official filings and my
  rules. What is verified, what is assumed and what is missing?"
- "Which providers found L&T's filings, and did any document get refused?"

## 8. Not built yet

- The evidence graph (claims linked to supporting, contradicting or missing
  evidence) and opportunity discovery from news.
- Scheduled (automatic) workflow runs and notifications.
- Reading banks', insurers' and NBFCs' NSE results templates.
- Reading IFRS filings from the SEC (for example Infosys's 20-F).
- A web interface; Quant Brain is used through an MCP client.
- Prediction models and broker-data adapters (Kite, Kotak Neo).
