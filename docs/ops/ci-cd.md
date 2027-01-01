# CI and build artifacts

The [GitHub Actions workflow](../../.github/workflows/ci.yml) checks pushes,
pull requests and manual runs using Python 3.12. Actions are pinned to verified
commit SHAs; action upgrades should be reviewed alongside the workflow changes.

## Checks

| Job | Coverage |
| --- | --- |
| Repository | Local documentation links, dependency-profile includes and Python syntax |
| Workbench | The deterministic desk suite and synthetic demonstrations on Linux and Windows |
| Backend, database and package | Full Python suite, disposable PostgreSQL, native PDF/OCR dependencies, built-wheel MCP checks and actual chart image export |
| Artifact upload (private repositories only) | The exact tested wheel/source archive and verified revision/checksum manifest after all required jobs pass on `main`; skipped in this public repository |

A failed check prevents delivery. Concurrent superseded runs are cancelled, jobs
have time limits, and checkout credentials are not retained in the working tree.
Workflow permissions are limited to reading repository contents. No model-service
or live-market credentials are needed for the normal pipeline. Retained real
filings and live-provider checks remain explicitly opt-in.

The backend waits for the repository and both workbench jobs, installs the hashed
model-free workbench/PDF profiles and builds one wheel and one source archive. It
installs that wheel and verifies it from a temporary directory outside the source
checkout. The verifier checks the installed version, rejects editable source
imports and installed model SDK/CLI distributions, and compares the full stdio and
HTTP tool lists with the packaged `tool-catalog.json` contract. Synthetic facts
exercise record/read/exact-decimal calculation, owner isolation (including
same-ID records), missing/invalid authentication, missing-key HTTP rejection and
read-only mutation refusal. These are protocol checks, not actual client or
live-provider verification.

The final source archive must contain the instructions, catalogue and dependency
profiles. CI builds it offline with the preinstalled build backend, installs the
result into a temporary target without fetching dependencies, and runs the same
installed-package checks against that target. Archive checks reject unsafe links,
development-only content and credential/state files. The full backend suite and
actual chart export must also pass. Before uploading, CI rechecks both archive
hashes, package/version/Python metadata, revision, checksum file and the exact
contents of `dist/`.

## Delivery scope

This repository is public, so CI builds and verifies the archives but skips the
upload. In a private copy, after successful checks on `main`, the final backend step
uploads an artifact named `quant-brain-COMMIT_SHA` to the workflow run, retained for
14 days. Pull-request runs never upload. The upload uses the same `dist/` files
that were installed and checked; no separate delivery build occurs. It contains:

- A Python wheel and source archive.
- `build-info.json` identifying the source revision and artifact hashes.
- `SHA256SUMS` for the wheel and source archive.

Artifacts follow repository access controls. CI does not create a public
GitHub release, publish to PyPI, or restart a live server. A deployment destination,
its authentication and its environment-specific acceptance checks must be
configured separately before enabling automatic deployment. The
`Private :: Do Not Upload` classifier remains in `pyproject.toml` to prevent an
accidental PyPI upload.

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
then run:

```bash
python -m pip install --no-deps --force-reinstall dist/*.whl
python scripts/dev/verify_distribution.py --installed --source-install --expected-revision "$(git rev-parse HEAD)" dist/*.whl dist/*.tar.gz
```

Use a clean environment with the hashed runtime profiles and development tools.
The verifier rejects installed model SDK/CLI packages as well as editable source
imports. `--source-install` builds the final source archive offline using that
environment's build backend, installs it into a temporary target, and runs the
same protocol checks there. The manifest is verified again after these checks.
The revision argument must identify the checkout used to build the files; it does
not establish that uncommitted local edits are a committed release.

For the full local backend checks, provide a disposable PostgreSQL database via
`TEST_DATABASE_URL`, install Tesseract, and run the chart smoke test on a host
with Chrome/Chromium. Passing tests without those prerequisites does not validate
those integrations.
