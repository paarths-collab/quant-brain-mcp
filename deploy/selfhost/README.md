# MCP and filing worker services

For the model-free HTTP server, use [mcp.service](mcp.service)
with the [MCP-only deployment guide](../../docs/ops/deploy-mcp.md). The unit reads the
private exported files created by setup under `~/.local/share/quant-brain` and
runs one authenticated HTTP process on loopback port 8000. Fact/thesis operations are enabled unless `QUANT_THESIS_ENABLED=0`; no model
login or internal service is required. It does not start a filing worker. Adjust its checkout, state paths and port for the destination host.
No unit is installed automatically; destination systemd operation still needs
verification.

Existing agent installations must complete the explicit
[backed-up upgrade](../../docs/ops/research-runtime.md#upgrade-an-old-agent-installation-explicitly)
and remove their internal service before using this topology. Templates are
provider-independent; no live deployment is performed by copying this repository.

## Optional filing worker

The [filing worker unit](filing-worker.service) runs one worker per database. Copy the unit to
`~/.config/systemd/user/` only when ready to deploy; adjust its working directory
and Python path to the local installation. Create the referenced private (0600)
`worker.env` with `QUANT_RESEARCH_DB`, `QUANT_OWNER`, and a public-contact
`QUANT_SEC_USER_AGENT`. Do not commit that file. Review the unit and environment
before enabling it with systemd. The worker stores owner-scoped health in the
research database and retries degraded polls with bounded backoff. No service is
installed or started by this repository.

Run setup before installing the service and ensure the database parent directory
already exists. The template assumes the checkout is `~/quant-brain-mcp` and allows
writes to its `.quant-brain` directory and `~/.local/share/quant-brain`. If your
checkout or database differs, update **WorkingDirectory, ExecStart and
ReadWritePaths** together. ProtectSystem makes other paths read-only. The leading
`-` permits an unused directory to be absent; it does not create one. Review the
limits for the installed systemd version and user namespace/cgroup support; the
unit is a template and has not been installed or exercised as a live service by
this repository's tests. Keep worker.env private and omit the exchange-fetch flag
unless source permission permits that use.
