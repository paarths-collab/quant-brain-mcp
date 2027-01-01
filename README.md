<p align="center">
  <a href="#take-the-tour"><img src="docs/images/hero.png" alt="Quant Brain: company research for your AI assistant, with a source behind every stored number" width="100%"></a>
</p>

<p align="center">
  <a href="https://github.com/paarths-collab/quant-brain-mcp/actions/workflows/ci.yml"><img src="https://github.com/paarths-collab/quant-brain-mcp/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI status"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-1f7a85" alt="MIT license"></a>
  <img src="https://img.shields.io/badge/python-3.12-1f7a85" alt="Python 3.12">
</p>

<p align="center">
  <a href="#take-the-tour"><b>Tour</b></a> ·
  <a href="#quick-start"><b>Quick start</b></a> ·
  <a href="#connect-your-assistant"><b>Connect</b></a> ·
  <a href="#where-to-go-next"><b>Guides</b></a> ·
  <a href="docs/product/tools.md"><b>Tools</b></a>
</p>

Quant Brain is an MCP server that gives Claude Code, Codex and other MCP clients
tools for researching NSE and US companies. It reads company filings, calculates in
exact decimals, checks results against rules you set, and keeps the source of each
stored number. When evidence is missing, it says so.

It runs on your own computer with no paid data feed and no separate model account.
It does not place trades or give buy and sell advice.

## Take the tour

Click a picture to jump to that step. All screenshots show the included demo apps
running on **synthetic data**, not real companies or prices.

<table>
  <tr>
    <td width="33%"><a href="#1-read-the-financials"><img src="docs/images/thumb-financials.png" alt="Financials table"></a><br><b>1. Financials</b></td>
    <td width="33%"><a href="#2-screen-and-compare"><img src="docs/images/thumb-screen.png" alt="Screening results"></a><br><b>2. Screen and compare</b></td>
    <td width="33%"><a href="#3-test-a-valuation"><img src="docs/images/thumb-valuation.png" alt="Valuation scenarios"></a><br><b>3. Valuation</b></td>
  </tr>
  <tr>
    <td><a href="#4-track-a-thesis"><img src="docs/images/thumb-thesis.png" alt="Thesis evaluation"></a><br><b>4. Thesis Watch</b></td>
    <td><a href="#5-look-at-prices"><img src="docs/images/thumb-prices.png" alt="Price chart"></a><br><b>5. Prices</b></td>
    <td><a href="#6-backtest-a-strategy"><img src="docs/images/thumb-backtest.png" alt="Backtest chart"></a><br><b>6. Backtest</b></td>
  </tr>
</table>

### 1. Read the financials

Import a filing and get revenue, profit and cash flow by period. Each row keeps its
unit, accounting basis, availability date and source.

> "Show revenue and net income for the last four quarters, with the source of each number."

<a href="docs/product/filing-workflow.md"><img src="docs/images/financials.png" alt="Financials by period with unit, basis, date and source columns, and trailing twelve month totals" width="100%"></a>

