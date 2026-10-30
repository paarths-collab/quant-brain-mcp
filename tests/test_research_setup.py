"""Private first-run setup keeps local dashboard and MCP identity consistent."""
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys


def test_setup_is_private_consistent_and_does_not_replace_credentials(tmp_path):
    script = Path(__file__).resolve().parents[1] / "scripts/ops/setup_research_desk.py"
    command = [sys.executable, str(script), "--directory", str(tmp_path)]
    result = subprocess.run(command, capture_output=True, text=True, check=True)
    target = tmp_path / "research-desk.env"
    before = target.read_bytes()
    settings = dict(line.removeprefix("export ").split("=", 1) for line in before.decode().splitlines())
    settings = {k: shlex.split(v)[0] for k, v in settings.items()}
    assert json.loads(settings["MCP_API_KEYS"]) == {"local-research": hashlib.sha256(settings["QUANT_CLIENT_TOKEN"].encode()).hexdigest()}
    assert settings["QUANT_CLIENT_TOKEN"] not in result.stdout
    assert Path(settings["QUANT_RESEARCH_DB"]) == tmp_path / "research.sqlite3"
    assert settings["QUANT_THESIS_ENABLED"] == "1"
    assert not (tmp_path / 'research-sec.env').exists()
    if os.name != "nt":
        assert target.stat().st_mode & 0o077 == 0
    subprocess.run(command, capture_output=True, text=True, check=True)
    assert target.read_bytes() == before


def test_sec_contact_is_optional_private_and_never_replaces_auth(tmp_path):
    script = Path(__file__).resolve().parents[1] / 'scripts/ops/setup_research_desk.py'
    command = [sys.executable, str(script), '--directory', str(tmp_path)]
    subprocess.run(command, capture_output=True, text=True, check=True)
    auth = (tmp_path / 'research-desk.env').read_bytes()
    contact = 'synthetic.operator@example.org'
    result = subprocess.run(command + ['--configure-sec'], input=contact+'\n', capture_output=True, text=True, check=True)
    target = tmp_path / 'research-sec.env'
    saved = target.read_bytes()
    value = shlex.split(saved.decode().removeprefix('export QUANT_SEC_USER_AGENT='))[0]
    assert value == 'QuantBrainResearch/1.0 '+contact
    assert contact not in result.stdout + result.stderr
    assert (tmp_path / 'research-desk.env').read_bytes() == auth
    if os.name != 'nt': assert target.stat().st_mode & 0o077 == 0
    subprocess.run(command + ['--configure-sec'], input='different@example.org\n', capture_output=True, text=True, check=True)
    assert target.read_bytes() == saved
    assert (tmp_path / 'research-desk.env').read_bytes() == auth


def test_skip_or_invalid_sec_contact_does_not_create_sec_config(tmp_path):
    script = Path(__file__).resolve().parents[1] / 'scripts/ops/setup_research_desk.py'
    command = [sys.executable, str(script), '--directory', str(tmp_path), '--configure-sec']
    skipped = subprocess.run(command, input='\n', capture_output=True, text=True)
    assert skipped.returncode == 0 and not (tmp_path / 'research-sec.env').exists()
    auth = (tmp_path / 'research-desk.env').read_bytes()
    invalid = subprocess.run(command, input='not-an-email\n', capture_output=True, text=True)
    assert invalid.returncode != 0 and 'not-an-email' not in invalid.stderr
    assert not (tmp_path / 'research-sec.env').exists()
    assert (tmp_path / 'research-desk.env').read_bytes() == auth
