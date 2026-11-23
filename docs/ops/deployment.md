# Deployment and release checks

Quant Brain supports local stdio and authenticated Streamable HTTP. Retrieval,
calculations and stored research run without an embedded model or model account.
The caller's assistant interprets results. HTTP uses operator-provisioned bearer
tokens; the server does not provide OAuth or account signup.

## Choose a deployment mode

For container hosting, use [Docker Compose, Railway, Fly.io, or AWS Lightsail](container-deployment.md).
Use the [HTTP deployment guide](deploy-mcp.md) for a Linux service or the
[VPS guide](vps-deployment.md) for the optional Ubuntu first installer. Local
stdio uses `quant-brain-stdio`; see [client configuration](../clients/mcp-clients.md).
Quant Brain is self-hosted: run it on your own machine or server. The
recommended clients are Claude Code and Codex over local stdio, because research
needs an agent that opens and reads filings over many steps; chat apps tend to
answer from search snippets instead. To keep rule sets, drafts and workflows in
PostgreSQL rather than the local file, set `QUANT_RULES_DATABASE_URL`.
All use the same deterministic application. A dashboard is optional. Recurring
filing polling requires a separately configured `quant-brain-filing-worker`.
Existing agent deployments require the explicit
[stopped-service migration](research-runtime.md#upgrade-an-old-agent-installation-explicitly),
not a Git pull and restart.

Use persistent private SQLite for facts, filings, theses and historical reports.
PostgreSQL serves separate durable alerts and optional telemetry; `DATABASE_URL`
does not move SQLite state there. Start with one HTTP worker and one optional
filing worker per database. No internal MCP service or model worker is supported.

## Configuration

Use Python 3.12 and install a selected [dependency profile](../../requirements/README.md)
followed by `python -m pip install --no-deps .`. The complete environment reference
is [config/.env.example](../../config/.env.example); it has no working secrets and
is not loaded automatically. Keep actual configuration outside the checkout.

- `MCP_API_KEYS`: JSON mapping stable owner IDs to lowercase SHA-256 digests of
  securely generated random bearer tokens. Give each raw token only to its
  intended client. Preserve owner IDs when rotating tokens so saved records stay
  accessible. Restart HTTP after changing the digest map.
- `QUANT_RESEARCH_DB`: persistent SQLite location; default
  `~/.local/share/quant-brain/research.sqlite3`. Protect the database and retained
  filing bytes as private data.
- `QUANT_THESIS_ENABLED`: enabled by default; `0` disables fact/thesis operations.
- `DATABASE_URL`: PostgreSQL URL for durable alerts/telemetry. Use a dedicated
  role and TLS for remote databases. Existing ownerless alerts require verified
  operator assignment before they are accessible.
- `METRICS_TOKEN`: a separate random credential for metrics access.
- `MCP_ALLOWED_ORIGINS`: exact browser origins, comma-separated. Browser-origin
  requests are rejected by default; native clients without an Origin are supported.
- `MCP_ALLOWED_HOSTS`: permitted public hostname when using a reverse proxy.
- `HOST`, `PORT`: local bind settings. Terminate TLS at ingress and keep plaintext
  HTTP private.

Start the reviewed package with:

```sh
python -m uvicorn quant_brain.mcp.http:app --host 127.0.0.1 --port 8000 --workers 1
```

`quant-brain` and `python -m quant_brain.mcp.http` start the same protected
application. Missing API-key configuration returns HTTP 503 on `/mcp`;
missing/invalid credentials return HTTP 401. `/health` is public liveness only.

The authenticated HTTP boundary and owner isolation apply to every supported
tool. Read-only mode restricts persistence separately from authentication. Each
process bounds request concurrency, request size and per-owner rate; configure
shared ingress controls if scaling beyond one process. Source permissions,
provider availability and calculation duration need independent verification.
`QUANT_RESEARCH_ENABLED` and retired model/internal settings cannot restore
embedded execution. Historical report/status reads do not migrate or recover
jobs; see [runtime compatibility](research-runtime.md).

## Verification

Run the relevant regression suite and installed-package checks. Verify missing
and wrong credentials, exact discovery against the packaged approved catalog,
deterministic calls, read-only behavior, and isolation between two owners. Test
representative permitted source requests and inspect source dates, units and
provenance; an unavailable provider remains a failed check.

Verify saved facts, theses, filings and historical reports after a restart.
Configure and test PostgreSQL ownership/durability separately if used. Provision
Chrome for chart export and run the chart smoke check if advertising that feature.
Test filing worker configuration and polling separately; configuring a watch does
not start a scheduler. A successful local test is not a live-client, live-systemd,
load or investment-accuracy certification.

## Operational checks

| Symptom | Check |
| --- | --- |
| HTTP 503 on `/mcp` | Valid `MCP_API_KEYS` must be configured |
| HTTP 401 | Client token must match its owner's configured digest |
| HTTP 429 | Reduce concurrent requests and retry with bounded backoff |
| Fact/thesis operations disabled | Inspect `QUANT_THESIS_ENABLED`; default is enabled |
| Historical job still queued/running | Stop writers and run the explicit backed-up migration; reads leave it unchanged |
| `start_research` retired | Use deterministic tool calls through the caller's assistant |
| Chart image unavailable | Provision Chrome/Chromium and run the chart smoke check |

Back up SQLite, retained source bytes, configuration and any PostgreSQL state.
Protect archives and set an operator retention policy; there is no report purge
workflow. See [backup/restore](selfhost-operations.md#backup-and-restore) and
[rollback limits](research-runtime.md#rollback). No live deployment is implied by
these instructions.
