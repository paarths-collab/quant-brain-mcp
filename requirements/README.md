# Dependency profiles

Use Python 3.12. Paths following `-r` inside these files are relative to this directory.

| Profile | Purpose |
| --- | --- |
| `base.in`, `base.lock`, `base.txt` | Canonical market/MCP runtime input, pins and install entry point |
| `research.txt` | Base runtime plus optional model research and filing libraries |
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
