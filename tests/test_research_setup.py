"""Private first-run setup keeps local dashboard and MCP identity consistent."""
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys


def test_setup_is_private_consistent_and_does_not_replace_credentials(tmp_path):
    script = Path(__file__).resolve().parents[1] / "scripts/setup_research_desk.py"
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
    if os.name != "nt":
        assert target.stat().st_mode & 0o077 == 0
    subprocess.run(command, capture_output=True, text=True, check=True)
    assert target.read_bytes() == before
