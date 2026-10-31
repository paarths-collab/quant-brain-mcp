"""Exercise updater switching/rollback with real Git and simulated host services.

The fixture substitutes privileged paths and the quant identity boundary only in
its private script copy. pip, pytest, and MCP network checks are deterministic
stand-ins: these tests verify deployment orchestration, not package provisioning.
"""
from pathlib import Path
import os
import shlex
import shutil
import subprocess
import sqlite3
import sys

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/ops/update-personal-vps.sh"


def run(*args, cwd=None, env=None):
    return subprocess.run(args, cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def deployment(tmp_path):
    if not shutil.which("bash") or not shutil.which("git"):
        pytest.skip("Bash and Git are required")
    env = dict(os.environ, GIT_AUTHOR_NAME="paarths-collab", GIT_AUTHOR_EMAIL="205314222+paarths-collab@users.noreply.github.com",
               GIT_COMMITTER_NAME="paarths-collab", GIT_COMMITTER_EMAIL="205314222+paarths-collab@users.noreply.github.com")
    remote = tmp_path / "upstream.git"
    repo = tmp_path / "quant" / "quant-brain-mcp"
    repo.parent.mkdir()
    run("git", "init", "--bare", str(remote), env=env)
    run("git", "init", "-b", "main", str(repo), env=env)
    (repo / ".gitignore").write_text(".venv\n")
    (repo / "requirements").mkdir()
    (repo / "requirements/research.txt").write_text("# Fixture dependencies\n")
    (repo / "version").write_text("old\n")
    run("git", "add", ".", cwd=repo, env=env)
    run("git", "-c", "commit.gpgsign=false", "commit", "-m", "Initial fixture", cwd=repo, env=env)
    previous = run("git", "rev-parse", "HEAD", cwd=repo, env=env)
    (repo / "version").write_text("new\n")
    run("git", "add", ".", cwd=repo, env=env)
    run("git", "-c", "commit.gpgsign=false", "commit", "-m", "Fixture update", cwd=repo, env=env)
    target = run("git", "rev-parse", "HEAD", cwd=repo, env=env)
    run("git", "remote", "add", "origin", str(remote), cwd=repo, env=env)
    run("git", "push", "origin", "main", cwd=repo, env=env)
    run("git", "reset", "--hard", previous, cwd=repo, env=env)
    state = tmp_path / "state"
    state.mkdir()
    private = repo.parent / ".config" / "quant-brain"
    private.mkdir(parents=True)
    protected = [private / "runtime.env", private / "client-token", state / "research.sqlite3"]
    for path in protected:
        path.write_bytes(("untouched-fixture-" + path.name).encode())
    (private / "runtime.env").write_text(f"export QUANT_RESEARCH_DB={shlex.quote(str(state / 'research.sqlite3'))}\n")
    (state / "research.sqlite3").unlink()
    with sqlite3.connect(state / "research.sqlite3") as db:
        db.execute("CREATE TABLE research_jobs (id TEXT, status TEXT)")
    before = {p: p.read_bytes() for p in protected}
    old_venv = repo / ".venv"
    (old_venv / "bin").mkdir(parents=True)
    (old_venv / "marker").write_text("original environment")
    old_python = old_venv / "bin" / "python"
    old_python.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} \"$@\"\n")
    old_python.chmod(0o755)
    migration = old_venv / "bin" / "quant-brain-migrate"
    migration.write_text("#!/bin/sh\nexit 0\n")
    migration.chmod(0o755)
    bins = tmp_path / "bin"
    bins.mkdir()
    events = tmp_path / "events"
    failure = tmp_path / "failure-mode"
    def executable(name, source):
        p = bins / name
        p.write_text("#!/bin/bash\nset -eu\n" + source)
        p.chmod(0o755)
    event_q, failure_q = shlex.quote(str(events)), shlex.quote(str(failure))
    unit_file = tmp_path / "http-unit"
    unit_file.write_text("ExecStart=python -m uvicorn quant_brain.mcp.http:app\n")
    internal_unit = tmp_path / "internal-unit"
    executable("systemctl", f'''echo "systemctl $*" >> {event_q}
if [[ "${{1:-}}" == cat ]]; then
  if [[ "$2" == quant-brain-internal.service ]]; then
    test -f {shlex.quote(str(internal_unit))}
  else
    cat {shlex.quote(str(unit_file))}
  fi
fi
''')
    executable("flock", "exit 0\n")
    # Stable venv Python stands in for dependency installation/test/MCP calls.
    python_stub = tmp_path / "venv-python"
    python_stub.write_text(f'''#!/bin/bash
set -eu
echo "python $*" >> {event_q}
if [[ "${{1:-}}" == - ]]; then
  cat >/dev/null
  mode=$(cat {failure_q} 2>/dev/null || true)
  if [[ "$mode" == health ]]; then exit 1; fi
  if [[ "$mode" == signal ]]; then kill -TERM "$PPID"; sleep 0.05; exit 1; fi
fi
if [[ "${{1:-}} ${{2:-}}" == '-m pytest' ]] && [[ $(cat {failure_q} 2>/dev/null || true) == preflight ]]; then exit 1; fi
exit 0
''')
    python_stub.chmod(0o755)
    executable("python3.12", f'''[[ "$1 $2" == '-m venv' ]]
mkdir -p "$3/bin"
cp {shlex.quote(str(python_stub))} "$3/bin/python"
''')
    source = SCRIPT.read_text()
    original_root = "[[ $EUID -eq 0 ]] || { echo 'Run as root on the VPS.'; exit 1; }"
    original_quant = 'quant() { runuser -u quant -- env -i HOME=/home/quant PATH=/usr/local/bin:/usr/bin:/bin "$@"; }'
    original_owner = '[[ $(stat -c %U "$repo") == quant ]] || { echo \'Checkout must be owned by quant.\'; exit 1; }'
    assert all(text in source for text in (original_root, original_quant, original_owner))
    source = source.replace(original_root, ": # fixture root boundary")
    source = source.replace(original_quant, 'quant() { "$@"; }')
    source = source.replace(original_owner, ": # fixture owner boundary")
    source = source.replace("/home/quant/quant-brain-mcp", str(repo))
    source = source.replace("/home/quant/.local/share/quant-brain", str(state))
    source = source.replace("/home/quant", str(repo.parent))
    source = source.replace("/run/lock/quant-brain-update.lock", str(tmp_path / "update.lock"))
    source = source.replace("https://github.com/paarths-collab/quant-brain-mcp.git", str(remote))
    updater = tmp_path / "updater.sh"
    updater.write_text(source)
    env["PATH"] = str(bins) + os.pathsep + env["PATH"]
    return dict(repo=repo, previous=previous, target=target, env=env, updater=updater,
                events=events, failure=failure, before=before, state=state, unit_file=unit_file, internal_unit=internal_unit)


