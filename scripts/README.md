# Operator scripts

Run commands from the repository root with the configured Python 3.12 environment.
Use the linked guides for arguments, private configuration and source permissions.

| Purpose | Scripts | Guide |
| --- | --- | --- |
| Set up private research configuration | `setup_research_desk.py` | [MCP client setup](../docs/clients/mcp-clients.md) |
| Check new filings | `monitor_filings.py` | [Source and worker setup](../docs/filing-reliability.md) |
| Back up or manage saved research | `backup_research.py`, `manage_research.py` | [Self-host operations](../docs/selfhost-operations.md) |
| Import, preprocess and inspect evidence | `analyze_filings.py`, `preprocess_pdf.py`, `export_filing_original.py`, `export_evidence_pack.py` | [Filing workflow](../docs/filing-workflow.md) · [PDF processing](../docs/document-processing.md) |
| Try synthetic workflows | `demo_thesis_watch.py`, `demo_research_desk.py`, `demo_filing_reliability.py`, `demo_selfhost_research.py` | [Research desk](../docs/research-desk.md) |
| Evaluate supported outputs | `evaluate_research_report.py`, `run_fake_research_report.py`, `score_fact_benchmark.py` | [Evaluation](../docs/evaluation.md) |
| Prepare or update a personal VPS | `setup-personal-vps.sh`, `update-personal-vps.sh` | [VPS deployment](../docs/vps-deployment.md) |

These are operator commands, rather than importable financial calculation modules.
Keep reusable behavior in `core/` or `tools/`, and use `examples/` for small offline
examples. The recurring filing worker runs only when explicitly started or installed.
