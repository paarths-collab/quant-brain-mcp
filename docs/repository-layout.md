# Repository layout

The supported product centers on the Python MCP backend and CLI workflows.
The Next.js interface is deferred and kept outside the active changes. Public
entry points and dependency profiles remain at the root so clients, CI and
hosting configurations retain their documented paths.

```text
quant-brain-mcp/
├── core/                 Financial facts, filing ingestion, research and storage
├── tools/                Market, indicator, strategy and portfolio implementations
├── knowledge/            Descriptive indicator, strategy and optimizer metadata
├── utils/                Shared JSON serialization helpers
├── tests/                Python unit, integration and regression coverage
│   └── fixtures/         Public synthetic and contract fixtures
├── examples/             Small offline examples and sample research inputs
├── scripts/              Operator commands, demos and evaluation utilities
├── docs/                 User, operator, architecture and validation guides
│   └── clients/          Model-independent and editor-specific MCP setup
├── deploy/selfhost/      Optional filing-worker service template
├── .github/              CI workflow and Copilot guidance
└── .streamlit/           Defaults for optional legacy local dashboards
```

## Root entry points

| Files | Purpose |
| --- | --- |
| `fastmcp_server.py`, `mcp_stdio.py`, `main.py`, `start_mcp.bat` | Canonical MCP server and compatible launchers |
| `render_app.py`, `internal_app.py` | Authenticated outer ASGI app and restricted internal server |
| `research_cli.py`, `workbench_cli.py`, `workbench_mcp.py` | Research-runtime and lightweight workbench entry points |
| `dashboard.py`, `research_dashboard.py` | Optional legacy Streamlit interfaces |
| `smoke_test.py` | Runtime and image-generation check used by CI and deployment builds |
| `requirements*` | Documented Python dependency profiles and reproducible locks |
| `render.yaml`, `runtime.txt`, `server.json` | Hosting and MCP registry configuration |
| `mcp-instructions.md` | Instructions loaded by the canonical MCP server |

The server reads `mcp-instructions.md` relative to its entry point. Moving it
without updating the loader would change client guidance. Changes to root
launchers or dependency paths must update clients, CI, deployment files and
documentation together.

## Adding files

Put Python behavior in `core/` or the corresponding `tools/` domain, operator
commands in `scripts/`, runnable examples in `examples/`, and Python tests in
`tests/`. Follow existing module names, keep one maintained copy of each guide,
and link new documentation from [docs/README.md](README.md).

Private credentials, research databases, retained filing originals and local
workspaces belong in the ignored `.quant-brain/` directory. Installed environments,
caches and build outputs are also ignored. Do not copy them into examples,
fixtures or source folders. Generated artifacts from the parked frontend remain
ignored; they are not part of the MCP release.
