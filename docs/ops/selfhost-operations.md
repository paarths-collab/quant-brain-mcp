# Self-host operations

The local research database contains private research, facts, thesis history,
filing originals, source configuration and watch state. Protect the database,
configuration files and backups; neither backups nor environment files belong in
version control. The examples assume Python dependencies are installed, the
current directory is the project root, and `.quant-brain` was created by
`scripts/ops/setup_research_desk.py`.

## Backup and restore

```bash
.venv/bin/python scripts/ops/backup_research.py create .quant-brain/research.sqlite3 /secure/path/research-backup.zip
.venv/bin/python scripts/ops/backup_research.py verify /secure/path/research-backup.zip
.venv/bin/python scripts/ops/backup_research.py restore /secure/path/research-backup.zip /secure/path/restored-research.sqlite3
```

Create and restore require new, nonexisting output paths. The tool creates files
with private permissions and uses SQLite's online backup API, including committed
WAL state. Verification checks the archive hash, SQLite integrity, supported
schema, table counts and retained original hashes. The SHA-256 manifest detects
corruption; it is not a signature and does not authenticate an archive against
someone who can change both archive and manifest. Store it in a trusted location.
Restore clears outstanding watch leases so work can resume and marks recorded
worker health stopped; checkpoints and source hashes are retained. Review the
restored database and point a stopped installation at it before starting its worker.
No existing database is replaced by the restore command.

## Filing worker

Watches need a separate local worker; registering a watch alone does not schedule
one. Configure any needed SEC contact for this installation and load the private
environment before starting it. Match the owner to the MCP client owner:

```bash
source .quant-brain/research-desk.env
# If configured: source .quant-brain/research-sec.env
.venv/bin/python scripts/ops/monitor_filings.py --db "$QUANT_RESEARCH_DB" --owner local-research --interval 300
```

Omit `--interval` or use `--once` for a single poll. Run only one worker per
database. The worker handles SIGINT and SIGTERM, finishes the active poll, records
owner-scoped status and backs off after failed or degraded checks. The
`get_system_status` MCP tool reports health, heartbeat, last attempt and last
success for the current owner; stale, degraded or stopped status requires
operator attention. A successful empty poll does not establish issuer coverage.

The optional [systemd user unit](../../deploy/selfhost/filing-worker.service) and
[installation notes](../../deploy/selfhost/README.md) provide a starting point for
later deployment. Adjust paths and create its private environment file before
installing it. The repository does not install, start or deploy a service.

## Permissions, telemetry and client scope

Automated NSE/BSE retrieval is disabled by default. Upload a report you are entitled
to use instead. An operator may set `QUANT_EXCHANGE_FETCH_ENABLED=1` only when
separate source permission permits this use; a setting does not grant data rights.
NSE's [terms of use](https://www.nseindia.com/static/nse-terms-of-use) prohibit
systematic or automated collection. This project does not bypass source controls.
Cached originals remain readable without fetching their source again.

All MCP tools carry explicit read-only, destructive, idempotency and network hints.
`QUANT_READ_ONLY=1` refuses mutation-capable tools before running them. Financial
reads that materialize derived facts are conservatively classified as writes.
These hints help a client present actions; they do not replace authentication.
`MCP_ALLOWED_HOSTS` supplies explicit custom HTTP hostnames, with loopback supported by default. HTTP OAuth remains unimplemented.

Usage telemetry is off by default, even with `DATABASE_URL` set. Optional
`QUANT_TELEMETRY_ENABLED=1` records tool names, duration, success and fixed error
codes, with a constant legacy session column. It does not collect request IDs,
IP addresses, user agents, input values or raw exception text. These controls
apply to new events; existing operator databases are not automatically purged.
Both dashboards refuse a non-loopback bind and disable Streamlit usage collection
and displayed tracebacks. Sharing them requires a separately designed authenticated
interface; the local dashboards do not offer login.

## Storage limits and removing saved research

`get_system_status` includes owner archive usage and limits. Unrelated changes in
SEC submissions metadata no longer create retained copies on each poll. At capacity,
only older unreferenced official versions older than 24 hours are eligible for
retention cleanup. Imported originals, source hashes, processing chains, feed proof,
uploads and the latest official copy per source are preserved. A full set of
protected evidence returns `archive_capacity_exceeded`, not an SEC outage.
Review disk space and back up first. An operator can increase
`QUANT_ARCHIVE_MAX_MIB` (16–2048, default 160) or `QUANT_ARCHIVE_MAX_COUNT`
(10–5000, default 500); quotas remain finite.

Backups now stream bytes, default to a 1 GiB database limit and a 120-second bound.
`QUANT_BACKUP_MAX_MIB` supports an explicit 16–4096 MiB operator limit when disk
capacity allows. A size refusal reports `backup_size_limit`. This is a per-database
limit, so provision it for all owners rather than assuming a per-owner quota.

The local CLI can remove an owned watch or thesis. Stop its worker first; active
leases cause refusal. Removing a thesis also removes its checkpoints and watches,
while original financial facts and sources remain. IDs come from the owner's
list/get responses. This is an explicit operator action, not an MCP tool:

```bash
.venv/bin/python scripts/ops/manage_research.py --db "$QUANT_RESEARCH_DB" --owner local-research watch WATCH_ID
.venv/bin/python scripts/ops/manage_research.py --db "$QUANT_RESEARCH_DB" --owner local-research thesis THESIS_ID
```

Parser 3.3 refuses number cells whose sign or bracket is printed apart from the
digits (such as `($ 10 )` or `10 )`), reads leading-dot values such as `.52`
correctly, and refuses interim columns headed "Year to date" or other unrecognised
period wording. Facts saved by older parsers can fail validation, which makes fact
listing for that owner fail closed. List them, then move them to a quarantine
table (rows are kept, not deleted) and re-import the affected filings:

```bash
.venv/bin/python scripts/ops/manage_research.py --db "$QUANT_RESEARCH_DB" --owner local-research check-facts
.venv/bin/python scripts/ops/manage_research.py --db "$QUANT_RESEARCH_DB" --owner local-research quarantine-facts
```

Facts from older parsers that still pass validation are not rewritten. Re-import
filings ingested before parser 3.3 if they contained split-sign or leading-dot cells.
