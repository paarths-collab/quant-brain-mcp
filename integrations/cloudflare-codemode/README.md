# Compare two strategies with Cloudflare Code Mode

A client sends one MCP `code` call to a local Cloudflare Worker. Its JavaScript
calls the SMA crossover and RSI mean-reversion tools concurrently. The upstream
Python server calculates both results. The demo uses the same 504 synthetic
daily bars for each strategy and requires no market-data account.

## Run the demo

Install the project's [Python research environment](../../docs/ops/first-research-demo.md)
and a current Node.js LTS with npm. Start in this directory in both terminals.
Leave the ordinary HTTP server stopped if it occupies port 8000.

In terminal one, install the locked JavaScript dependencies and start the Worker:

```sh
npm ci
npm run dev
```

In terminal two, start the synthetic Python backend, run the comparison after
the backend reports it is listening, and stop it when finished:

```sh
export QUANT_TOKEN="$(openssl rand -hex 32)"
../../.venv/bin/python demo_backend.py &
demo_pid=$!
# Wait for the backend to report startup complete.
npm run smoke
kill "$demo_pid"
unset QUANT_TOKEN
```

Stop the Worker with Ctrl+C. A successful smoke test prints two strategy names,
total returns, drawdowns and win rates. Use the synthetic label when presenting
these figures. Connect a local bearer-capable MCP client to
`http://127.0.0.1:18788/mcp` with the same token while both processes are
running. The regular Quant Brain tools remain available through the Python server.

For a real ticker, point `QUANT_MCP_URL` at a trusted Quant Brain HTTPS endpoint
you operate, enable its price provider, and use its per-owner bearer credential.
The Worker authenticates against that upstream. Each code execution is isolated,
with direct outbound networking disabled and only the two backtest methods
exposed. The default configuration is for local development.
[Cloudflare Code Mode](https://developers.cloudflare.com/agents/tools/codemode/)
