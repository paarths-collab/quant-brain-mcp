"""Run the first installer against synthetic host commands and private paths.

No root account, package manager, network, system service or live deployment is
used. The generated configuration and unit are real installer outputs.
"""
from pathlib import Path
import hashlib
import json
import os
import shlex
import shutil
import stat
import subprocess
import sys

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/ops/setup-personal-vps.sh"


@pytest.fixture
def host(tmp_path):
    if not shutil.which("bash"):
        pytest.skip("Bash is required")
    home = tmp_path / "home" / "quant"
    units = tmp_path / "systemd"
    units.mkdir()
    bins = tmp_path / "bin"
    bins.mkdir()
    events = tmp_path / "events"
    event_q = shlex.quote(str(events))

    def command(name, body):
        path = bins / name
        path.write_text(f'#!/bin/bash\nset -eu\necho "{name} $*" >> {event_q}\n' + body)
        path.chmod(0o755)

    command("id", "exit 1\n")
    command("ss", "exit 0\n")
    command("apt-get", "exit 0\n")
    command("useradd", f"mkdir -p {shlex.quote(str(home))}\n")
    command("runuser", 'shift 3\nexec "$@"\n')
    command("git", '[[ "$1" == clone ]]\nmkdir -p quant-brain-mcp/requirements\n')
    command("systemctl", f'if [[ "$1" == cat ]]; then test -f {shlex.quote(str(units))}/"$2"; fi\n')
    python = tmp_path / "fixture-python"
    python.write_text(f'''#!/bin/bash
set -eu
if [[ "$1" == - ]]; then
  exec {shlex.quote(sys.executable)} "$@"
fi
[[ "$1 $2" == '-m pip' ]]
''')
    python.chmod(0o755)
    command("python3.12", f'''[[ "$1 $2" == '-m venv' ]]
mkdir -p "$3/bin"
cp {shlex.quote(str(python))} "$3/bin/python"
''')
    release = tmp_path / "os-release"
    release.write_text("ID=ubuntu\nVERSION_ID=24.04\n")
    source = SCRIPT.read_text()
    root_check = "[[ $EUID -eq 0 ]] || { echo 'Run as root on the VPS.'; exit 1; }"
    assert root_check in source
    source = source.replace(root_check, ": # synthetic host")
    source = source.replace("/etc/os-release", str(release))
    source = source.replace("/home/quant", str(home))
    source = source.replace("/etc/systemd/system", str(units))
    installer = tmp_path / "setup.sh"
    installer.write_text(source)
    env = dict(os.environ, PATH=str(bins) + os.pathsep + os.environ["PATH"])
    return dict(home=home, units=units, installer=installer, env=env, events=events)


def install(host):
    return subprocess.run(["bash", str(host["installer"])], env=host["env"],
                          capture_output=True, text=True, timeout=20)


def test_first_install_generates_one_model_free_unit_without_starting(host):
    result = install(host)
    assert result.returncode == 0, result.stdout + result.stderr
    units = list(host["units"].iterdir())
    assert [p.name for p in units] == ["quant-brain.service"]
    unit = units[0].read_text()
    assert "quant_brain.mcp.http:app" in unit
    assert "--port 8000 --workers 1" in unit
    assert "internal" not in unit and "codex" not in unit.lower()
    events = host["events"].read_text()
    assert "systemctl daemon-reload" in events
    assert "systemctl start" not in events and "systemctl enable" not in events
    config = host["home"] / ".config/quant-brain"
    token = (config / "client-token").read_text().strip()
    runtime = (config / "runtime.env").read_text()
    assert token not in result.stdout + result.stderr + runtime
    assert "QUANT_CODEX" not in runtime and "QUANT_INTERNAL" not in runtime
    assert "QUANT_RESEARCH_ENABLED" not in runtime
    assert not (host["home"] / ".quant-brain/codex").exists()
    exported = subprocess.run(
        ["bash", "-c", 'source "$1"; exec "$2" -c \'import json,os; print(json.dumps(dict(os.environ)))\'',
         "_", str(config / "runtime.env"), sys.executable], check=True, capture_output=True, text=True)
    settings = json.loads(exported.stdout)
    assert json.loads(settings["MCP_API_KEYS"]) == {"personal-research": hashlib.sha256(token.encode()).hexdigest()}
    assert settings["QUANT_RESEARCH_DB"].endswith("/.local/share/quant-brain/research.sqlite3")
    for name in ("runtime.env", "client.env", "client-token"):
        assert stat.S_IMODE((config / name).stat().st_mode) == 0o600


def test_existing_home_is_preserved_without_installation(host):
    host["home"].mkdir(parents=True)
    marker = host["home"] / "operator-data"
    marker.write_text("preserve")
    result = install(host)
    assert result.returncode != 0
    assert "existing quant user or home" in result.stdout
    assert marker.read_text() == "preserve"
    assert "apt-get" not in host["events"].read_text()
    assert not list(host["units"].iterdir())


def test_existing_retired_unit_is_rejected_without_installation(host):
    unit = host["units"] / "quant-brain-internal.service"
    unit.write_text("legacy fixture")
    result = install(host)
    assert result.returncode != 0
    assert "Existing service found: quant-brain-internal.service" in result.stdout
    assert unit.read_text() == "legacy fixture"
    assert "apt-get" not in host["events"].read_text()
    assert not host["home"].exists()
