# Dependency profiles

Use Python 3.12. Paths following `-r` inside these files are relative to this directory.

| Profile | Purpose |
| --- | --- |
| `base.in`, `base.lock`, `base.txt` | Canonical market/MCP runtime input, pins and install entry point |
| `research.txt` | Model-free compatibility profile: base runtime plus pypdf, pdfplumber and pypdfium2 |
| `filing.txt`, `filing.lock` | Bounded document extraction |
| `demo.txt` | Lightweight local workbench |
| `desk.txt`, `desk.lock` | Workbench plus deterministic company research |
| `pdf.txt`, `pdf.lock` | Optional native repair and OCR dependencies |
| `build.txt` | Pinned distribution build backend |
| `dev.txt` | Test runner plus build tooling |
| `mcp.txt` | Compatibility alias for the canonical base profile |

After installing the desired profile, install the application with
`python -m pip install --no-deps -e .` for development or
`python -m pip install --no-deps .` for a deployment. The package does not select
a runtime profile on your behalf. Read the [dependency and data-rights review](../legal/dependency-review.md)
before distributing or operating the product commercially.

No supported runtime profile requires a model SDK, LangGraph, a Codex CLI or a
model account. `research.txt` retains its filename for deterministic filing/PDF
compatibility. It is not an embedded agent runtime. Basic fact/thesis operations
are enabled by default; PDF parsing and native repair/OCR remain optional.


The base/research profiles no longer install yfinance. Local catalog registration,
imported filings and deterministic research work without it. Optional Yahoo access
uses `python -m pip install -r requirements/yfinance.txt` plus the explicit runtime
setting `QUANT_YFINANCE_ENABLED=1`. Installing the profile alone does not enable
requests. Yahoo data terms are separate from the software license. No paid feed
or hosted service is required for the default local workflow.
