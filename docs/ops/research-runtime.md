# Model-free research runtime and legacy upgrade

Quant Brain performs deterministic retrieval, calculations and stored-record
operations. The calling assistant interprets the results. The installed MCP does
not require a model SDK, model account, model login, internal tool server or MCP
sampling. Use [getting started](getting-started.md) for local startup,
[HTTP deployment](deploy-mcp.md) for Linux supervision, or the
[first-install VPS guide](vps-deployment.md).

Use Python 3.12 and install the application after its dependency profile:

```sh
python -m pip install -r requirements/research.txt
python -m pip install --no-deps .
```

`research.txt` is a compatibility profile containing the base MCP runtime and
bounded PDF extraction dependencies (`pypdf`, `pdfplumber`, `pypdfium2`). It does
not install LangGraph or a Codex SDK/CLI. Basic market and fact/thesis operations
can use `requirements/base.txt`; parsing PDFs needs the filing dependencies.
Native repair/OCR is separately optional; see [profiles](../../requirements/README.md).

Fact and thesis operations are enabled by default. Set `QUANT_THESIS_ENABLED=0`
only to disable them. `QUANT_RESEARCH_DB` retains its configured SQLite location.
`QUANT_RESEARCH_ENABLED` cannot reactivate embedded model execution. Old
`QUANT_INTERNAL_*` and `QUANT_CODEX_*` settings have no supported runtime role;
remove them from the reviewed configuration after upgrading.

## Historical records

`get_research_status` and `get_research_report` read existing owner-scoped history.
They never start or recover an old worker, change job status, migrate a database
or request model access. Historical model-authored findings retain their original
provenance and are not relabeled as deterministic verification. `start_research`
and `cancel_research` are retired compatibility operations; neither starts an
execution. Use the current deterministic tools through your assistant instead.

## Upgrade an old agent installation explicitly

Do not run the first-install script on an existing host, or use the updater to
cross this retirement boundary. The updater refuses an installed internal unit,
an obsolete HTTP unit, an environment without `quant-brain-migrate`, or historical
jobs that need migration. It never signs in, starts an internal service, or applies
the migration for you.

Before changing the host, record the current revision, private configuration,
service definitions and database location. Prepare a separate environment from a
reviewed model-free revision using the installation commands above. Keep that
environment separate from the running old installation until its checks pass.
Then perform these operator actions during a maintenance window:

1. Stop the old HTTP and internal services and any filing workers or other
   writers. Disable the internal service. Ensure no unmanaged old process remains.
2. Run the new environment's migration command as the database-owning account,
   with the actual existing database and a **new** private archive path:

   ```sh
   quant-brain-migrate --database /private/state/research.sqlite3 --backup /private/backups/pre-model-free.zip
   ```

   The command verifies a full backup before its transaction. It preserves facts,
   sources, archives, reports, theses, watches, feeds and owners. Queued/running
   model jobs become `failed` at `legacy_runtime_retired`; original job records
   are retained. Ticker-only history stays explicitly unresolved instead of being
   assigned an invented market, listing or issuer. Repeating the migration is
   safe and still requires a new archive path; it reports `already_applied`.
3. Verify the backup and migration result. See the
   [backup/restore procedure](selfhost-operations.md#backup-and-restore). A failed
   migration must leave its transaction unapplied; inspect the error before retrying.
4. Replace the old HTTP environment and unit with the reviewed model-free package
   and a single `quant_brain.mcp.http:app` process. Remove the retired internal
   unit and its HTTP-unit dependencies, then run `systemctl daemon-reload`.
   Preserve the stable owner IDs, bearer-token digests and database path. Remove
   model-login commands and retired configuration settings from startup hooks.
5. Start only HTTP after review. Verify authenticated discovery against the
   packaged approved catalog, owner isolation, historical report/status reads,
   deterministic calls and persistence after a restart. A green `/health` alone
   is insufficient. Start a filing worker separately only if it is configured
   and wanted.

For the personal root-managed installer, the service is `quant-brain.service`
and private configuration is `/home/quant/.config/quant-brain/runtime.env`. The
provider-independent user-unit alternative uses `quant-brain-mcp.service` and
its own documented paths. Inspect the actual installation rather than mixing
these layouts. These procedures have not been executed on a live VPS here.

## Rollback

Stop all processes before rollback. Restore the verified archive to a new
location, verify it, and explicitly point the stopped installation at the
restored database. Restore the matching code, environment, configuration and
service units before restarting. Never restart the obsolete internal runtime
against a migrated or newly written database. A Git/environment rollback alone
does not restore data; writes made after the backup are not preserved by backup
restoration. Keep both the archive and current state until recovery is verified.

The normal [VPS updater](vps-deployment.md#reviewed-updates) applies only after
this manual boundary is complete. It preserves the database and does not migrate
or restore it automatically.
