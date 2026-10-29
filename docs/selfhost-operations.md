# Self-host operations

The local research database contains private research, facts, thesis history,
filing originals, source configuration and watch state. Protect the database,
configuration files and backups; neither backups nor environment files belong in
version control. The examples assume Python dependencies are installed, the
current directory is the project root, and `.quant-brain` was created by
`scripts/setup_research_desk.py`.

## Backup and restore

```bash
.venv/bin/python scripts/backup_research.py create .quant-brain/research.sqlite3 /secure/path/research-backup.zip
.venv/bin/python scripts/backup_research.py verify /secure/path/research-backup.zip
.venv/bin/python scripts/backup_research.py restore /secure/path/research-backup.zip /secure/path/restored-research.sqlite3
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
.venv/bin/python scripts/monitor_filings.py --db "$QUANT_RESEARCH_DB" --owner local-research --interval 300
```

Omit `--interval` or use `--once` for a single poll. Run only one worker per
database. The worker handles SIGINT and SIGTERM, finishes the active poll, records
owner-scoped status and backs off after failed or degraded checks. The
`get_system_status` MCP tool reports health, heartbeat, last attempt and last
success for the current owner; stale, degraded or stopped status requires
operator attention. A successful empty poll does not establish issuer coverage.

The optional [systemd user unit](../deploy/selfhost/filing-worker.service) and
[installation notes](../deploy/selfhost/README.md) provide a starting point for
later deployment. Adjust paths and create its private environment file before
installing it. The repository does not install, start or deploy a service.
