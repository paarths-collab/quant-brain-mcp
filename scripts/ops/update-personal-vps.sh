#!/usr/bin/env bash
# Update an existing personal VPS installation to a reviewed full commit SHA.
set -Eeuo pipefail
umask 077
[[ $EUID -eq 0 ]] || { echo 'Run as root on the VPS.'; exit 1; }
[[ $# -eq 1 && $1 =~ ^[0-9a-f]{40}$ ]] || {
  echo 'Usage: bash update-personal-vps.sh FULL_REVIEWED_COMMIT_SHA'; exit 1;
}
revision=$1
repo=/home/quant/quant-brain-mcp
state=/home/quant/.local/share/quant-brain
exec 9>/run/lock/quant-brain-update.lock
flock -n 9 || { echo 'Another update is running.'; exit 1; }
quant() { runuser -u quant -- env -i HOME=/home/quant PATH=/usr/local/bin:/usr/bin:/bin "$@"; }
qgit() { quant git -C "$repo" "$@"; }
[[ -d $repo && ! -L $repo ]] || { echo 'Expected installer checkout not found.'; exit 1; }
[[ $(stat -c %U "$repo") == quant ]] || { echo 'Checkout must be owned by quant.'; exit 1; }
[[ $(qgit remote get-url origin) == https://github.com/paarths-collab/quant-brain-mcp.git ]] || {
  echo 'Unexpected origin; inspect manually.'; exit 1;
}
[[ $(qgit branch --show-current) == main ]] || { echo 'Expected main branch.'; exit 1; }
[[ -z $(qgit status --porcelain --untracked-files=normal) ]] || {
  echo 'Checkout has local changes; preserve them before updating.'; exit 1;
}
[[ -x $repo/.venv/bin/python ]] || { echo 'Existing virtual environment missing.'; exit 1; }
[[ -x $repo/.venv/bin/quant-brain-migrate ]] || {
  echo 'Existing environment predates model-free migration. Perform the explicit stopped-service upgrade in docs/ops/research-runtime.md first.'; exit 1;
}
# This updater handles the model-free single-service installation only. Refuse
# before fetching, installing, stopping, or restarting an obsolete agent runtime.
if systemctl cat quant-brain-internal.service >/dev/null 2>&1; then
  echo 'Retired internal service found. Stop and disable it, migrate with a verified backup, remove its unit, and migrate the HTTP unit explicitly. See docs/ops/research-runtime.md.'
  exit 1
fi
unit_text=$(systemctl cat quant-brain.service)
if [[ $unit_text != *quant_brain.mcp.http:app* ]] || \
   grep -Eq '(render_app|internal_app|quant_brain[.]mcp[.]internal):app|quant-brain-internal|research_cli[.]py|quant_brain[.]cli[.]research|QUANT_CODEX_' <<< "$unit_text"; then
  echo 'Migrate existing unit to the model-free quant_brain.mcp.http:app service explicitly before updating. See docs/ops/research-runtime.md.'
  exit 1
fi
systemctl is-active --quiet quant-brain || { echo 'quant-brain must be running before this update.'; exit 1; }
# Read historical state without constructing a store or recovering an old worker.
# The config is the same trusted operator-owned shell file used by the service.
quant bash -e -c 'source /home/quant/.config/quant-brain/runtime.env; exec "$1" -' _ "$repo/.venv/bin/python" <<'PREFLIGHT'
import os
from pathlib import Path
import sqlite3

path = Path(os.environ.get("QUANT_RESEARCH_DB", "/home/quant/.local/share/quant-brain/research.sqlite3"))
if path.exists():
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        history = "research_jobs" in tables and db.execute("SELECT 1 FROM research_jobs LIMIT 1").fetchone()
        migrated = "release_migrations" in tables and db.execute(
            "SELECT 1 FROM release_migrations WHERE version='model-free-1'").fetchone()
        unfinished = "research_jobs" in tables and db.execute(
            "SELECT 1 FROM research_jobs WHERE status IN ('queued','running') LIMIT 1").fetchone()
        if unfinished or (history and not migrated):
            raise SystemExit("Legacy research needs explicit migration: stop all old servers/workers and run quant-brain-migrate --database PATH --backup NEWARCHIVE from a reviewed model-free environment. Services untouched.")
PREFLIGHT
old_revision=$(qgit rev-parse HEAD)
qgit fetch --no-tags origin main
[[ $(qgit rev-parse "$revision^{commit}") == "$revision" ]] || exit 1
qgit merge-base --is-ancestor "$old_revision" "$revision" || {
  echo 'Target is not a fast-forward update.'; exit 1;
}
qgit merge-base --is-ancestor "$revision" origin/main || {
  echo 'Target is not on origin/main.'; exit 1;
}
quant mkdir -p "$state/releases" "$state/venvs"
release=$(quant mktemp -d "$state/releases/update-XXXXXXXX")
venv=$(quant mktemp -d "$state/venvs/$revision-XXXXXXXX")
quant mkdir "$release/source"
qgit archive "$revision" | quant tar -x -C "$release/source"
printf '%s\n' "$old_revision" > "$release/previous-commit"
printf '%s\n' "$revision" > "$release/target-commit"
printf '%s\n' "$venv" > "$release/target-venv"
# Never move the new venv after installation: entry-point shebangs use its path.
quant python3.12 -m venv "$venv"
quant "$venv/bin/python" -m pip install -r "$release/source/requirements/research.txt" pytest==9.1.1
quant "$venv/bin/python" -m pip install --no-deps "$release/source"
quant "$venv/bin/python" -m pip check
quant bash -c 'cd "$1"; exec "$2/bin/python" -m pytest -q' _ "$release/source" "$venv"
# Check again after preparation: do not replace edits made while pip/tests ran.
[[ $(qgit rev-parse HEAD) == "$old_revision" && -z $(qgit status --porcelain --untracked-files=normal) ]] || {
  echo 'Checkout changed during preparation; services untouched.'; exit 1;
}

stopped=0
venv_moved=0
rollback() {
  result=${1:-$?}
  trap - ERR INT TERM
  set +e
  if [[ $stopped == 1 ]]; then
    echo 'Update failed. Attempting to restore the previous code and environment.'
    systemctl stop quant-brain
    # --keep plus cleanliness checks never discard intervening tracked edits.
    if [[ -z $(qgit status --porcelain --untracked-files=normal) ]] && qgit reset --keep "$old_revision"; then
      if [[ $venv_moved == 1 ]]; then
        if [[ -L $repo/.venv && $(readlink "$repo/.venv") == "$venv" ]]; then
          quant rm "$repo/.venv"
        fi
        if [[ ! -e $repo/.venv && ! -L $repo/.venv ]]; then
          quant mv "$release/previous-venv" "$repo/.venv"
        else
          echo 'Environment changed unexpectedly; inspect before restarting.'
          echo "Recovery records: $release"
          exit "$result"
        fi
      fi
      systemctl start quant-brain
      echo 'Previous code/environment restored; check service health before use.'
    else
      echo 'Checkout changed; automatic rollback stopped to preserve local edits.'
    fi
    echo "Recovery records: $release"
  fi
  exit "$result"
}
trap rollback ERR
trap 'rollback 130' INT
trap 'rollback 143' TERM
# Pause filing work and finish in-flight client requests before this restart.
stopped=1
systemctl stop quant-brain
qgit merge --ff-only "$revision"
quant mv "$repo/.venv" "$release/previous-venv"
venv_moved=1
quant ln -s "$venv" "$repo/.venv"
systemctl start quant-brain
# Authenticated handshake and discovery test, without displaying credentials.
quant "$venv/bin/python" - <<'PY'
import asyncio
from importlib.resources import files
import json
from pathlib import Path
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

async def check(url, token):
    async with streamablehttp_client(url, headers={"Authorization": "Bearer " + token}) as (read, write, _):
        async with ClientSession(read, write) as client:
            await client.initialize()
            result = await client.list_tools()
            if not result.tools:
                raise RuntimeError("No MCP tools discovered")
            names = [tool.name for tool in result.tools]
            expected = json.loads(files("quant_brain.resources").joinpath("tool-catalog.json").read_text())["tools"]
            if len(names) != len(set(names)) or set(names) != set(expected):
                raise RuntimeError("MCP discovery differs from the installed approved catalog")
            return len(names)

token = Path("/home/quant/.config/quant-brain/client-token").read_text().strip()
if not token:
    raise SystemExit("Required private client token is missing.")
async def main():
    for attempt in range(10):
        try:
            async with asyncio.timeout(15):
                count = await check("http://127.0.0.1:8000/mcp", token)
            print(f"Authenticated model-free MCP discovery passed: {count} tools.")
            return
        except Exception:
            if attempt == 9:
                raise SystemExit("Post-update MCP check failed; no credentials printed.")
            await asyncio.sleep(2)
asyncio.run(main())
PY
systemctl is-active --quiet quant-brain
trap - ERR INT TERM
printf 'Updated successfully to %s\nRecovery records: %s\n' "$revision" "$release"
echo 'Private configuration, database, and reverse proxy were preserved.'
echo 'Now verify deterministic tool calls and historical reads with an authenticated client; provider access needs separate checks.'
