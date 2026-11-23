# Container deployment options

These options run the Python 3.12 research profile, serve authenticated MCP at
`/mcp`, and keep SQLite in `/data/research.sqlite3`. Use one service instance
per volume. The image runs the HTTP service. The optional filing scheduler,
Yahoo market data, chart browser and native OCR require separate setup.

## Docker Compose on your computer or a server

From the repository root, generate the local credentials once, then load them
in the shell that launches Compose. The setup script preserves existing keys.

```sh
python3 scripts/ops/setup_research_desk.py --directory "$HOME/.local/share/quant-brain"
. "$HOME/.local/share/quant-brain/research-desk.env"
docker compose up --build --wait
curl -fsS http://127.0.0.1:8000/health
```

Connect the MCP client to `http://127.0.0.1:8000/mcp` with the bearer token
from `QUANT_CLIENT_TOKEN`. Compose passes the digest map to the server. The
named volume survives container replacement and ordinary `docker compose down`.
For remote HTTPS clients, configure a reverse proxy and set `MCP_ALLOWED_HOSTS`
to its public hostname before starting Compose. [Reverse proxy and client checks](deploy-mcp.md)

## Railway with a persistent volume

1. Create a service from the repository and branch containing the root Dockerfile.
   Railway detects it automatically. Use the image's default start command.
2. Attach a volume at `/data` and use one replica. Railway mounts its volumes
   as root. For this image, Railway documents the service variable
   `RAILWAY_RUN_UID=0` to grant volume access. This runs the hosted process as
   root inside its container. [Railway volume permissions](https://docs.railway.com/volumes)
3. In private service variables, set `MCP_API_KEYS` to the **JSON value** of the
   digest map created by the setup command above. Keep the raw bearer token in
   the client. Generate a public HTTPS domain and set `MCP_ALLOWED_HOSTS` to
   its hostname. Include `healthcheck.railway.app` for Railway probes.
4. Set the health check path to `/health`. The entry point reads Railway's
   injected `PORT`. Deploy, then connect the client to `https://YOUR-HOST/mcp`.
   [Dockerfile builds](https://docs.railway.com/builds/dockerfiles) · [Health checks](https://docs.railway.com/deployments/healthchecks)

## Fly.io

1. From the repository root, run `fly launch --no-deploy` and select the app
   name and region. Use the root Dockerfile. In the generated `fly.toml`, set
   `http_service.internal_port = 8000` and `http_service.force_https = true`.
2. Create a volume with `fly volumes create research --region YOUR_REGION`.
   Add a `[mounts]` section with `source = "research"` and
   `destination = "/data"`. Set `MCP_ALLOWED_HOSTS` under `[env]` to the app's
   public hostname, such as `YOUR-APP.fly.dev`.
3. Load the private digest map using the local setup commands above, then run
   `fly secrets set --stage MCP_API_KEYS="$MCP_API_KEYS"` and
   `fly deploy --ha=false` to start one Machine. On the first deployment,
   use `fly ssh console -u root -C "chown 10001:10001 /data"` to grant the
   image's service account access to the mounted volume.
4. Run the checks below against `https://YOUR-APP.fly.dev/mcp`.
   [Fly app configuration](https://docs.fly.io/reference/configuration) · [Fly Volumes](https://docs.fly.io/volumes/volume-manage)

## AWS Lightsail

1. Create an Ubuntu instance, attach a static IP and point your domain's DNS
   record at that address. Install Docker Engine and its Compose plugin on the
   instance. [Docker installation for Ubuntu](https://docs.docker.com/engine/install/ubuntu/)
2. In the Lightsail firewall, allow TCP 80 and 443 for the HTTPS proxy and
   restrict SSH to your administrator IP. Apply the rules to each enabled IP
   family. Port 8000 stays bound to loopback in the supplied Compose file.
   [Lightsail firewall](https://docs.aws.amazon.com/lightsail/latest/userguide/understanding-firewall-and-port-mappings-in-amazon-lightsail.html)
3. Check out the source on the instance. Set `MCP_ALLOWED_HOSTS` to your
   domain with `export MCP_ALLOWED_HOSTS=YOUR-HOST`. Follow the Docker Compose
   steps above, then install Caddy and use the [reverse proxy example](deploy-mcp.md#keep-the-http-service-running).
4. Connect to `https://YOUR-HOST/mcp` and run the checks below. The named
   Docker volume lives on the instance disk. Back up research before replacing
   the instance.

## Verify the installation

Check that `GET /health` succeeds and an unauthenticated `POST /mcp` returns
401. In a bearer-capable client, connect, list tools, create a test research
record and save its ID. Restart the service, reconnect as the same owner and
read that ID. This checks both MCP authentication and volume persistence.
