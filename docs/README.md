# Documentation

Start with [how Quant Brain works](product/how-it-works.md) or the [project README](../README.md) for the product overview and the
[repository map](repository-layout.md#install-and-run) for installation, migration
and file ownership.

| Task | Guide |
| --- | --- |
| Run the MCP server | [Getting started](ops/getting-started.md) · [MCP client setup](clients/mcp-clients.md) |
| Connect an MCP client | [Client setup](clients/mcp-clients.md) · [Copilot in VS Code](clients/github-copilot.md) |
| Ask a model for a dashboard | [Dashboard requests](product/claude-dashboard.md) |
| Understand the public tools and inputs | [Tool reference](product/tools.md) · [Examples](product/examples.md) |
| Research financial statements | [Research desk and optional legacy interface](product/research-desk.md) · [Financial fact contract](engineering/fact-contract.md) |
| Track assumptions | [Thesis Watch](product/thesis-watch.md) |
| Import and process filings | [Filing workflow](product/filing-workflow.md) · [Question workflow](validation/filing-question-validation.md) · [PDF processing](ops/document-processing.md) |
| Configure sources and updates | [Filing reliability](ops/filing-reliability.md) · [Past NSE results and search providers](clients/results-history.md) · [Free data sources](product/free-data-sources.md) |
| Back up and operate a self-host | [Operations](ops/selfhost-operations.md) · [Worker service](../deploy/selfhost/README.md) |
| Configure hosting | [MCP without a dashboard](ops/deploy-mcp.md) · [Deployment reference](ops/deployment.md) · [Optional agent VPS](ops/vps-deployment.md) |
| Migrate historical research | [Runtime retirement](ops/research-runtime.md) · [Release contracts](engineering/release-contracts.md) |
| Review verification and remaining limits | [Review resolution](validation/review-resolution.md) · [Original MCP checks](validation/original-mcp-validation.md) · [Research desk checks](validation/research-desk-validation.md) |
| Check and deliver builds | [CI and private delivery](ops/ci-cd.md) |
| Maintain the dependencies | [Dependency maintenance](ops/dependency-maintenance.md) |
| Understand design and planned scope | [Architecture](engineering/architecture.md) · [Roadmap](engineering/global-research-roadmap.md) |
| Review the next release tasks | [Model-free NSE and US release plan](engineering/model-free-nse-us-release-plan.md) |

Validation documents record particular test runs and supported inputs. They do
not guarantee live availability or coverage of every issuer and filing layout.
