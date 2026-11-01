# Disposable hosted MCP test

This optional test runs the authenticated HTTP MCP and a separate SearXNG
process on one small instance. It does not replace the local-first setup or
provide production persistence. The public service is MCP only; the trusted
single-user Streamlit workbench is not exposed remotely.

## Build and run

- Build: `python scripts/ops/build_hosted_test.py`
- Start: `python scripts/ops/run_hosted_test.py`
- Python: 3.12 (the application supports 3.12 only).
- Public bind: `HOST=0.0.0.0`; the platform supplies `PORT`.
- Authentication: `MCP_API_KEYS` must contain owner-to-SHA256 bearer-token mappings.
  Raw random tokens belong in the client's private secret storage, never Git/logs.
- Set `MCP_ALLOWED_HOSTS` to the exact deployed hostname and
  `MCP_ALLOWED_ORIGINS` to its HTTPS origin.
- Web access uses `QUANT_WEB_ENABLED=1` and a search process at
  `QUANT_SEARXNG_URL=http://127.0.0.1:8888`. Search is never publicly bound.
- Yahoo and direct exchange downloads remain independently opt-in; this test
  defaults them off and does not bypass SEC identification requirements.

Research state is placed in a fresh private temporary directory on each startup.
Do not upload personal research or rely on saved runs surviving a restart.
The small-instance test does not establish chart/PDF-heavy/concurrent workload
capacity. Use only bounded public-source requests and labelled synthetic facts.

SearXNG is fetched at commit
`ffa88e3ba3ade64185d5754c839cdf5a80708c4a`, matching the pinned local image's
source revision. It runs in its own virtual environment with a separate hashed
`search.lock`. These dependencies do not enter the normal Python runtime profile.
The upstream AGPL-3.0-or-later source/license remain present in that checkout;
this test does not relicense or bundle SearXNG into the MCP package.

## Verification

Run the checker from an authorized private client:

```sh
python scripts/dev/check_hosted_test.py --url https://YOUR-TEST-HOST \
  --secrets-file /path/to/private-client-secrets.json --output /path/to/private-check.json
```

The secret file maps `render-tester` and `render-other` to different random bearer
tokens. It must stay outside Git. The checker exercises anonymous/invalid refusal,
health, catalog, live original-source retrieval, separate synthetic arithmetic,
evidence/calculation inspectors and owner isolation. It does not certify actual
financial statement extraction, source completeness or durable storage.
