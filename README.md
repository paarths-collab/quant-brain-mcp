<p align="center">
  <a href="https://quant-brain-mcp-website.vercel.app/#film"><img src="docs/images/hero.jpg" alt="Quant Brain. Financial research, inside your AI assistant. Click to watch the demo." width="100%"></a>
</p>

<p align="center">
  <a href="https://github.com/paarths-collab/quant-brain-mcp/actions/workflows/ci.yml"><img src="https://github.com/paarths-collab/quant-brain-mcp/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI status"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-1f7a85" alt="MIT license"></a>
  <img src="https://img.shields.io/badge/python-3.12-1f7a85" alt="Python 3.12">
</p>

<p align="center">
  <a href="https://quant-brain-mcp-website.vercel.app/"><b>Website</b></a> ·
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

Click a picture to jump to that step. The numbers are real output from Quant Brain's
tools, run on bundled **synthetic companies and prices**. The design matches the project website;
your assistant will show the results in its own style.

<table>
  <tr>
    <td width="33%"><a href="#1-read-the-financials"><img src="docs/images/thumb-financials.jpg" alt="Financials"></a><br><b>1. Financials</b></td>
    <td width="33%"><a href="#2-check-your-own-rules"><img src="docs/images/thumb-rules.jpg" alt="Your rules"></a><br><b>2. Your rules</b></td>
    <td width="33%"><a href="#3-compare-companies"><img src="docs/images/thumb-peers.jpg" alt="Peers"></a><br><b>3. Peers</b></td>
  </tr>
  <tr>
    <td width="33%"><a href="#4-test-a-valuation"><img src="docs/images/thumb-valuation.jpg" alt="Valuation"></a><br><b>4. Valuation</b></td>
    <td width="33%"><a href="#5-track-a-thesis"><img src="docs/images/thumb-thesis.jpg" alt="Thesis Watch"></a><br><b>5. Thesis Watch</b></td>
    <td width="33%"><a href="#6-backtest-a-strategy"><img src="docs/images/thumb-backtest.jpg" alt="Backtest"></a><br><b>6. Backtest</b></td>
  </tr>
</table>

### 1. Read the financials

Import a filing and get revenue, profit and cash flow by period. Each number keeps its
unit, accounting basis, availability date and source.

<a href="docs/product/filing-workflow.md"><img src="docs/images/financials.jpg" alt="ALPHA quarterly and twelve month financials, with the source of Q4 revenue" width="100%"></a>

[Filing guide](docs/product/filing-workflow.md) · [Back to tour](#take-the-tour) · **[Next: Your rules →](#2-check-your-own-rules)**

### 2. Check your own rules

Say what a good company looks like to you. Nothing is active until you accept it, and
every check returns pass, fail or unknown. Missing data never counts as a pass.

<a href="docs/product/how-it-works.md#4-your-rules"><img src="docs/images/rules.jpg" alt="Rule audit: ALPHA fails at 9.8% revenue growth against a 10% rule, BETA passes" width="100%"></a>

[How rules work](docs/product/how-it-works.md#4-your-rules) · [← Financials](#1-read-the-financials) · **[Next: Peers →](#3-compare-companies)**

### 3. Compare companies

Put companies side by side for the same period, with each ratio calculated from the
stored figures.

<a href="docs/product/research-desk.md#financials-and-comparisons"><img src="docs/images/peers.jpg" alt="ALPHA and BETA compared on revenue, margins, cash conversion and growth" width="100%"></a>

[Comparison guide](docs/product/research-desk.md#financials-and-comparisons) · [← Your rules](#2-check-your-own-rules) · **[Next: Valuation →](#4-test-a-valuation)**

### 4. Test a valuation

Choose growth and discount rates to see downside, base and upside cases. The results
are calculations from your assumptions, not price targets.

<a href="docs/product/research-desk.md#valuation-and-guidance"><img src="docs/images/valuation.jpg" alt="Downside, base and upside value per share, with warnings about the assumptions" width="100%"></a>

[Valuation guide](docs/product/research-desk.md#valuation-and-guidance) · [← Peers](#3-compare-companies) · **[Next: Thesis Watch →](#5-track-a-thesis)**

### 5. Track a thesis

Write down what must stay true for your idea to hold. When new results arrive, see
what held, what broke and what can't be confirmed.

<a href="docs/product/thesis-watch.md"><img src="docs/images/thesis.jpg" alt="A thesis with one assumption held, one broken and one unknown" width="100%"></a>

[Thesis Watch guide](docs/product/thesis-watch.md) · [← Valuation](#4-test-a-valuation) · **[Next: Backtest →](#6-backtest-a-strategy)**

### 6. Backtest a strategy

Compare a strategy with buy and hold, including trading costs and drawdown. This one
uses the offline demo server. Backtests on real prices need the optional Yahoo provider,
which is off by default. Past results don't predict future returns.

<a href="docs/product/demo-walkthrough.md#use-the-local-mcp-server"><img src="docs/images/backtest.jpg" alt="Synthetic strategy equity against buy and hold, with drawdown and trading costs" width="100%"></a>

[Backtest guide](docs/product/demo-walkthrough.md#use-the-local-mcp-server) · [← Thesis Watch](#5-track-a-thesis) · **[Next: Install it →](#quick-start)**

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
