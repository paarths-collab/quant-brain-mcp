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

## Release status

This repository remains private while the open-source release is prepared.
Access is limited to authorized collaborators during preparation. Keep deployment
configuration, credentials and internal planning private.

## License

Quant Brain source is licensed under [MIT](LICENSE). Dependencies and market data
retain their own terms; see the [dependency review](legal/dependency-review.md).
