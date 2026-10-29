This optional systemd user service runs one worker per database. Copy the unit to
`~/.config/systemd/user/` only when ready to deploy; adjust its working directory
and Python path to the local installation. Create the referenced private (0600)
`worker.env` with `QUANT_RESEARCH_DB`, `QUANT_OWNER`, and a public-contact
`QUANT_SEC_USER_AGENT`. Do not commit that file. Review the unit and environment
before enabling it with systemd. The worker stores owner-scoped health in the
research database and retries degraded polls with bounded backoff. No service is
installed or started by this repository.
