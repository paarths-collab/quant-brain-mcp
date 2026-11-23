# Connecting an MCP client

Quant Brain's release contract describes 101 tools, including the owner-scoped NSE broker quote: the 66 retained baseline
names, 20 market-specific operations, local listing registration, nine user rule tools and four workflow tools. The server performs deterministic work;
the client's assistant interprets results. The optional
[shared research skill](../../skills/quant-brain-research/SKILL.md) guides three
journeys and does not change the MCP server or install itself.

See [the local-first setup and optional provider guide](local-research.md).

## Recommended clients

Use **Claude Code** or **Codex**. Company research means opening filings, importing
them and checking periods, basis and units over many steps; agentic coding clients
do that work, while chat apps tend to answer from search snippets without opening
the documents. Both clients also bring their own web search, so Quant Brain's
optional search providers can stay switched off. Quant Brain is self-hosted: run it
locally over stdio, or on your own server over HTTP.

## Local setup

Use Python 3.12 and the [installation guide](../repository-layout.md#install-and-run).
`requirements/research.txt` is a compatibility profile for deterministic research;
the base runtime does not require graph or model packages. Facts and thesis tools
are enabled by default; set `QUANT_THESIS_ENABLED=0` to opt out. The installed
stdio entry point remains `quant-brain-stdio`. Protect the private configuration
directory and credentials. The process's authenticated owner controls access;
`QUANT_STDIO_OWNER` selects the local stdio owner scope.

For a client that supports local stdio, configure its command to the installed
`quant-brain-stdio` entry point and consult that client's own documentation for
its current configuration syntax. Do not share private configuration, tokens,
SEC contact details or local paths. See [self-host operations](../ops/selfhost-operations.md)
for operator setup and backups and the [tool reference](../product/tools.md) for
capabilities and limitations.

## HTTP

The existing Streamable HTTP server uses bearer authentication, mapping token
hashes to owners. The default local endpoint is `http://127.0.0.1:8000/mcp`;
localhost is not reachable from a hosted client. OAuth is not implemented.
Integrations needing new hosted authentication are deferred. No public endpoint,
new hosting or plugin publication is included in this release plan.

## Client verification status

The Codex CLI stored-data entry below passed; other client entries remain **not run**.
Versions, transport and authentication are unverified for pending clients; an SDK protocol
simulation does not establish client support. Each tested entry must record the
artifact/commit, client version, OS/runtime, transport, authentication, market,
inputs, tool calls, outcome, timestamp and limitations without credentials.

| Client | Version | Transport | Authentication | Actual journey |
| --- | --- | --- | --- | --- |
| Codex CLI | 0.166.0-alpha.5.1 | Local stdio | Local owner scope; existing ChatGPT client login | Passed synthetic stored-data journeys for NSE and US, local registration/resolution and disabled-provider refusal; live sources and desktop UI not tested |
| Claude Code | Pending | Pending | Pending | Not run |
| Claude Desktop (local) | Pending | Pending | Pending | Not run |
| Hermes Agent | Pending | Pending | Pending | Not run |
| Hosted ChatGPT | Pending | Pending | Pending | Not run; new hosted authentication deferred |

The tested local workflow is recorded in [the candidate verification evidence](../engineering/local-first-verification.json). Live source-backed or other-client claims require their own checks. Live-source and
installed-package protocol checks are separate evidence, and pending checks must
not be reported as verified integrations.
