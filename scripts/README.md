# Development and operations commands

Install the Python 3.12 application and its selected requirements profile first.
Run these commands from the repository root using that environment.

| Directory | Purpose |
| --- | --- |
| `ops/` | Private setup, filing ingestion, evidence export, backups and host maintenance |
| `demos/` | Clearly labelled synthetic workflows for development and verification |
| `dev/` | Repository and distribution checks, builds, evaluation and license inventory |

The installed `quant-brain-filing-worker` command runs the recurring filing worker.
The installed `quant-brain-migrate --database PATH --backup NEWARCHIVE` command
performs the explicit backed-up model-free migration after all old writers stop;
see the [upgrade boundary](../docs/ops/research-runtime.md#upgrade-an-old-agent-installation-explicitly).
Historical reads never run it automatically.

The first-install `ops/setup-personal-vps.sh` writes one HTTP unit without enabling
or starting it. `ops/update-personal-vps.sh` updates an already migrated single
HTTP installation; it refuses the retired internal runtime. Neither script signs
in to a model or deploys changes merely by being present in this repository.

Other command arguments and source permissions are documented in the private
[documentation index](../docs/README.md). Reusable application code belongs under
`src/quant_brain`; the application must not depend on this scripts directory.
