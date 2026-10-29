This optional systemd user service runs one worker per database. Copy the unit to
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
