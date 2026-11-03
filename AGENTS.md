# Quant Brain development guidance

Quant Brain is a Python 3.12 MCP research service. Use `docs/README.md` and
`docs/repository-layout.md` for the supported workflows and package layout.
Keep this file focused on the project; personal editor configuration and generic
AI skills belong outside the repository.

## Structure and interfaces

- Application code belongs under `src/quant_brain`; application modules must not
  import repository-only scripts or tests.
- MCP tool names, schemas and response conventions are described in
  `docs/product/tools.md`. Preserve compatibility unless an interface change is
  explicitly requested. Update transport and protocol checks with such changes.
- Put operator commands in `scripts/ops`, synthetic demonstrations in
  `scripts/demos`, development checks in `scripts/dev`, and tests in `tests`.
- Keep source configuration templates in `config` and provider-independent
  service templates in `deploy`. `render.yaml` is the one supported hosted
  Blueprint; do not add other hosting-provider files.

## Financial correctness and security

Preserve evidence references, dates, currencies, units, scales and accounting
bases. Missing values remain unavailable. Never replace failed provider data
with synthetic prices, infer an exchange rate, or describe historical results as
predictions. Label every synthetic example. Quant Brain does not submit orders.

Preserve authenticated owner isolation, read-only controls, request limits and
bounded document processing. Keep credentials, private research state, retained
source documents, recordings and personal paths out of Git and build artifacts.
Use synthetic or explicitly redistributable fixtures for tests.

## Installation and verification

Install the selected runtime profile and the development tools, then install
this package for development:

```bash
python -m pip install --require-hashes -r requirements/research.txt
python -m pip install -r requirements/dev.txt
# Optional workbench/native OCR profiles:
# python -m pip install --require-hashes -r requirements/desk.lock -r requirements/pdf.lock
python -m pip install --no-deps -e .
python scripts/dev/check_repository.py
python -m pytest -q
```

The `research.txt` profile is model-free base plus optional PDF extraction,
without a model SDK/CLI or login. For a lightweight workbench environment, use
`requirements/desk.lock` instead of that compatibility profile. Basic MCP and
fact/thesis operations use `requirements/base.txt`; PDF extraction is optional.
The chart smoke check requires a local Chrome/Chromium installation; native OCR needs Tesseract. Tests using real market data, retained
filings or PostgreSQL are explicitly opt-in. Never disguise skipped checks as
validated integrations.

When changing packaging, build and verify the actual distribution, including
an installed-package check outside the source checkout. Update CI, client
commands, operations templates and documentation when moving entry points.

## Dependencies, licensing and publication

Keep dependency changes deliberate and preserve lock hashes. Review the actual
upstream terms and bundled notices; see `legal/README.md`. The project is MIT;
dependency and market-data permissions remain separate.

The repository stays private during open-source preparation. A successful CI run
may deliver private build artifacts; it does not authorize making the repository
public, publishing packages, or changing live services. Follow the user's current
Git identity and publishing-account instructions for every authorized remote write.
