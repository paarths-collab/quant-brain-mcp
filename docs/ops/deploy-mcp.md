# Deploy the MCP server without a dashboard

Install the selected requirements profile, then install the application with
`python -m pip install --no-deps -e .` before using the commands below. See the
[installation and migration guide](../repository-layout.md#install-and-run).

The canonical server exposes its approved tool catalog through stdio or
authenticated Streamable HTTP. Financials, supported filing imports, Thesis Watch, screening, valuation and
guidance run without a model SDK or a dashboard.
Your MCP client supplies its own model. HTTP clients must support bearer headers;
this server does not provide OAuth.

## Choose where it runs

| Setup | What it supports | Storage and cost |
| --- | --- | --- |
| Local stdio | A desktop or CLI client starts the MCP process | No hosting charge; private local SQLite; use the [client guide](../clients/mcp-clients.md#local-stdio) |
| [Docker Compose](container-deployment.md#docker-compose-on-your-computer-or-a-server) | Containerized HTTP on your computer or server | Named volume for research |
| [Railway](container-deployment.md#railway-with-a-persistent-volume) | Managed HTTPS endpoint | Attach a persistent volume |
| [Fly.io](container-deployment.md#flyio) | A single hosted Machine with HTTPS | A Fly Volume in the same region |
| [AWS Lightsail](container-deployment.md#aws-lightsail) | Docker Compose on an AWS virtual machine you administer | Named volume on the instance disk |
| Existing Linux machine or VPS | Continuous authenticated HTTP and optional filing worker | Persistent local disk; hosting resources and source permissions required |

Do not treat a free ephemeral service as a durable research installation. Setting
`DATABASE_URL` does not move research SQLite into PostgreSQL: PostgreSQL currently
serves the separate alert/telemetry features. Use durable storage and one HTTP worker per research database.

## Install on a Linux host

Use Python 3.12 and Git, with the checkout at `~/quant-brain-mcp`. These commands
run as a dedicated, unprivileged account. Select a reviewed release before
installing; the commands below initially clone the default branch.

```bash
git clone https://github.com/paarths-collab/quant-brain-mcp.git "$HOME/quant-brain-mcp"
cd "$HOME/quant-brain-mcp"
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements/base.txt
.venv/bin/python -m pip install --require-hashes -r requirements/filing.lock
.venv/bin/python -m pip install --no-deps .
.venv/bin/python scripts/ops/setup_research_desk.py --directory "$HOME/.local/share/quant-brain"
```

The setup creates mode-0600 private configuration and a random client token without
printing it. It preserves existing credentials. The database and retained filing
bytes live in `~/.local/share/quant-brain/research.sqlite3`, outside the checkout.
Use the same OS account for setup, the server and its filing worker.

For live SEC discovery, each operator can optionally run:

```bash
.venv/bin/python scripts/ops/setup_research_desk.py --directory "$HOME/.local/share/quant-brain" --configure-sec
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
.venv/bin/python -m uvicorn quant_brain.mcp.http:app --host 127.0.0.1 --port 8000 --workers 1
```

This starts one model-free MCP process. Fact/thesis operations are enabled by
default unless `QUANT_THESIS_ENABLED=0`. A filing scheduler is installed separately. Stop the foreground process before
starting the supervised service on the same port.

## Keep the HTTP service running

The [MCP systemd user unit](../../deploy/selfhost/mcp.service) assumes the checkout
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

## Verify after deployment

From a configured client machine, load its private token into
`QUANT_CLIENT_TOKEN` without placing it in a URL or command history. Run:

```bash
curl --fail --show-error https://mcp.example.com/health
python scripts/dev/smoke_test.py --live --url https://mcp.example.com/mcp --ticker AAPL
python scripts/dev/smoke_test.py --live --url https://mcp.example.com/mcp --ticker TCS.NS
```

The smoke checks use the actual MCP protocol and live market providers. They
exercise tool discovery, quotes, company profiles, indicators, the SMA backtest
and historical risk calculations. A provider failure remains a failed check.
Chart image export is checked separately with `python scripts/dev/smoke_test.py` on a host
where Chrome/Chromium is available; install it with `kaleido_get_chrome` if needed.

Before relying on saved research, also verify:

1. Missing and wrong tokens receive HTTP 401. A valid client discovers the exact
   approved names in the installed `quant_brain/resources/tool-catalog.json`.
2. `get_system_status` reports a readable database and the expected source flags;
   a green public `/health` alone proves only process liveness.
3. Import a permitted supported filing and inspect its currency, period, source
   locations and `get_filing_original` hash. Check the same records after a restart.
4. A second owner cannot read the first owner's facts, theses or watches.
5. Create, verify and restore a backup to a fresh path using the
   [backup procedure](selfhost-operations.md#backup-and-restore).

Watches only run periodically after a separate worker is installed. Follow the
[worker guide](../../deploy/selfhost/README.md), with its database and owner matching
the client. Public-source restrictions, unsupported filing layouts and model-client
compatibility need separate checks on the destination installation.

For updates, back up state, pause writers, install dependencies and the package
for a reviewed revision, then restart HTTP and repeat these checks. Existing
agent installations must first complete the explicit
[model-free migration](research-runtime.md#upgrade-an-old-agent-installation-explicitly).
Historical status/report reads never migrate or resume old jobs. A Git rollback
does not restore the database. The optional [Ubuntu VPS installer](vps-deployment.md)
creates the same single HTTP service for a first installation; it is an alternative
to the user-unit instructions above.
