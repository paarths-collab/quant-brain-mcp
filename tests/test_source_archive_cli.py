import os
import stat
import subprocess
import sys
from pathlib import Path

from quant_brain.core.filing_retrieval import RetrievalService

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/ops/export_filing_original.py'
URL = "https://www.sec.gov/Archives/example.xml"


def run_cli(db, output, archive, owner="owner", entity="entity"):
    return subprocess.run([sys.executable, str(SCRIPT), "--db", str(db), "--owner", owner,
                           "--entity-id", entity, "--archive-id", archive, "--output", str(output)],
                          capture_output=True, text=True)


def test_export_exact_bytes_private_and_never_overwrites(tmp_path):
    db = tmp_path / "db"
    body = b"\x00original\xff\n"
    archive = RetrievalService(db).archive("owner", "entity", body, URL)
    output = tmp_path / "original"
    result = run_cli(db, output, archive)
    assert result.returncode == 0 and output.read_bytes() == body
    if os.name != 'nt':
        assert stat.S_IMODE(output.stat().st_mode) == 0o600
    assert str(output) not in result.stdout and str(db) not in result.stdout
    second = run_cli(db, output, archive)
    assert second.returncode == 1 and output.read_bytes() == body
    assert str(output) not in second.stderr


def test_wrong_owner_or_entity_and_symlink_do_not_write(tmp_path):
    db = tmp_path / "db"
    archive = RetrievalService(db).archive("owner", "entity", b"bytes", URL)
    output = tmp_path / "original"
    assert run_cli(db, output, archive, owner="other").returncode == 1
    assert run_cli(db, output, archive, entity="other").returncode == 1
    assert not output.exists()
    if os.name == 'nt':
        return  # Windows symlinks require additional OS privileges; isolation above still applies.
    target = tmp_path / "target"
    target.write_bytes(b"keep")
    os.symlink(target, output)
    assert run_cli(db, output, archive).returncode == 1
    assert target.read_bytes() == b"keep"


def test_invalid_database_and_corruption_do_not_create_output(tmp_path):
    db = tmp_path / "missing"
    output = tmp_path / "original"
    assert run_cli(db, output, "missing").returncode == 1
    assert not db.exists() and not output.exists()
    db.write_bytes(b"not a database")
    failed = run_cli(db, output, "missing")
    assert failed.returncode == 1 and str(db) not in failed.stderr and "Traceback" not in failed.stderr
    db.unlink()
    import sqlite3
    archive = RetrievalService(db).archive("owner", "entity", b"bytes", URL)
    with sqlite3.connect(db) as connection:
        connection.execute("UPDATE filing_originals_v2 SET body=?", (b"corrupt",))
    assert run_cli(db, output, archive).returncode == 1
    assert not output.exists()
