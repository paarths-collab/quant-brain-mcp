# Development and operations commands

Install the Python 3.12 application and its selected requirements profile first.
Run these commands from the repository root using that environment.

| Directory | Purpose |
| --- | --- |
| `ops/` | Private setup, filing ingestion, evidence export, backups and host maintenance |
| `demos/` | Clearly labelled synthetic workflows for development and verification |
| `dev/` | Repository and distribution checks, builds, evaluation and license inventory |

The installed `quant-brain-filing-worker` command runs the recurring filing worker.
Other command arguments and source permissions are documented in the private
[documentation index](../docs/README.md). Reusable application code belongs under
`src/quant_brain`; the application must not depend on this scripts directory.
