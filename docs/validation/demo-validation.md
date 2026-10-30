# Workbench validation

Checked on 28 October 2026 with Python 3.12.14 on macOS. All generated data,
downloaded prices, databases, screenshots and local logs stayed outside Git.
The counts below describe that historical revision; the current public catalog
contains 66 tools.

| Check | Result |
| --- | --- |
| Full repository suite, including filing and MCP regressions | 1,219 passed, 21 skipped |
| Clean environment installed with only demo requirements plus pytest | 47 passed |
| Dependency compatibility, full and clean demo environments | Passed |
| Real stdio MCP initialize, list tools, call demo and CSV tools | Passed |
| CLI demo → JSON/CSV exports → CSV replay → SQLite save/load | Passed |
| Streamlit AppTest, valid/invalid parameters, persistence, corrupt database and provider failure | Passed |
| Actual browser render, save, saved-run selector and export control | Passed |
| Extended MCP health, 37-tool discovery and real PNG chart export | Passed |
| Optional Yahoo download for TCS.NS | 248 daily bars; no missing closing prices; imported and backtested |
| Official NSE historical MCP | Initialize succeeded; follow-up session requests failed; not claimed as integrated |

The full-suite skips are 18 opt-in checks against separately downloaded official
filings, two disposable-PostgreSQL tests, and one opt-in Yahoo live test. Synthetic
PDF tests exercise the actual extraction worker without downloaded fixtures.
One existing upstream `pydantic-settings` forward-reference warning remains;
MCP protocol tests pass despite it.

## Reproduce

In a clean Python 3.12 environment:

```bash
python -m pip install -r requirements/demo.txt pytest==9.1.1
python -m pip check
python -m pytest -q tests/test_workbench.py tests/test_dashboard.py tests/test_workbench_mcp.py tests/test_workbench_cli.py
python -m quant_brain.cli.workbench demo --output-dir .quant-brain/demo-check --save-db .quant-brain/demo-check/runs.sqlite3
```

For the full backend suite, install `requirements/research.txt` as well, then
run `NUMBA_DISABLE_JIT=1 python -m pytest -q`. That setting was used for the local
full-suite result above. The chart smoke check (`python scripts/dev/smoke_test.py`) requires
Chrome for Kaleido; it was run separately with actual PNG output. GitHub Actions
tests the complete backend on Linux and the minimal demo on Linux and Windows.
Consult the Actions run for the published commit's results.

No paid model calls, broker orders, Telegram messages, public deployment, or
new cloud resources were needed or verified. The default synthetic series is
not evidence about an actual investment. The workbench's strategy comparison
is in-sample; fee approximations, source adjustment and market-calendar limits
remain visible in each report.