@pytest.mark.parametrize("mode", ["success", "health", "signal", "preflight"])
def test_update_lifecycle_and_preservation(deployment, mode):
    d = deployment
    d["failure"].write_text(mode)
    result = subprocess.run(["bash", str(d["updater"]), d["target"]],
                            env=d["env"], capture_output=True, text=True, timeout=20)
    events = d["events"].read_text().splitlines()
    current = run("git", "rev-parse", "HEAD", cwd=d["repo"], env=d["env"])
    if mode == "success":
        assert result.returncode == 0, result.stdout + result.stderr
        assert current == d["target"]
        assert (d["repo"] / ".venv").is_symlink()
        assert (d["repo"] / ".venv" / "bin" / "python").exists()
        assert events.index("python -m pytest -q") < events.index("systemctl stop quant-brain")
        assert not any("systemctl start quant-brain-internal" in event or "systemctl stop quant-brain-internal" in event for event in events)
    else:
        assert result.returncode != 0
        assert current == d["previous"], result.stdout + result.stderr
        assert not (d["repo"] / ".venv").is_symlink()
        assert (d["repo"] / ".venv" / "marker").read_text() == "original environment"
        if mode == "preflight":
            assert not any("systemctl stop" in line for line in events)
        else:
            assert events.count("systemctl start quant-brain") == 2
            assert "Previous code/environment restored" in result.stdout
    assert all(path.read_bytes() == content for path, content in d["before"].items())
    assert run("git", "status", "--porcelain", cwd=d["repo"], env=d["env"]) == ""


