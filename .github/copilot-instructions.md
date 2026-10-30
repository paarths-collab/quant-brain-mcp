# Copilot Instructions for Stock Analysis Tools

This project includes a local research workbench and an optional extended MCP server.

## When to use MCP Tools
- Use the `generate_optimized_verdict` tool whenever a user asks to optimize a portfolio, analyze multiple stocks together, or perform a backtest.
- Use grouped `analyze_momentum`, `analyze_trend`, `analyze_volatility`,
  `analyze_volume`, `analyze_statistics`, and `analyze_technical_levels` tools
  for indicators. Individual `get_<indicator>` functions and `fetch_data` are
  not registered public MCP tools.
- The lightweight `src/quant_brain/mcp/workbench.py` server exposes `demo_backtest`,
  `backtest_csv`, and `describe_data_sources`. Its generated demo prices must
  always be labelled synthetic.

## Tool-Specific Rules
### generate_optimized_verdict
- **Inputs**: Follow the live tool schema and `docs/product/tools.md`; optimization supports
  mvo, hrp, max_sharpe, min_volatility, black_litterman, cvar and semivariance.
- **HRP**: Prefer Hierarchical Risk Parity (`hrp`) if the user mentions "low risk" or "risk parity".
- **Backtest**: Historical evaluation is not a forecast or a guarantee. Preserve
  source, timing, holdout, missing-risk and transaction-cost limitations.

## Data Types
- Note that all outputs are serialized to standard JSON strings/numbers to avoid `int64` errors.
- If a call fails, report its actual error. Do not turn missing data into a zero
  metric or substitute synthetic prices for a failed market-data request.

## MCP-First Discipline
- For analysis and verdicts, always prefer registered MCP tools over local ad-hoc calculations.
- Do not run custom math snippets if an MCP tool already provides that calculation.
- If an MCP tool fails, clearly mark any local computation as a fallback and recommend rerunning after the MCP issue is resolved.
