# Quant Brain MCP

**Company and market research through an MCP-compatible AI assistant.**

Quant Brain supports local NSE and US research using deterministic tools.
Use your own listing catalog and imported evidence; no paid data feed or hosted
service is required. Yahoo/yfinance market data is optional and disabled by default. The caller’s
assistant interprets the evidence; the server does not require a model account.
Quant Brain helps users review company disclosures, compare financial results,
explore valuation assumptions, and track changes in an investment thesis. Research
results include available sources and limitations so users can assess the evidence.

New here? Follow the [step-by-step setup and first research demo](docs/ops/first-research-demo.md).

## Quick start

You need Git, Python 3.12 and an MCP-capable assistant. On macOS or Linux:

```bash
git clone https://github.com/paarths-collab/quant-brain-mcp.git
cd quant-brain-mcp
python3.12 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements/research.txt
.venv/bin/python -m pip install --no-deps .
.venv/bin/python scripts/ops/setup_research_desk.py --directory "$HOME/.local/share/quant-brain"
```

Then point your assistant at `.venv/bin/quant-brain-stdio` using the
[client setup guide](docs/clients/mcp-clients.md). The
[setup demo](docs/ops/first-research-demo.md) covers the settings each client needs,
Windows, and a first query. The [tool reference](docs/product/tools.md) lists every tool.

## Capabilities

- Review supported company filings and financial periods.
- Compare companies using selected financial criteria.
- Explore user-defined valuation scenarios.
- Track selected assumptions against later disclosures.
- Examine historical market data, indicators, and backtests.

Availability depends on the configured data sources and supported document formats.
Data can be delayed, incomplete, or unavailable. Historical results and model-written
research do not establish future performance. Quant Brain does not execute trades.

## Deployment

Choose from local stdio, Docker Compose, Linux with systemd, Railway, Fly.io, and AWS Lightsail. [Compare the six deployment options](docs/ops/deploy-mcp.md#choose-where-it-runs).

## Project status

Quant Brain is open source and self-hosted. Install it from this repository; it is
not published to PyPI. Some clients and live data sources have not been tested yet:
see [client verification status](docs/clients/mcp-clients.md#client-verification-status).

Keep your own credentials, deployment configuration and research database out of Git.

## Contributing

Issues and pull requests are welcome. Run the [local checks](docs/ops/ci-cd.md#run-locally)
before opening a pull request, and use synthetic or redistributable data in tests.
Never include credentials or private research in an issue. The
[documentation index](docs/README.md) covers architecture and repository layout.

## License

Quant Brain source is licensed under [MIT](LICENSE). Dependencies and market data
retain their own terms; see the [dependency review](legal/dependency-review.md).
