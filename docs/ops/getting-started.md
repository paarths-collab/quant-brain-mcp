# Getting Started

Install the selected requirements profile, then install the application with
`python -m pip install --no-deps -e .` before using the commands below. See the
[installation and migration guide](../repository-layout.md#install-and-run).

Hosted connections require an operator-issued bearer token. Use a client with custom Authorization-header support; this server does not provide an OAuth login flow. See [deployment configuration](deployment.md).

## Run the MCP server locally

This runs the model-free server, including default-enabled Thesis Watch and
deterministic company research tools. The optional dashboard is not required.
Use Python 3.12 on macOS or Linux:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements/base.txt
python -m pip install --no-deps -e .
```

Create a private local token once. The file below is ignored by Git; keep it
private and reuse it in both the server and client terminals:

```bash
python - <<'PY'
import hashlib, json, os, secrets, shlex
from pathlib import Path
folder = Path('.quant-brain')
folder.mkdir(exist_ok=True, mode=0o700)
path = folder / 'local.env'
token = secrets.token_urlsafe(32)
settings = {
    'QUANT_CLIENT_TOKEN': token,
    'MCP_API_KEYS': json.dumps({'local-demo': hashlib.sha256(token.encode()).hexdigest()}),
    'HOST': '127.0.0.1',
    'PORT': '8000',
}
with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as f:
    f.write(''.join(f'export {key}={shlex.quote(value)}\n' for key, value in settings.items()))
print('Created private .quant-brain/local.env')
PY
source .quant-brain/local.env
python -m quant_brain.mcp.http
```

If the file already exists, skip token generation and source the existing file.
Do not disable authentication to get past HTTP 401 or 503. In a second terminal:

```bash
source .venv/bin/activate
source .quant-brain/local.env
python scripts/dev/smoke_test.py --live
```

That command uses the actual MCP protocol to check authentication, discovery,
quotes, company profile, RSI/MACD, ADX/Aroon, the original SMA backtest and a
hypothetical trade calculation. It uses public market data, makes no model calls,
and places no orders. A provider outage is a failed check, not substituted data.

Connect an MCP client to `http://127.0.0.1:8000/mcp` with the header
`Authorization: Bearer <value of QUANT_CLIENT_TOKEN>`. The client and server must
use the same private token. A hosted connector cannot reach this local address.

For your demonstration, ask for `get_quote` on TCS.NS, `analyze_momentum` with
`["rsi", "macd"]`, then `backtest_sma_crossover`. Show the returned source/time
limitations and execution assumptions. Short price histories now return an
explicit insufficient-history response; unavailable statistics are null.

The seven original backtests use completed-bar signals, next-bar opening-price
fills, a 0.1% fee per order, and closing-price valuations. They assume no slippage.
They do not trade on the same closing price that produced the signal.

Install `requirements/research.txt` for the compatibility profile with bounded
PDF extraction. It contains no model runtime. Charts need Chrome/Chromium for
Kaleido; durable price alerts need PostgreSQL. The live market check alone does
not establish those optional capabilities.

## Choose your endpoint

Saved facts, theses and deterministic filing workflows are enabled by default.
Set `QUANT_THESIS_ENABLED=0` only to disable them. Follow the
[Thesis Watch guide](../product/thesis-watch.md) for examples; any instructions to
opt in to thesis support are unnecessary on the model-free release. PDF/filing
parsing additionally needs the filing dependencies.

For a personal VPS, use your configured public URL, such as
`https://quant.example.com/mcp`, after completing the [VPS setup](vps-deployment.md).
The example domain is a placeholder. Use only the endpoint configured for your
licensed installation. Transport: **Streamable HTTP**. Verify the deployed revision,
authentication and enabled features separately. `/mcp` is a protocol endpoint.

## Model-free runtime and historical reports

The server never asks for a model login or starts an internal agent runtime.
Use your client's assistant to choose deterministic tools and interpret results.
Historical status/report reads preserve original model provenance and never
recover or migrate unfinished jobs. `start_research` is retired. Existing agent
installations need the explicit [backed-up upgrade](research-runtime.md#upgrade-an-old-agent-installation-explicitly).

## Claude Desktop / Claude Web

1. Open **Customize → Connectors → Add → Add custom connector**.
2. Enter the server's public HTTPS `/mcp` URL.
3. Choose **No sign in** for OAuth, since this server uses a fixed bearer token.
4. Under **Request headers**, set `Authorization` to `Bearer <operator-issued token>`.
5. Add the connector and enable it for the conversation.

The request originates from Anthropic's cloud, including in Desktop; `localhost`
URLs do not work as remote connectors. Local Desktop stdio servers are a separate
mechanism. [Official connector instructions](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp).

## Claude Code (CLI)

Load your operator-issued token into `QUANT_CLIENT_TOKEN` from a local secret
store, then use a literal variable reference:

```sh
claude mcp add-json --scope user quant-brain '{"type":"http","url":"https://mcp.example.com/mcp","headers":{"Authorization":"Bearer ${QUANT_CLIENT_TOKEN}"}}'
claude mcp list
claude
```

Keep the JSON single-quoted, and launch Claude with that environment variable set.
For local HTTP, use `http://127.0.0.1:8000/mcp` instead of the hosted
URL. Check `/mcp` inside Claude to confirm connection.
[Official Claude Code MCP documentation](https://code.claude.com/docs/en/mcp).

## Other MCP clients

Use an MCP Streamable HTTP client with bearer-header support, or a local stdio
client configured with `quant-brain-stdio`. See the [client guide](../clients/mcp-clients.md).

## First prompt to try

> *"Check the quote, momentum and trend for RELIANCE.NS. Show source timestamps and missing data."*

Claude will call `get_quote`, `analyze_momentum`, and `analyze_trend` and synthesize the answer.

## Ticker format

| Market | Format | Examples |
|---|---|---|
| US | plain symbol | `AAPL`, `MSFT`, `NVDA` |
| India (NSE) | symbol + `.NS` | `RELIANCE.NS`, `TCS.NS` |
| Indices | caret prefix | `^GSPC` (S&P 500), `^NSEI` (NIFTY 50) |

Use an explicit market and listing. The `nse_*` and `us_*` company-research
routes resolve listings before quote/history calls; pass the returned listing ID.
There is no cross-market suffix retry. BSE company research is deferred.

## Troubleshooting

### First request times out / "connection lost"

A sleeping hosted service can take time to wake. Retry a transient timeout with bounded backoff and check deployment logs if it persists. Authentication errors need configuration changes rather than repeated retries. Check liveness anytime:

```bash
curl https://mcp.example.com/health
```

### "Missing session ID"

The server runs stateless HTTP. Reconnect the client and confirm the URL ends in `/mcp`.

### A ticker returns "No data found"

- For legacy NSE quote inputs, use an explicit `.NS` symbol; do not rely on suffix retry.
- Symbols can change after corporate actions; verify the current exchange symbol.
- Yahoo occasionally rate-limits; retry after a few seconds.

## Data expectations

- **Quote freshness**: provider delay varies. `as_of` / `fetched_at` record retrieval, not trade time; `market_timestamp` is unknown when the provider does not supply it.
- **NSE quotes**: the tool discloses an approximate delay; actual price age is unknown without a provider observation timestamp.
- **History**: daily bars, selectable window from `1d` to `max` via the `period` parameter (default `2y`).
- **History adjustment**: historical analysis requests dividend/split-adjusted bars; this is distinct from quote snapshots.

These ticker conventions describe legacy market-tool inputs. Prefer the explicit
`nse_*` and `us_*` routes for supported NSE and NYSE/Nasdaq company research.
BSE is deferred for those routes; a provider quote convention does not establish
supported company-research coverage. Existing ticker-only history remains
unresolved until an explicit listing identity is available.

## Research desk

For the local dashboard, synthetic demo, shared owner setup, SEC sync and worker, see the [Research Desk guide](../product/research-desk.md). The optional local dashboard needs `requirements/desk.txt`; the MCP server uses
`requirements/base.txt` plus filing dependencies when required. None requires
a model runtime or model account.
