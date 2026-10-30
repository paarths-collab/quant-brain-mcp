# Documentation

Start with the [project README](../README.md) for installation and the current
feature boundaries. The [repository map](repository-layout.md) explains where
implementation, tests and operator commands belong. The Next.js dashboard is deferred.

| Task | Guide |
| --- | --- |
| Run the MCP server | [Getting started](getting-started.md) · [MCP client setup](clients/mcp-clients.md) |
| Connect an MCP client | [Client setup](clients/mcp-clients.md) · [Copilot in VS Code](clients/github-copilot.md) |
| Ask a model for a dashboard | [Dashboard requests](claude-dashboard.md) |
| Understand the public tools and inputs | [Tool reference](tools.md) · [Examples](examples.md) |
| Research financial statements | [Research desk and optional legacy interface](research-desk.md) · [Financial fact contract](fact-contract.md) |
| Track assumptions | [Thesis Watch](thesis-watch.md) |
| Import and process filings | [Filing workflow](filing-workflow.md) · [Question workflow](filing-question-validation.md) · [PDF processing](document-processing.md) |
| Configure sources and updates | [Filing reliability](filing-reliability.md) · [Free data sources](free-data-sources.md) |
| Back up and operate a self-host | [Operations](selfhost-operations.md) · [Worker service](../deploy/selfhost/README.md) |
| Configure hosting | [MCP without a dashboard](deploy-mcp.md) · [Deployment reference](deployment.md) · [Optional agent VPS](vps-deployment.md) |
| Use the optional agent research runtime | [Runtime setup](research-runtime.md) · [Roles and tools](agents-and-tools.md) |
| Review verification and remaining limits | [Review resolution](review-resolution.md) · [Original MCP checks](original-mcp-validation.md) · [Research desk checks](research-desk-validation.md) |
| Maintain the dependencies | [Dependency maintenance](dependency-maintenance.md) |
| Understand design and planned scope | [Architecture](architecture.md) · [Roadmap](global-research-roadmap.md) |

Validation documents record particular test runs and supported inputs. They do
not guarantee live availability or coverage of every issuer and filing layout.
The dated design notes under `superpowers/` describe historical planning, rather
than the current public tool contract.
