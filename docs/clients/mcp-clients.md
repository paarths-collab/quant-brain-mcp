# Connecting an MCP client

Install the selected requirements profile, then install the application with
`python -m pip install --no-deps -e .` before using the commands below. See the
[installation and migration guide](../repository-layout.md#install-and-run).

Quant Brain's canonical server exposes 66 tools through MCP. A model and an MCP
client are different: the model reasons over results, while the client starts or
connects to the server and makes tool calls. Claude, GPT, Gemini and local models
can use the same server **when the chosen client supports the relevant MCP
transport**. The core server does not require an inference SDK or model account;
provider credentials are not bundled. The separate Codex background research
workflow is optional and requires its own setup and model access.

## Local stdio

Install Python 3.12 and the project dependencies, then create the private desk
configuration from the project directory:

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements/base.txt
.venv/bin/python -m pip install --require-hashes -r requirements/desk.lock
.venv/bin/python scripts/ops/setup_research_desk.py
```

In a client that accepts the standard `mcpServers` JSON format, substitute your
absolute project and Python paths:

```json
{
  "mcpServers": {
    "quant-brain": {
      "command": "/path/to/project/.venv/bin/python",
      "args": [
        "-m", "quant_brain.mcp.stdio",
        "--config-directory",
        "/path/to/project/.quant-brain"
      ]
    }
  }
}
```

Use the equivalent absolute `python.exe` path on Windows. Client configuration
locations and supported syntax vary. The launcher reads the generated private
`research-desk.env` and optional `research-sec.env` itself; a client does not
need to source a shell file. The OS user running the local process controls access;
`QUANT_STDIO_OWNER` selects its owner scope (default `local-research`). Keep the
configuration directory private. For optional SEC discovery, each self-hosted
installation supplies its own public contact with
`python scripts/ops/setup_research_desk.py --configure-sec`. No contact is bundled.

The legacy `python -m quant_brain.mcp.legacy` and `scripts/ops/start_mcp.bat` entry points forward to the same
canonical tool surface. The project tests protocol behavior using the MCP SDK;
that is not a claim that every product supports the same configuration or
one-click authentication. Consult the client documentation for its transport
and installation requirements.

## HTTP and remote access

For local HTTP, source the generated configuration in the server process and run:

```bash
source .quant-brain/research-desk.env
# Also source .quant-brain/research-sec.env if SEC access was configured.
python -m quant_brain.mcp.http
```

The local endpoint is `http://127.0.0.1:8000/mcp` by default. An HTTP client must
send `Authorization: Bearer <QUANT_CLIENT_TOKEN>`; the configured server stores
token hashes and maps each token to an owner. Protect the token and avoid
embedding it in shared config or logs. For remote access, use a reachable HTTPS
endpoint with TLS and a bearer token; localhost is not reachable from a hosted
client. OAuth is not implemented by this server. Some hosted clients require
OAuth or another authentication scheme, in which case an appropriately secured
gateway is needed. Check the actual client's HTTP and header support before
choosing this route.

See [self-host operations](../ops/selfhost-operations.md) for worker and backup
procedures, [MCP-only deployment](../ops/deploy-mcp.md) for Linux hosting,
and [the tool reference](../product/tools.md) for the catalog.