def test_update_failure_restores_existing_venv_symlink(deployment):
    d = deployment
    old_link = d["repo"] / ".venv"
    original = d["state"] / "existing-stable-venv"
    old_link.rename(original)
    old_link.symlink_to(original)
    d["failure"].write_text("health")
    result = subprocess.run(["bash", str(d["updater"]), d["target"]],
                            env=d["env"], capture_output=True, text=True, timeout=20)
    assert result.returncode != 0
    assert old_link.is_symlink()
    assert old_link.resolve() == original
    assert (old_link / "marker").read_text() == "original environment"
    assert run("git", "rev-parse", "HEAD", cwd=d["repo"], env=d["env"]) == d["previous"]


def test_dirty_checkout_is_rejected_without_stopping_services(deployment):
    d = deployment
    (d["repo"] / "version").write_text("operator change\n")
    result = subprocess.run(["bash", str(d["updater"]), d["target"]],
                            env=d["env"], capture_output=True, text=True, timeout=20)
    assert result.returncode != 0
    assert "local changes" in result.stdout
    assert not d["events"].exists()
    assert (d["repo"] / "version").read_text() == "operator change\n"


def test_old_service_paths_are_rejected_before_update(deployment):
    d = deployment
    d["unit_file"].write_text("ExecStart=python -m uvicorn render_app:app\n")
    result = subprocess.run(["bash", str(d["updater"]), d["target"]],
                            env=d["env"], capture_output=True, text=True, timeout=20)
    assert result.returncode != 0
    assert "Migrate existing unit" in result.stdout
    assert "systemctl stop" not in d["events"].read_text()
    assert run("git", "rev-parse", "HEAD", cwd=d["repo"], env=d["env"]) == d["previous"]
    assert (d["repo"] / ".venv" / "marker").read_text() == "original environment"
    assert all(path.read_bytes() == content for path, content in d["before"].items())


def test_retired_internal_unit_is_rejected_before_update(deployment):
    d = deployment
    d["internal_unit"].write_text("retired service")
    result = subprocess.run(["bash", str(d["updater"]), d["target"]],
                            env=d["env"], capture_output=True, text=True, timeout=20)
    assert result.returncode != 0
    assert "Retired internal service found" in result.stdout
    assert "systemctl stop" not in d["events"].read_text()
    assert not (d["state"] / "releases").exists()
    assert all(path.read_bytes() == content for path, content in d["before"].items())


@pytest.mark.parametrize("status,migrated", [("queued", False), ("running", True), ("completed", False)])
def test_unmigrated_history_is_rejected_without_mutation(deployment, status, migrated):
    d = deployment
    database = d["state"] / "research.sqlite3"
    with sqlite3.connect(database) as db:
        db.execute("INSERT INTO research_jobs VALUES ('historical', ?)", (status,))
        if migrated:
            db.execute("CREATE TABLE release_migrations (version TEXT PRIMARY KEY)")
            db.execute("INSERT INTO release_migrations VALUES ('model-free-1')")
    before = database.read_bytes()
    result = subprocess.run(["bash", str(d["updater"]), d["target"]],
                            env=d["env"], capture_output=True, text=True, timeout=20)
    assert result.returncode != 0
    assert "Legacy research needs explicit migration" in result.stderr
    assert "systemctl stop" not in d["events"].read_text()
    assert not (d["state"] / "releases").exists()
    assert database.read_bytes() == before


def test_migrated_completed_history_is_preserved(deployment):
    d = deployment
    database = d["state"] / "research.sqlite3"
    with sqlite3.connect(database) as db:
        db.execute("INSERT INTO research_jobs VALUES ('historical', 'completed')")
        db.execute("CREATE TABLE release_migrations (version TEXT PRIMARY KEY)")
        db.execute("INSERT INTO release_migrations VALUES ('model-free-1')")
    before = database.read_bytes()
    result = subprocess.run(["bash", str(d["updater"]), d["target"]],
                            env=d["env"], capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
    assert database.read_bytes() == before


def test_old_environment_is_rejected_before_remote_or_service_action(deployment):
    d = deployment
    (d["repo"] / ".venv/bin/quant-brain-migrate").unlink()
    result = subprocess.run(["bash", str(d["updater"]), d["target"]],
                            env=d["env"], capture_output=True, text=True, timeout=20)
    assert result.returncode != 0
    assert "explicit stopped-service upgrade" in result.stdout
    assert not d["events"].exists()
    assert not (d["state"] / "releases").exists()
