# Local research workspace

The Next.js workspace is a local interface for the authenticated Quant Brain MCP
server. Python remains responsible for financial calculations, filing data and
owner-scoped storage. The browser never receives the MCP bearer token.

## First-time setup

Install Python 3.12 and the server dependencies, then create a private research
configuration if this installation does not already have one. Existing files are
not overwritten:

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip install --require-hashes -r requirements_filing.lock
.venv/bin/python scripts/setup_research_desk.py
cd web
npm ci
cd ..
```

Node.js 22 or later and npm are required. `npm ci` is an explicit setup step;
the launcher does not download packages. For optional SEC access, configure your
own public contact with `python scripts/setup_research_desk.py --configure-sec`.
Keep `.quant-brain` and its configuration files private.

## Start

From the project root:

```bash
.venv/bin/python scripts/start_research_web.py
```

Open `http://127.0.0.1:3000`. Use `--web-port 3001` to choose another local
port, or `--config-directory /private/path/to/config` for an existing private
configuration directory. The launcher reads its environment files directly;
you do not need to source them in a shell. It validates the private token against
the configured MCP endpoint and checks the server's MCP identity before reuse.
If the local MCP endpoint is unavailable, it starts a server bound to
`127.0.0.1` using the configured `PORT` (8000 by default). An occupied port with
an unrelated or unauthenticated service is refused. An explicitly configured
`QUANT_MCP_URL` may point to an HTTPS `/mcp` endpoint or a loopback HTTP endpoint;
remote services must already be running and accept the configured bearer token.

Stop the launcher with Ctrl-C. It stops the web server and any MCP server it
started; an MCP server that was already running is left alone. This is a local
development workflow, not a hosted deployment. See [self-host operations](selfhost-operations.md)
for backups and the separate filing worker.


## Data modes and access

The connected workspace uses the existing private research database. Add a company,
import a supported filing, inspect source evidence, save/evaluate a thesis, screen
stored companies, compare peers, model valuations and track sourced guidance.
Missing metrics remain unavailable. Monetary display abbreviations preserve the
exact normalized source value in the evidence view; all period labels use UTC.

**Explore demo** uses an explicitly invented browser-side fixture and disables
backend writes and network-source actions. It never silently replaces failed live
data. Stored synthetic evidence is also labelled when it appears in a connected
workspace. Research/demo modes do not change the backend's model-independent MCP
contract. Bearer credentials stay in server-only modules; there is no browser token
field or `NEXT_PUBLIC` token. Requests are restricted to loopback hosts and matching
origins, and the launcher refuses network-binding overrides.

The dashboard remains single-user and local-only. It does not implement dashboard
login or HTTP OAuth, and the supported launcher does not expose it publicly. A
shared deployment requires an authentication design before publication. Restatement
reconciliation, split adjustment and automatic repair of older imported facts are
unchanged research-engine limitations; this UI does not overwrite existing evidence.
Streamlit entrypoints remain legacy alternatives, while this is the primary web UI.

## Verify the web project

```bash
cd web
npm ci
npm run typecheck
npm test
npm run build
```

The package scripts disable Next.js telemetry. The Python launcher is covered by
`python -m pytest -q tests/test_research_web_launcher.py`. The web tests exercise
MCP authentication, local host/Origin checks, request limits, bounded operation
budgets, uncertain outcomes and decimal-scale inputs. Interrupted writes can still
complete in the backend; refresh source or thesis state before retrying.
