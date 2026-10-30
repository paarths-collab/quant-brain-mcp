# GitHub Copilot in VS Code

First install the Python dependencies and generate the private research
configuration using the [MCP client guide](mcp-clients.md). Quant Brain's canonical
stdio entry point is `python -m quant_brain.mcp.stdio`; the model-independent core needs no model SDK.

## Connect the local server

In VS Code, run **MCP: Add Server** from the Command Palette and choose
**Command (stdio)**. Supply your own absolute Python and project paths:

```text
/path/to/quant-brain-mcp/.venv/bin/python -m quant_brain.mcp.stdio --config-directory /path/to/quant-brain-mcp/.quant-brain
```

On Windows, use the virtual environment's `Scripts/python.exe`. Quote paths that
contain spaces. Choose a unique server ID such as `quant-brain` and select the
configuration destination appropriate for your installation. The launcher reads
its private configuration directly; do not put bearer tokens or SEC contact details
in chat or a shared workspace configuration.

VS Code's configuration format and harness options can change. Follow its
[official MCP setup documentation](https://code.visualstudio.com/docs/agent-customization/mcp-servers)
for the current destination, schema and server controls. The generic `mcpServers`
example in the client guide is not a claim that every editor uses that schema.

## Verify and use

Start the configured server using the client controls. Ask Copilot:

> Use the Quant Brain MCP tools to list the companies in my saved research workspace. Report missing coverage without adding companies or fetching reports.

Inspect the tool call and its returned result. For company dashboards, use the
[dashboard request guide](../product/claude-dashboard.md); the same data tools support
compatible clients regardless of the chosen model. A successful protocol check
does not establish live provider availability.