[Filing guide](docs/product/filing-workflow.md) · [Back to tour](#take-the-tour) · **[Next: Screen and compare →](#2-screen-and-compare)**

### 2. Screen and compare

Check companies against your own rules. Each rule returns pass, fail or unknown, and
missing data never counts as a pass.

> "I want net margin above 8% and revenue growth of at least 10%. Show me the rules before saving."

<a href="docs/product/how-it-works.md#4-your-rules"><img src="docs/images/screen.png" alt="Two demo companies screened on revenue and compared on revenue and net margin" width="100%"></a>

[How rules work](docs/product/how-it-works.md#4-your-rules) · [← Financials](#1-read-the-financials) · **[Next: Valuation →](#3-test-a-valuation)**

### 3. Test a valuation

Choose growth and discount rates to see downside, base and upside cases. The results
are calculations from your assumptions, not price targets.

> "Value this company at 2%, 5% and 8% growth with a 10% discount rate."

<a href="docs/product/research-desk.md#valuation-and-guidance"><img src="docs/images/valuation.png" alt="Downside, base and upside scenarios with warnings about the assumptions used" width="100%"></a>

[Valuation guide](docs/product/research-desk.md#valuation-and-guidance) · [← Screen and compare](#2-screen-and-compare) · **[Next: Thesis Watch →](#4-track-a-thesis)**

### 4. Track a thesis

Write down what must stay true for your idea to hold. When new results arrive, check
which assumptions held, broke or can't be confirmed.

> "Save a thesis that revenue grows at least 5% a year, then check it against the latest results."

<a href="docs/product/thesis-watch.md"><img src="docs/images/thesis.png" alt="A saved revenue thesis evaluated with all selected rules met" width="100%"></a>

[Thesis Watch guide](docs/product/thesis-watch.md) · [← Valuation](#3-test-a-valuation) · **[Next: Prices →](#5-look-at-prices)**

### 5. Look at prices

Plot daily prices with moving averages, RSI and volatility. Upload a CSV or turn on
the optional Yahoo provider, which is off by default.

> "Show two years of daily prices with the 20-day and 50-day averages."

<a href="docs/product/demo-walkthrough.md#bring-real-daily-prices"><img src="docs/images/prices.png" alt="Synthetic price chart with moving averages, RSI and volatility" width="100%"></a>

[Price data guide](docs/product/demo-walkthrough.md#bring-real-daily-prices) · [← Thesis Watch](#4-track-a-thesis) · **[Next: Backtest →](#6-backtest-a-strategy)**

### 6. Backtest a strategy

Compare a strategy with buy and hold, including trading costs and drawdown. Past
results, real or synthetic, don't predict future returns.

> "Compare a moving-average crossover with buy and hold over the same period."

<a href="docs/product/demo-walkthrough.md#five-minute-workflow"><img src="docs/images/backtest.png" alt="Synthetic strategy equity against buy and hold, drawdown and trading costs" width="100%"></a>

[Backtest walkthrough](docs/product/demo-walkthrough.md#five-minute-workflow) · [← Prices](#5-look-at-prices) · **[Next: Install it →](#quick-start)**

## Quick start

You need Git, Python 3.12 and an MCP client. On macOS or Linux:

```bash
git clone https://github.com/paarths-collab/quant-brain-mcp.git
cd quant-brain-mcp
python3.12 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements/research.txt
.venv/bin/python -m pip install --no-deps .
.venv/bin/python scripts/ops/setup_research_desk.py --directory "$HOME/.local/share/quant-brain"
```

On Windows, follow the [step-by-step setup](docs/ops/first-research-demo.md#2-install-on-one-computer).

<details>
<summary><b>Run the demo app from the tour</b></summary>

<br>

This uses a separate environment and needs no account or API key:

```bash
python3.12 -m venv .demo-venv
.demo-venv/bin/python -m pip install --require-hashes -r requirements/desk.lock
.demo-venv/bin/python -m pip install --no-deps .
.demo-venv/bin/python -m streamlit run src/quant_brain/ui/research.py --server.address 127.0.0.1
```

Open the address it prints and click **Load synthetic example** for steps 1 to 4.
For steps 5 and 6, run `src/quant_brain/ui/workbench.py` instead.

</details>

## Connect your assistant

Run this from the project folder.

**Claude Code**

```bash
claude mcp add --scope user --transport stdio quant-brain -- "$PWD/.venv/bin/quant-brain-stdio" --config-directory "$HOME/.local/share/quant-brain"
```

**Codex**

```bash
codex mcp add quant-brain -- "$PWD/.venv/bin/quant-brain-stdio" --config-directory "$HOME/.local/share/quant-brain"
```

<details>
<summary><b>Claude Desktop and other JSON-configured clients</b></summary>

<br>

Use full paths, then restart the client:

```json
{
  "mcpServers": {
    "quant-brain": {
      "command": "/FULL/PATH/quant-brain-mcp/.venv/bin/quant-brain-stdio",
      "args": ["--config-directory", "/FULL/PATH/.local/share/quant-brain"]
    }
  }
}
```

</details>

Start a new session and ask: *"Use Quant Brain to list my saved companies."* An empty
list is the right answer on a fresh install.

Other clients: [client setup](docs/clients/mcp-clients.md) ·
[GitHub Copilot](docs/clients/github-copilot.md) ·
[run it on a server](docs/ops/deploy-mcp.md#choose-where-it-runs)

## Where to go next

| I want to | Read |
| --- | --- |
| Do my first research, step by step | [First research demo](docs/ops/first-research-demo.md) |
| Understand how it finds and checks filings | [How Quant Brain works](docs/product/how-it-works.md) |
| See every tool and its inputs | [Tool reference](docs/product/tools.md) |
| Copy more example prompts | [Examples](docs/product/examples.md) |
| Host it with Docker, Railway, Fly.io or AWS | [Deployment options](docs/ops/deploy-mcp.md#choose-where-it-runs) |
| Browse everything | [Documentation index](docs/README.md) |

## Good to know

- Data can be delayed, incomplete or unavailable, and coverage depends on the source.
- Some clients and live sources haven't been tested yet. See the
  [client verification status](docs/clients/mcp-clients.md#client-verification-status).
- Install from this repository. Quant Brain is not published to PyPI.
- Keep your credentials and research database out of Git.

## Contributing

Issues and pull requests are welcome. Run the [local checks](docs/ops/ci-cd.md#run-locally)
first, and use synthetic or redistributable data in tests. Never put credentials or
private research in an issue.

## License

[MIT](LICENSE). Dependencies and market data keep their own terms; see the
[dependency review](legal/dependency-review.md).
