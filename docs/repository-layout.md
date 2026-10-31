# Repository layout

Engineering documentation for the MIT-licensed Quant Brain project. During release preparation, keep
implementation details and this documentation inside authorized repositories.

```text
quant-brain-mcp/
├── AGENTS.md             Project-specific development instructions
├── .github/              CI and verified artifact delivery
├── src/quant_brain/       Installable Python application
│   ├── mcp/              Authenticated HTTP and local stdio transports
│   ├── cli/              Migration, workbench and filing-worker commands
│   ├── core/             Financial facts, filings, research and persistence
│   ├── tools/            Indicators, strategies, market and portfolio calculations
│   ├── knowledge/        Indicator, strategy and optimizer metadata
│   ├── resources/        Packaged MCP instructions
│   ├── ui/               Optional local Streamlit interfaces
│   └── utils/            Shared serialization
├── config/               Configuration templates without credentials
├── requirements/         Pinned runtime profiles and lockfiles
├── deploy/selfhost/      Provider-independent service templates
├── scripts/
│   ├── ops/              Setup, backups, maintenance and evidence exports
│   ├── demos/            Explicitly synthetic journeys
│   └── dev/              Smoke checks, evaluation and license inventory
├── tests/                Unit, integration and regression coverage
├── examples/             Small examples and synthetic inputs
├── legal/                License review and retained dependency notices
├── docs/                 Product, operations, engineering and validation guides
└── pyproject.toml        Package metadata, CLI entry points and test configuration
```

## Install and run

Use Python 3.12, install a pinned dependency profile, then install the application:

```bash
python -m pip install -r requirements/base.txt
python -m pip install --require-hashes -r requirements/filing.lock
python -m pip install --no-deps -e .
```

For the model-free base plus PDF compatibility profile use `requirements/research.txt`. The standalone
workbench profile is `requirements/desk.lock`. Optional native PDF dependencies are
in `requirements/pdf.lock`. Profiles describe development/runtime dependencies;
[dependency and data-rights review](../legal/README.md) is a separate requirement.

| Purpose | Entry point |
| --- | --- |
| Authenticated HTTP | `quant-brain` or `python -m quant_brain.mcp.http` |
| Local stdio | `quant-brain-stdio` or `python -m quant_brain.mcp.stdio` |
| Explicit backed-up release migration | `quant-brain-migrate --database PATH --backup NEWARCHIVE` |
| Offline workbench CLI | `quant-brain-workbench` |
| Workbench stdio | `python -m quant_brain.mcp.workbench` |
| Recurring filing worker | `quant-brain-filing-worker` |
| Optional local research UI | `python -m streamlit run src/quant_brain/ui/research.py --server.address 127.0.0.1` |

The package includes its MCP instructions as resources, so it works outside the
source checkout. Application modules must not import operator scripts. Keep tests,
demos, private documents, secrets, databases and build outputs out of runtime wheels.

## Migrating an existing checkout

Root Python launchers have moved into the package. Replace direct file commands
with the module or CLI entry points above. Update existing service units as well as
their virtual environments: install the package before restarting, and replace old
ASGI application paths with `quant_brain.mcp.http:app`. Retire the internal
service and model-auth startup hooks; model login is no longer supported.
Existing history requires an explicit stopped-service, backed-up
[release migration](ops/research-runtime.md#upgrade-an-old-agent-installation-explicitly);
reading old reports does not migrate or recover jobs. The templates and first
installer use one HTTP service; existing hosts need their units migrated explicitly. Do not restart an unmigrated host using
only a Git pull. Keep private credentials and state outside the checkout.

Add domain logic to the appropriate application package, maintenance commands to
`scripts/ops`, examples to `examples`, and tests to `tests`. Local state stays in
the ignored `.quant-brain/` directory or a private configured state directory.
