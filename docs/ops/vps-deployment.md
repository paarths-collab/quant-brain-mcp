# Model-free research on a VPS

Run one authenticated HTTP process with persistent SQLite. Your MCP client supplies
its assistant; the server needs no model account or internal tool service. For
manual deployment or a systemd user unit, follow the
[HTTP guide](deploy-mcp.md). The [Ubuntu first installer](../../scripts/ops/setup-personal-vps.sh)
is an alternative for a new dedicated application identity on Ubuntu 24.04.
Existing agent installations must first cross the explicit
[legacy upgrade boundary](research-runtime.md#upgrade-an-old-agent-installation-explicitly).

## Topology

```mermaid
flowchart LR
    Client["MCP client"] -->|"HTTPS and bearer token"| Proxy["HTTPS proxy"]
    Proxy --> HTTP["HTTP MCP on loopback 8000"]
    HTTP --> SQLite[("Persistent private SQLite")]
    HTTP --> Providers["Permitted data sources"]
    Worker["Optional filing worker"] --> SQLite
    HTTP -. "alerts and telemetry" .-> PG[("Optional PostgreSQL")]
```

Only HTTP belongs behind ingress. Keep port 8000 on loopback, preserve the
Authorization header and support streaming. Public `/health` reports liveness;
it does not establish authentication, data availability or database health.

## First installation

Inspect a copy of `scripts/ops/setup-personal-vps.sh` from a reviewed revision,
then run it as root on the destination Ubuntu 24.04 host:

```sh
bash setup-personal-vps.sh
```

The installer refuses an existing `quant` user/home, an installed HTTP or retired
internal service, or occupied port 8000. It creates `/home/quant/quant-brain-mcp`,
installs the model-free `requirements/research.txt` compatibility profile and the
application package, and writes **one** system unit, `quant-brain.service`. It
neither enables nor starts the service. It does not upgrade the OS or configure
DNS, firewall rules, reverse proxies or public ingress. If installation fails,
inspect the partial installation before retrying; it will not overwrite an
existing identity. It clones the default branch, so record and review the actual
checkout SHA before starting it.

Private configuration is `/home/quant/.config/quant-brain/runtime.env`. The
installer creates a client token, its stable-owner digest map, a separate metrics
token, and `client.env`/`client-token` files with private permissions. It prints no
secrets. SQLite defaults to
`/home/quant/.local/share/quant-brain/research.sqlite3`. Preserve those paths and
owner IDs during upgrades. No Codex profile, model credential or internal token
is generated. See [configuration](deployment.md#configuration).

Use Python 3.12. Chart export additionally needs Chrome/Chromium; durable alerts
and optional telemetry need PostgreSQL. Native PDF repair/OCR and recurring filing
polling have their own requirements. Review resource use on the destination;
there is no measured VPS capacity guarantee. No live installation or deployment
has been performed by this documentation update.

## Review and start

As the `quant` account, inspect private configuration and test the foreground
process before enabling supervision:

```sh
source /home/quant/.config/quant-brain/runtime.env
/home/quant/quant-brain-mcp/.venv/bin/python -m uvicorn quant_brain.mcp.http:app --host 127.0.0.1 --port 8000 --workers 1
```

Fact/thesis operations are enabled unless `QUANT_THESIS_ENABLED=0`. No model
login or account check is needed. Use an authenticated client to verify discovery,
a deterministic operation and owner isolation. Stop the foreground process, then
as root explicitly enable the reviewed unit:

```sh
systemctl enable --now quant-brain.service
systemctl status quant-brain.service
journalctl -u quant-brain.service --since '10 minutes ago'
```

Configure HTTPS with your existing reverse proxy, a real hostname and matching
`MCP_ALLOWED_HOSTS`; see the [HTTP deployment guide](deploy-mcp.md#keep-the-http-service-running).
A hosted client cannot reach the VPS through the client's own `127.0.0.1` address.
Back up state and verify restoration before relying on saved research. Filing
watches do not run on a schedule until a separate
[filing worker](../../deploy/selfhost/README.md#optional-filing-worker) is configured.

## Reviewed updates

Only use `scripts/ops/update-personal-vps.sh` after the model-free installation or
manual legacy upgrade is complete. Run a reviewed copy as root with a full commit
SHA reachable on `origin/main`:

```sh
bash update-personal-vps.sh FULL_REVIEWED_COMMIT_SHA
```

The updater requires the expected clean `main` checkout and origin, a running
single HTTP service, a model-free installed environment and migrated historical
jobs. It rejects installed internal services and obsolete unit paths before
stopping services. It reads legacy state without recovery or mutation, and tells
the operator to perform the explicit backed-up migration when needed.

It prepares a separate, fixed-path environment and runs package checks/tests
before stopping HTTP, advances the checkout only by fast-forward, switches the
environment and verifies authenticated discovery against the installed approved
tool catalog. It does not update unit files, run model login, start an internal
service, change private configuration or migrate the database. Pause filing work
and finish in-flight requests first. A failed preparation leaves services running;
a failed switch attempts to restore the previous code/environment and restart
HTTP, while preserving intervening local edits.

Recovery records and previous environments remain under
`/home/quant/.local/share/quant-brain/releases` and `venvs`. Review service health
and representative deterministic calls after updating. The updater's orchestration
is tested with synthetic host services, not a live VPS. Its code rollback does
not restore SQLite; use the [explicit recovery procedure](research-runtime.md#rollback)
if data restoration is required.
