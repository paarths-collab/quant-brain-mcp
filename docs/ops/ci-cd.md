# CI and private artifact delivery

The [GitHub Actions workflow](../../.github/workflows/ci.yml) checks pushes,
pull requests and manual runs using Python 3.12. Actions are pinned to verified
commit SHAs; action upgrades should be reviewed alongside the workflow changes.

## Checks

| Job | Coverage |
| --- | --- |
| Repository | Local documentation links, dependency-profile includes and Python syntax |
| Workbench | The deterministic desk suite and synthetic demonstrations on Linux and Windows |
| Backend, database and package | Full Python suite, disposable PostgreSQL, native PDF/OCR dependencies, built-wheel MCP checks and actual chart image export |
| Delivery | Wheel and source archives, revision manifest and SHA-256 checksums after all required jobs pass on `main` |

A failed check prevents delivery. Concurrent superseded runs are cancelled, jobs
have time limits, and checkout credentials are not retained in the working tree.
Workflow permissions are limited to reading repository contents. No model-service
or live-market credentials are needed for the normal pipeline. Retained real
filings and live-provider checks remain explicitly opt-in.

The backend installs the built wheel, then verifies it from a temporary directory
outside the source checkout. That check exercises package resources, HTTP health
and missing-key rejection, real stdio initialization, all 66 tools and worker
health. Archive checks reject development-only content and credential/state files.
The source archive includes the dependency profiles needed to install its runtime.

## Delivery scope

After successful checks on `main`, the delivery job uploads an artifact named
`quant-brain-COMMIT_SHA` to the workflow run, retained for 14 days. It contains:

- A Python wheel and source archive.
- `build-info.json` identifying the source revision and artifact hashes.
- `SHA256SUMS` for the wheel and source archive.

Artifacts follow repository access controls. This repository remains private
while the open-source release is prepared. Delivery does not create a public
GitHub release, publish to PyPI, or restart a live server. A deployment destination,
its authentication and its environment-specific acceptance checks must be
configured separately before enabling automatic deployment. The private-package
classifier remains in `pyproject.toml`.

## Run locally

Install the desired runtime profile and `requirements/dev.txt`, then run:

```bash
python scripts/dev/check_repository.py
python -m pytest -q
python scripts/dev/build_release.py --output dist
python scripts/dev/verify_distribution.py dist/*.whl dist/*.tar.gz
```

Build output must be empty to prevent mixing revisions. To exercise the installed
wheel, install it into an environment containing the selected runtime dependencies,
then run the verifier with `--installed`. It rejects imports from an editable
checkout; use a separate environment or install the wheel non-editably.

For the full local backend checks, provide a disposable PostgreSQL database via
`TEST_DATABASE_URL`, install Tesseract, and run the chart smoke test on a host
with Chrome/Chromium. Passing tests without those prerequisites does not validate
those integrations.
