# Deploy the MCP server without a dashboard

The canonical server exposes 66 tools through stdio or authenticated Streamable
HTTP. Financials, supported filing imports, Thesis Watch, screening, valuation and
guidance run without a model SDK, a dashboard or the optional Codex agent service.
Your MCP client supplies its own model. HTTP clients must support bearer headers;
this server does not provide OAuth.

## Choose where it runs

| Setup | What it supports | Storage and cost |
| --- | --- | --- |
| Local stdio | A desktop or CLI client starts the MCP process | No hosting charge; private local SQLite; use the [client guide](clients/mcp-clients.md#local-stdio) |
| Existing Linux machine or VPS | Continuous authenticated HTTP and optional filing worker | Persistent local disk; software is free, hosting and model usage may cost |
| Render Free | Disposable market-tool or protocol demonstration | Sleeps when idle; local research data is lost on restart/redeploy; no persistent disk |
| Render with a persistent disk | Saved facts, theses and filing originals through HTTP | Paid hosting/storage; one service instance; configure the database under the disk mount |

Do not treat a free ephemeral service as a durable research installation. Setting
`DATABASE_URL` does not move research SQLite into PostgreSQL: PostgreSQL currently
serves the separate alert/telemetry features. See Render's current
[free-service limits](https://render.com/docs/free) and
[persistent-disk documentation](https://render.com/docs/disks).

## Install on a Linux host

Use Python 3.12 and Git, with the checkout at `~/quant-brain-mcp`. These commands
run as a dedicated, unprivileged account. Select a reviewed release before
installing; the commands below initially clone the default branch.

```bash
git clone https://github.com/paarths-collab/quant-brain-mcp.git "$HOME/quant-brain-mcp"
cd "$HOME/quant-brain-mcp"
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip install --require-hashes -r requirements_filing.lock
.venv/bin/python scripts/setup_research_desk.py --directory "$HOME/.local/share/quant-brain"
```

The setup creates mode-0600 private configuration and a random client token without
printing it. It preserves existing credentials. The database and retained filing
bytes live in `~/.local/share/quant-brain/research.sqlite3`, outside the checkout.
Use the same OS account for setup, the server and its filing worker.

For live SEC discovery, each operator can optionally run:

```bash
.venv/bin/python scripts/setup_research_desk.py --directory "$HOME/.local/share/quant-brain" --configure-sec
```

That prompts for this installation's contact email, saved privately and sent with
SEC requests. An API key is not required. Correct identification does not resolve
an upstream IP restriction. Automated NSE/BSE fetching remains off; permitted
uploads work without enabling it.

Test a foreground HTTP process before installing supervision:

```bash
source "$HOME/.local/share/quant-brain/research-desk.env"
if test -f "$HOME/.local/share/quant-brain/research-sec.env"; then
  source "$HOME/.local/share/quant-brain/research-sec.env"
fi
export QUANT_RESEARCH_ENABLED=0
.venv/bin/python -m uvicorn render_app:app --host 127.0.0.1 --port 8000 --workers 1
```

This starts only the MCP server. It does not start the optional internal agent
service, a dashboard or a filing scheduler. Stop the foreground process before
starting the supervised service on the same port.

## Keep the HTTP service running

The [MCP systemd user unit](../deploy/selfhost/mcp.service) assumes the checkout
and state paths above. Inspect it and adjust both paths and its port when needed.
It sources the generated private shell files, which contain `export` statements;
those files are not systemd `EnvironmentFile` files.

```bash
mkdir -p "$HOME/.config/systemd/user"
cp deploy/selfhost/mcp.service "$HOME/.config/systemd/user/quant-brain-mcp.service"
systemctl --user daemon-reload
systemctl --user enable --now quant-brain-mcp.service
systemctl --user status quant-brain-mcp.service
journalctl --user -u quant-brain-mcp.service --since '10 minutes ago'
```

For startup after a reboot without an interactive login, an administrator must
enable lingering for this service account with `loginctl enable-linger ACCOUNT`.
The template targets Linux/systemd and depends on the host's user-service and
namespace support. Its commands and MCP entry point are checked separately; a
live systemd installation must still be verified on the destination host.

For public access, point a domain at the host and terminate HTTPS with a reverse
proxy. For example, a Caddy site can forward to the loopback MCP port:

```caddyfile
mcp.example.com {
    reverse_proxy 127.0.0.1:8000
}
```

Replace the example domain and provision TLS. For systemd, persist the allowed
hostname in a service override; exporting it in an interactive shell does not
configure a restarted user service:

```bash
systemctl --user edit quant-brain-mcp.service
```

Add this override, using your real hostname:

```ini
[Service]
Environment="MCP_ALLOWED_HOSTS=mcp.example.com"
```

Then apply it:

```bash
systemctl --user daemon-reload
systemctl --user restart quant-brain-mcp.service
```

Keep port 8000 private. Preserve the Authorization header and support streaming
responses. A hosted MCP client connects to `https://mcp.example.com/mcp`; a cloud
client cannot reach your computer's localhost. Keep the same stable owner ID when
rotating its bearer token so existing research remains accessible.

## Render

The existing [render.yaml](../render.yaml) runs the MCP web service, installs
filing dependencies, checks PNG rendering at build time, and disables native PDF
processing on its small free instance. It does not enable saved research, provision
its persistent disk, or run the optional agent/filing workers.

When creating a web service from this repository, use Python 3.12 and the
Blueprint's build command, health check `/health`, and start command:

```bash
uvicorn render_app:app --host 0.0.0.0 --port "$PORT"
```

Render requires the public service to bind to `0.0.0.0` and its supplied `PORT`;
see the official [web-service instructions](https://render.com/docs/web-services).
Set `MCP_API_KEYS` as a secret JSON mapping from owner ID to SHA-256 token digest.
Generate it using local setup above and copy the value through a private secret
manager; give only the raw `QUANT_CLIENT_TOKEN` to its intended client. Leave
optional `DATABASE_URL` and `METRICS_TOKEN` unset unless configuring those features.

For durable financial research, attach a persistent disk to a compatible paid
service, then set these environment variables:

```text
QUANT_THESIS_ENABLED=1
QUANT_RESEARCH_ENABLED=0
QUANT_RESEARCH_DB=/var/data/quant-brain/research.sqlite3
QUANT_EXCHANGE_FETCH_ENABLED=0
QUANT_TELEMETRY_ENABLED=0
```

The example assumes the disk mounts at `/var/data`; choose the database path under
your actual mount. Keep one Uvicorn worker and one service instance for this SQLite
installation. Render disks cannot be shared with a separate background-worker
service. Use the persistent Linux-host setup if you need the provided filing
worker to share this local database. Free Render cannot preserve this database.

PDF repair/OCR needs additional libraries and an OCR engine; consult
[PDF processing](document-processing.md). Enable native PDF handling only after
provisioning suitable resources and verifying a supported document on that host.

## Verify after deployment

From a configured client machine, load its private token into
`QUANT_CLIENT_TOKEN` without placing it in a URL or command history. Run:

```bash
curl --fail --show-error https://mcp.example.com/health
python smoke_test.py --live --url https://mcp.example.com/mcp --ticker AAPL
python smoke_test.py --live --url https://mcp.example.com/mcp --ticker TCS.NS
```

The smoke checks use the actual MCP protocol and live market providers. They
exercise tool discovery, quotes, company profiles, indicators, the SMA backtest
and historical risk calculations. A provider failure remains a failed check.
Chart image export is checked separately with `python smoke_test.py` on a host
where Chrome/Chromium is available; install it with `kaleido_get_chrome` if needed.

Before relying on saved research, also verify:

1. Missing and wrong tokens receive HTTP 401. A valid client discovers 66 tools.
2. `get_system_status` reports a readable database and the expected source flags;
   a green public `/health` alone proves only process liveness.
3. Import a permitted supported filing and inspect its currency, period, source
   locations and `get_filing_original` hash. Check the same records after a restart.
4. A second owner cannot read the first owner's facts, theses or watches.
5. Create, verify and restore a backup to a fresh path using the
   [backup procedure](selfhost-operations.md#backup-and-restore).

Watches only run periodically after a separate worker is installed. Follow the
[worker guide](../deploy/selfhost/README.md), with its database and owner matching
the client. Public-source restrictions, unsupported filing layouts and model-client
compatibility need separate checks on the destination installation.

For updates, back up state, wait for active work, install dependencies for the
reviewed new revision and restart the service. Repeat the checks above. A Git
rollback does not restore the research database. The separate
[Codex-agent VPS installer](vps-deployment.md) is for operators who explicitly want
that optional runtime; it is not required for this MCP-only deployment.
