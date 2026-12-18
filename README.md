# Quant Brain MCP

**A four-role stock research workflow with inspectable evidence and Python calculations.**

Ask about one NSE stock. A company analyst and a quant analyst work in parallel,
then a reviewer checks their findings and a report writer produces the final report.
The project demonstrates tool use, agent handoffs, evidence references, background
jobs, and honest handling of missing data. It does not predict prices or place trades.

```mermaid
flowchart LR
    Q[One stock question] --> C[Company analyst]
    Q --> N[Quant analyst]
    C --> R[Evidence reviewer]
    N --> R
    R --> F[Report writer]
    T[Three private MCP data tools] --> C
    T --> N
```

## Scope

- **One NSE stock per request**, such as `TCS.NS`.
- **Four role calls**, with no correction loops or depth selection.
- **Three data tools:** company overview, up to two news headlines, and historical metrics.
- **Fixed two-year daily history:** adjusted-price return, annualized volatility,
  and maximum drawdown, with actual dates, units and formulas.
- **One report:** company/developments, historical performance/risk, review concerns,
  missing information, sources and execution history.
- **Local operation:** Python 3.12, SQLite and one launcher. No dashboard or hosted
  database is required. A temporary authenticated MCP endpoint binds only to loopback.

The supported entry point is `portfolio_demo.py`. Older market tools and advanced
server entry points remain in the repository but are not loaded by this workflow.
The older deployment and global-research documents describe that separate architecture.

## Run the offline demonstration

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then:

```sh
uv venv --python 3.12
uv pip install -r requirements_demo.txt
.venv/bin/python portfolio_demo.py --offline
```

This runs the actual MCP transport, four-stage graph, job storage, review handoff,
Python calculations and report rendering. **The roles are scripted and the data is
synthetic. It does not demonstrate live AI reasoning or real stock research.**
The fictional `DEMO.NS` fixture returns 10% over its stated sample, with a -25%
maximum drawdown. Its sample is shorter than the live two-year window.

Progress appears in the terminal. Markdown and JSON reports are saved under
`.quant-brain/demo/`, outside version control. Each run has a unique filename.

Demonstrate a partial result when price data is missing:

```sh
.venv/bin/python portfolio_demo.py --offline --missing-data
```

The company finding remains available, historical metrics are absent, and the
report records the failed data call. Successful workflow completion does not mean
all requested data was available.

## Run real AI research

Live mode uses the existing Codex Python SDK adapter and needs a supported Codex
sign-in with model access. It consumes that account's allowance. Sign in to the
project's dedicated profile explicitly:

```sh
.venv/bin/python research_cli.py login
.venv/bin/python portfolio_demo.py --ticker TCS.NS
```

`QUANT_CODEX_HOME` can explicitly select an already signed-in profile instead.
The launcher does not change sign-in or copy credentials. It automatically starts
and stops the private tools and generates an ephemeral internal token.

Optional question:

```sh
.venv/bin/python portfolio_demo.py --ticker INFY.NS \
  --question "Explain the business, recent developments, historical performance and main risks."
```

Company research uses the provider overview, news leads, and optional live search.
The quant role calls `get_stock_analysis`; Python computes the metrics. The reviewer
receives captured tool outputs and bounded source-retrieval records in addition to
analyst claims. The report writer must preserve reviewed claim IDs.

Provider failures, missing dates and inaccessible sources remain explicit. A model
review is a consistency/support check, not independent certification of financial
accuracy. Provider data can be incomplete or stale. Historical metrics are descriptive,
not investment recommendations.

## Connect an MCP client

Use your client's **local stdio MCP configuration**:

```json
{
  "mcpServers": {
    "quant-brain": {
      "command": "/absolute/path/to/project/.venv/bin/python",
      "args": ["/absolute/path/to/project/portfolio_demo.py", "--mcp"],
      "cwd": "/absolute/path/to/project"
    }
  }
}
```

Replace the paths. If your client does not support `cwd`, supply an absolute
`--output` directory in `args`. Add `--offline` for a scripted demo without sign-in.
This is a local stdio integration; it is not a remote web connector.

Only four tools are exposed:

| Tool | Purpose |
|---|---|
| `start_research(ticker, question)` | Start one stock job; return its ID immediately |
| `get_research_status(job_id)` | Read progress; poll no more often than every five seconds |
| `get_research_report(job_id)` | Retrieve the Markdown report, evidence, tool outputs and stage events |
| `cancel_research(job_id)` | Cancel queued or running work |

Example prompt:

> Research TCS.NS using Quant Brain. Poll until completed, retrieve the report,
> and explain the company, historical performance, risks and missing information.

For offline mode use `DEMO.NS`; real stock symbols are rejected to prevent mistaking
synthetic results for market research.

## Verification

```sh
uv pip install pytest
.venv/bin/python -m pytest -q tests/test_focused_research.py \
  tests/test_research_workflow.py tests/test_research_graph.py \
  tests/test_research_service.py tests/test_research_store.py \
  tests/test_research_runtime.py tests/test_research_evidence.py \
  tests/test_research_evaluation.py tests/test_research_cli.py
```

The focused integration tests launch a real stdio MCP client and server, invoke
private tools over authenticated loopback HTTP, and verify all four stages for both
available and missing synthetic prices. Other checks cover hand-calculated metrics,
invalid history, source references, cancellation, ownership and runtime cleanup.
Offline tests do not establish live model quality or investment accuracy.

Local validation on 17 November 2026: **147 focused tests passed**. A live TCS
run completed all four roles, captured three actual MCP tool outputs, and retained
four reviewed claims (the attributed company overview and three historical metrics).
News retrieval failed and an official source returned HTTP 403; unsupported
developments were excluded and the report correctly retained an
`insufficient_evidence` / `partial_failure` assessment. This verifies execution
and visible evidence gaps, not a complete company assessment or investment accuracy.

## Portfolio description

> Built an MCP-connected, four-role stock research workflow combining company
> research and Python risk calculations, with evidence review, background job
> tracking, and traceable reports.

Claim live end-to-end validation only after completing a live run in your environment.
Do not claim predictive accuracy, market-beating returns or independently verified advice.

## License

[MIT](LICENSE).
