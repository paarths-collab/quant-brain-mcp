# Free local web research and inspection

Quant Brain remains model-free. A local SearXNG service supplies web discovery;
there are no paid search adapters, API keys or embedded inference calls. Queries
are sent to external search engines through your local service. This is not an
offline search index. Network and data-provider terms still apply. Upstream
engines may rate-limit, block requests or omit results; coverage is never guaranteed.

## Start local search

Install the standard runtime and package. Docker or Podman is a separate optional
requirement for the search service, not for financial calculations or inspection.
The packaged exporter creates private files and a random secret without starting
services or changing your MCP configuration:

```sh
python -m quant_brain.cli.search_setup --directory "$HOME/.local/share/quant-brain/search"
cd "$HOME/.local/share/quant-brain/search"
docker compose up -d
```

The official SearXNG image is digest-pinned; the service binds only to
`127.0.0.1:8888`. It enables JSON output and free search engines. Configure these
settings in the exported files. No arbitrary public SearXNG instances or paid
engines are selected automatically. SearXNG is a separate AGPL-3.0 service; its
[source and upstream terms](https://github.com/searxng/searxng) remain applicable.

Pass these settings to the local MCP process:

```sh
export QUANT_WEB_ENABLED=1
export QUANT_SEARXNG_URL=http://127.0.0.1:8888
export QUANT_RESEARCH_DB="$HOME/.local/share/quant-brain/research.sqlite3"
export QUANT_STDIO_OWNER=local-research
quant-brain-stdio
```

The normal private local configuration loader also accepts the two new web
settings. Existing clients need restarting to discover the new tools. Yahoo and
direct exchange retrieval stay independently opt-in. SEC retrieval still needs
its real application/contact identifier. No search setting bypasses these controls.

Stop search with `docker compose down` from the exported directory. Inspection
and deterministic calculations continue without the search service.

## Research workflow

1. `create_research_run(question)` returns a private run ID.
2. `search_web(run_id, query, domains, limit)` returns source leads, provider,
   coverage, retrieval time and fallback attempts, including bounded upstream engine
   failure categories (for example CAPTCHA or timeout). Domain filtering is checked
   locally against each result URL. Search publication dates remain unknown.
3. `fetch_web_source(run_id, url)` fetches bounded public HTTPS text/HTML/PDF.
   It records a hash of the retrieved body, final URL, original retrieval time,
   publisher-declared publication date where available, and unverified text.
   Passage locators refer to extracted text lines, not verified document tables.
   PDF extraction is limited to 20 pages; encrypted/scanned/oversized documents
   may need the existing guided import/OCR tools. No fetched script is executed.
4. Review document identity, dates, accounting basis, units and passages. Record
   reviewed values with `record_fact`; calculate using `calculate_metric` or
   `compare_periods`. These existing tools retain their separate fact contract.
5. `inspect_calculation(calculation_id)` exposes the saved formula/version,
   raw/normalized/converted inputs, output, checks, warnings and source evidence.
6. `attach_research_evidence(run_id, fact_ids, calculation_ids)` freezes owned
   references into the workspace. It refuses missing/foreign references atomically.
   Attachment does not assert that the facts came from the run's fetched pages.
7. `inspect_research_run(run_id)` returns saved snapshots, calculations, actual
   workspace activity and limitations without network or storage writes.

Open the existing Streamlit workbench and select **Evidence & calculations**.
Use the same `QUANT_RESEARCH_DB` and `QUANT_STDIO_OWNER` as your MCP process, then
paste the run ID. Sources are rendered as escaped text; there is no automatic
network refresh. The inspector supports JSON export. It is a trusted local
interface, not a hosted multi-user authorization boundary.

## Explicit fallback policy

| Failure | Recovery | Result label |
| --- | --- | --- |
| An upstream engine fails | SearXNG returns remaining engines' results | Partial when engine degradation is reported |
| Local SearXNG unavailable/no matching results | Try the Wikipedia public API | Partial, `wikipedia_only`; not whole-web coverage |
| Both discovery routes fail or cannot satisfy filters | Exact query/filter/limit cache from this owner, if present | Partial, stale; original retrieval time retained |
| Transient source timeout/connection/rate-limit/server error | At most one retry, then same-URL snapshot from this run | `cached_only`, stale; otherwise unavailable |
| Permission, URL, content, DNS or configuration refusal | Stop that fetch; explain import/setup options | Unavailable; no cached permission bypass |
| All usable paths exhausted | Return gaps and suggested next actions | Unavailable; never synthetic facts or silent company substitutions |

No alternate source is silently substituted. Sources are limited to 2 MiB,
extracted text to 16,000 characters, results to 10 per query, domains to 10,
activity to 100 events per run, and runs to 100 per owner. Text and events remain
in your private local SQLite database. Run IDs never bypass owner checks.
Read-only mode refuses creation, searches, fetches and attachments because they
persist state; inspection remains permitted. Secrets are not recorded by these
workspace tools. Questions, URLs and source excerpts are deliberately saved as
private research; export only what you intend to share.

The workspace records its own actions and fallback attempts. It does not observe
all external assistant calls, hidden reasoning or conversations. It does not
validate the assistant's final narrative or automatically certify financial facts.
