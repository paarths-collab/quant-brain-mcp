"""Evidence pack export: completed job -> JSON pack (+ Markdown), refusals write nothing. Fakes only."""
from __future__ import annotations

import importlib.util
import json
from datetime import datetime
from pathlib import Path

import pytest

from quant_brain.core.fact_service import FactService
from quant_brain.core.fact_store import FactStore
from quant_brain.core.research_store import ResearchStore
from tests.test_fact_service import fact, new_job, research_report, snapshot

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/ops/export_evidence_pack.py'


def load_script():
    spec = importlib.util.spec_from_file_location("export_evidence_pack", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


pack_module = load_script()
NOT_FOUND = "export_evidence_pack: error: research job not found\n"


@pytest.fixture
def db(tmp_path):
    return tmp_path / "research.sqlite3"


@pytest.fixture
def seeded(db):
    """A completed job for alice with four linked facts (one confirmed zero, one missing) and one calculation."""
    research = ResearchStore(db)
    service = FactService(store=FactStore(db), research_store=research)
    job_id = new_job(research, "alice", complete=True)
    service.store.add_snapshot("alice", snapshot())
    service.record_fact("alice", fact("lakh", value="50", raw_value="50", scale="lakh", raw_unit="INR lakh"), job_id=job_id)
    service.record_fact("alice", fact("ebitda", metric="ebitda", value="1", raw_value="1", scale="crore"), job_id=job_id)
    service.record_fact("alice", fact("zero", metric="other_income", value="0", raw_value="0"), job_id=job_id)
    service.record_fact("alice", fact("gone", metric="margin", value=None, missing_reason="not disclosed", raw_value=""),
                        job_id=job_id)
    service.calculate_metric("alice", "ratio", ["lakh", "ebitda"], job_id=job_id)
    return {"job_id": job_id, "research": research, "service": service}


def run(argv, capsys):
    code = pack_module.main(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def read_pack(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_completed_job_writes_verifiable_pack_with_raw_normalized_and_zero(seeded, db, tmp_path, capsys):
    out = tmp_path / "pack.json"
    code, _, err = run(["--db", str(db), "--owner", "alice", "--job-id", seeded["job_id"], "--out", str(out)], capsys)
    assert code == 0 and err == ""
    pack = read_pack(out)
    assert pack["pack_version"] == "1.1" and pack["job_id"] == seeded["job_id"]
    assert pack["as_of"] and pack["run_metadata"] == {} and pack["claim_states"] == {}  # new in 1.1
    assert (pack["status"], pack["report_available"]) == ("completed", True)
    assert pack["generated_at"].endswith("+00:00")
    assert pack["limitations"] == pack_module.LIMITATIONS and len(pack["limitations"]) == 5

    # The sha256 verifies against an independent canonical recomputation, and detects an edit.
    import hashlib
    body = {k: v for k, v in pack.items() if k != "sha256"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    assert hashlib.sha256(canonical).hexdigest() == pack["sha256"]
    assert pack_module.verify_pack(pack)
    tampered = json.loads(json.dumps(pack))
    tampered["facts"][0]["fact"]["value"] = "51"
    assert not pack_module.verify_pack(tampered)

    facts = {view["fact"]["id"]: view for view in pack["facts"]}
    assert facts["lakh"]["fact"]["raw_value"] == "50" and facts["lakh"]["fact"]["raw_unit"] == "INR lakh"
    assert facts["lakh"]["normalized_value"] == "5000000"
    assert facts["zero"]["fact"]["value"] == "0" and facts["zero"]["normalized_value"] == "0"
    assert facts["zero"]["missing_reason"] is None
    assert facts["gone"]["fact"]["value"] is None and facts["gone"]["missing_reason"] == "not disclosed"
    assert pack["fact_coverage"]["with_value"] == 3 and pack["fact_coverage"]["total"] == 4
    assert [c["operation"] for c in pack["calculations"]] == ["ratio"]
    assert pack["calculations"][0]["inputs"][0]["raw_unit"] == "INR lakh"
    assert pack["verified_claim_ids"] == ["c1"] and pack["verification_basis"] == "model_review"


def test_running_job_writes_no_pack_and_exits_nonzero(db, tmp_path, capsys):
    research = ResearchStore(db)
    job_id = new_job(research, "alice", complete=False)
    out = tmp_path / "pack.json"
    code, _, err = run(["--db", str(db), "--owner", "alice", "--job-id", job_id, "--out", str(out)], capsys)
    assert code != 0
    assert "is not completed (status: running)" in err and "no evidence pack written" in err
    assert not out.exists() and not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]


def test_unknown_and_foreign_jobs_give_the_same_clean_not_found(seeded, db, tmp_path, capsys):
    results = []
    for owner, job_id in (("alice", "no-such-job"), ("bob", seeded["job_id"])):
        out = tmp_path / f"{owner}.json"
        code, stdout, err = run(["--db", str(db), "--owner", owner, "--job-id", job_id, "--out", str(out)], capsys)
        assert code != 0 and stdout == "" and not out.exists()
        assert "Traceback" not in err
        results.append(err)
    assert results[0] == results[1] == NOT_FOUND


def test_existing_out_refused_without_force_and_replaced_with_force(seeded, db, tmp_path, capsys):
    out = tmp_path / "pack.json"
    out.write_text("keep me", encoding="utf-8")
    argv = ["--db", str(db), "--owner", "alice", "--job-id", seeded["job_id"], "--out", str(out)]
    code, _, err = run(argv, capsys)
    assert code != 0 and "refusing to overwrite" in err
    assert out.read_text(encoding="utf-8") == "keep me"
    code, _, _ = run(argv + ["--force"], capsys)
    assert code == 0 and pack_module.verify_pack(read_pack(out))


def test_markdown_has_limitations_and_numerator_denominator_coverage(seeded, db, tmp_path, capsys):
    out, md = tmp_path / "pack.json", tmp_path / "pack.md"
    code, _, _ = run(["--db", str(db), "--owner", "alice", "--job-id", seeded["job_id"],
                      "--out", str(out), "--markdown", str(md)], capsys)
    assert code == 0
    text = md.read_text(encoding="utf-8")
    for line in pack_module.LIMITATIONS:
        assert line in text
    assert "Facts with a value: 3/4" in text
    assert read_pack(out)["sha256"] in text
    assert "INR lakh" in text and "5000000" in text  # raw unit and normalized value survive into the summary


def test_markdown_refused_without_force_and_same_path_rejected(seeded, db, tmp_path, capsys):
    out, md = tmp_path / "pack.json", tmp_path / "pack.md"
    md.write_text("old", encoding="utf-8")
    code, _, err = run(["--db", str(db), "--owner", "alice", "--job-id", seeded["job_id"],
                        "--out", str(out), "--markdown", str(md)], capsys)
    assert code != 0 and "refusing to overwrite" in err
    assert not out.exists() and md.read_text(encoding="utf-8") == "old"
    with pytest.raises(SystemExit) as raised:
        pack_module.main(["--db", str(db), "--owner", "alice", "--job-id", "x", "--out", str(out), "--markdown", str(out)])
    assert raised.value.code == 2


def test_bad_arguments_and_missing_database_are_clean(db, tmp_path, capsys):
    with pytest.raises(SystemExit) as raised:
        pack_module.main(["--db", str(db), "--owner", "alice", "--out", str(tmp_path / "p.json")])
    assert raised.value.code == 2 and "--job-id" in capsys.readouterr().err
    code, _, err = run(["--db", str(tmp_path / "absent.sqlite3"), "--owner", "alice", "--job-id", "j",
                        "--out", str(tmp_path / "p.json")], capsys)
    assert code != 0 and "database not found" in err and "Traceback" not in err
    assert not (tmp_path / "absent.sqlite3").exists()


# -- hardening: directories, atomic pair, bad paths, read-only source, Markdown ----------------

import hashlib  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402

needs_unix_permissions = pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0,
                                            reason="root ignores directory and file permissions")


def snapshot_dir(path: Path) -> dict:
    return {p.name: p.read_bytes() for p in sorted(path.iterdir()) if p.is_file()}


def test_missing_output_directory_is_clean_and_creates_nothing(seeded, db, tmp_path, capsys):
    target_dir = tmp_path / "nope"
    code, stdout, err = run(["--db", str(db), "--owner", "alice", "--job-id", seeded["job_id"],
                             "--out", str(target_dir / "pack.json")], capsys)
    assert code == 1 and stdout == "" and "Traceback" not in err
    assert "output directory does not exist" in err
    assert not target_dir.exists()


@needs_unix_permissions
@pytest.mark.parametrize("unwritable", ["out", "markdown"])
def test_json_and_markdown_are_committed_together_or_not_at_all(seeded, db, tmp_path, capsys, unwritable):
    good, bad = tmp_path / "good", tmp_path / "bad"
    good.mkdir()
    bad.mkdir()
    bad.chmod(0o500)
    try:
        out, md = good / "pack.json", good / "pack.md"
        if unwritable == "out":
            out = bad / "pack.json"
        else:
            md = bad / "pack.md"
        code, stdout, err = run(["--db", str(db), "--owner", "alice", "--job-id", seeded["job_id"],
                                 "--out", str(out), "--markdown", str(md)], capsys)
    finally:
        bad.chmod(0o700)
    assert code == 1 and stdout == "" and "Traceback" not in err
    assert "could not complete export" in err or "Permission" in err
    assert not out.exists() and not md.exists()
    assert not [p for d in (good, bad) for p in d.iterdir()]  # no staged temporaries left behind


def test_nul_byte_in_output_path_is_a_clean_error(seeded, db, tmp_path, capsys):
    code, stdout, err = run(["--db", str(db), "--owner", "alice", "--job-id", seeded["job_id"],
                             "--out", str(tmp_path / "bad\0name.json")], capsys)
    assert code == 1 and stdout == "" and "Traceback" not in err
    assert "NUL byte" in err and len(err.strip().splitlines()) == 1


@needs_unix_permissions
def test_unreadable_database_is_a_clean_error(seeded, db, tmp_path, capsys):
    db.chmod(0o000)
    try:
        code, stdout, err = run(["--db", str(db), "--owner", "alice", "--job-id", seeded["job_id"],
                                 "--out", str(tmp_path / "pack.json")], capsys)
    finally:
        db.chmod(0o600)
    assert code == 1 and "Traceback" not in err and len(err.strip().splitlines()) == 1
    assert not (tmp_path / "pack.json").exists()


@pytest.mark.parametrize("make", ["empty", "unrelated"])
def test_non_research_files_are_refused_and_stay_byte_identical(tmp_path, capsys, make):
    target = tmp_path / "data.sqlite3"
    if make == "empty":
        target.write_bytes(b"")
    else:
        with sqlite3.connect(target) as conn:
            conn.execute("CREATE TABLE unrelated (x INTEGER)")
            conn.execute("INSERT INTO unrelated VALUES (1)")
    before = snapshot_dir(tmp_path)
    out = tmp_path / "out" / "pack.json"
    out.parent.mkdir()
    code, stdout, err = run(["--db", str(target), "--owner", "alice", "--job-id", "j", "--out", str(out)], capsys)
    assert code == 1 and stdout == "" and "Traceback" not in err
    assert "not a research database" in err
    assert snapshot_dir(tmp_path) == before  # no -wal, -shm or journal files, no bytes changed
    assert not out.exists()


def test_missing_database_is_not_created(tmp_path, capsys):
    target = tmp_path / "absent.sqlite3"
    code, _, err = run(["--db", str(target), "--owner", "alice", "--job-id", "j", "--out", str(tmp_path / "p.json")], capsys)
    assert code == 1 and "database not found" in err
    assert list(tmp_path.iterdir()) == []


def test_successful_export_does_not_modify_the_research_database(seeded, db, tmp_path, capsys):
    before = snapshot_dir(tmp_path)
    out = tmp_path / "out" / "pack.json"
    out.parent.mkdir()
    code, _, _ = run(["--db", str(db), "--owner", "alice", "--job-id", seeded["job_id"], "--out", str(out)], capsys)
    assert code == 0
    assert snapshot_dir(tmp_path) == before  # no bytes changed, no -wal or -shm created beside the database


def test_tampering_with_fields_outside_facts_is_detected(seeded, db, tmp_path, capsys):
    out = tmp_path / "pack.json"
    run(["--db", str(db), "--owner", "alice", "--job-id", seeded["job_id"], "--out", str(out)], capsys)
    pack = read_pack(out)
    assert pack_module.verify_pack(pack)
    for field, value in (("question", "Something else"), ("job_id", "other"), ("limitations", []),
                         ("generated_at", "2000-01-01T00:00:00+00:00"), ("verified_claim_ids", [])):
        tampered = json.loads(json.dumps(pack))
        tampered[field] = value
        assert not pack_module.verify_pack(tampered), field


def test_markdown_flattens_multiline_question_and_renders_zero_as_zero(seeded, db, tmp_path, capsys):
    out = tmp_path / "pack.json"
    run(["--db", str(db), "--owner", "alice", "--job-id", seeded["job_id"], "--out", str(out)], capsys)
    pack = read_pack(out)
    pack["question"] = "Line one\n| pipe\nLine two"
    text = pack_module.render_markdown(pack)
    question_lines = [line for line in text.splitlines() if line.startswith("- Question:")]
    assert question_lines == ["- Question: Line one | pipe Line two"]
    zero_row = next(line for line in text.splitlines() if line.startswith("| zero |"))
    assert "| 0 | 0 |" in zero_row and "missing" not in zero_row


def test_null_warnings_say_not_available_only_without_a_report(seeded, db, tmp_path, capsys):
    out = tmp_path / "pack.json"
    run(["--db", str(db), "--owner", "alice", "--job-id", seeded["job_id"], "--out", str(out)], capsys)
    pack = read_pack(out)
    pack["warnings"] = None
    pack["report_available"] = False
    assert "- not available (no report)" in pack_module.render_markdown(pack).splitlines()
    pack["report_available"] = True
    text = pack_module.render_markdown(pack)
    assert "- none recorded" in text.splitlines() and "not available" not in text.split("## Execution trace")[0].split("## Uncertainty and warnings")[1]


# -- pack version 1.1: as_of, run_metadata, claim_states ----------------------------------------

def rich_job(research_store, owner="alice"):
    """A completed job whose report carries claim states and a not_checked list."""
    base = research_report().model_dump(mode="json")
    base["run_metadata"] = {
        "workflow": {"depth": "quick", "roles": []}, "invocation_count": 4, "max_invocations": 12,
        "cost_usd": None, "cost_basis": "not_measured",
        "not_checked": ["Claim verification is an AI reviewer assessment; claim support is not independently attested."],
    }
    base["claim_states"] = {
        "c1": {"state": "model_reviewed_verified", "reasons": ["reviewer verified"], "evidence_retrieval": {"e1": "retrieved"}},
        "c2": {"state": "downgraded_failed_source", "reasons": ["source retrieval failed"],
               "evidence_retrieval": {"e2": "failed"}},
        "c3": {"state": "unverified", "reasons": ["not reviewed by the model"], "evidence_retrieval": {"e3": "tool_evidence"}},
    }
    job = research_store.create(owner, "Evaluate TCS", ["TCS.NS"], "quick")
    research_store.update(owner, job["id"], status="completed", stage="completed", report=base)
    return job["id"]


def export(db, job_id, out, capsys, *extra):
    return run(["--db", str(db), "--owner", "alice", "--job-id", job_id, "--out", str(out), *extra], capsys)


def test_new_fields_are_forwarded_and_covered_by_the_digest(db, tmp_path, capsys):
    job_id = rich_job(ResearchStore(db))
    out = tmp_path / "pack.json"
    code, _, _ = export(db, job_id, out, capsys)
    assert code == 0
    pack = read_pack(out)
    assert pack["pack_version"] == "1.1" and pack_module.verify_pack(pack)
    assert pack["claim_states"]["c2"]["state"] == "downgraded_failed_source"
    assert pack["run_metadata"]["not_checked"][0].startswith("Claim verification is an AI reviewer")
    assert datetime.fromisoformat(pack["as_of"].replace("Z", "+00:00")).tzinfo is not None


def test_tampering_with_claim_states_fails_verification(db, tmp_path, capsys):
    job_id = rich_job(ResearchStore(db))
    out = tmp_path / "pack.json"
    export(db, job_id, out, capsys)
    tampered = read_pack(out)
    tampered["claim_states"]["c2"]["state"] = "model_reviewed_verified"
    assert not pack_module.verify_pack(tampered)


def test_hand_built_1_0_pack_still_verifies_and_renders(tmp_path):
    body = {
        "pack_version": "1.0", "generated_at": "2026-01-01T00:00:00+00:00",
        "job_id": "j1", "status": "completed", "stage": "completed", "question": "Q", "tickers": ["TCS.NS"],
        "report_available": False, "evidence": None, "source_retrievals": None, "retrieval_counts": None,
        "claims": None, "verified_claim_ids": None, "verification_basis": None, "execution_trace": None,
        "warnings": None, "facts": [], "calculations": [],
        "fact_coverage": {"total": 0, "with_value": 0, "missing": 0, "coverage": None, "missing_reasons": {}},
        "limitations": list(pack_module.LIMITATIONS),
    }
    body["sha256"] = pack_module.pack_digest(body)
    assert pack_module.verify_pack(body)
    body["question"] = "edited"
    assert not pack_module.verify_pack(body)
    body["question"] = "Q"
    text = pack_module.render_markdown(body)
    assert "not recorded in pack version 1.0" in text


def test_markdown_shows_claim_states_and_what_was_not_checked(db, tmp_path, capsys):
    job_id = rich_job(ResearchStore(db))
    out, md = tmp_path / "pack.json", tmp_path / "pack.md"
    code, _, _ = export(db, job_id, out, capsys, "--markdown", str(md))
    assert code == 0
    text = md.read_text(encoding="utf-8")
    assert "| c2 | downgraded_failed_source | source retrieval failed | e2: failed |" in text
    assert "| c1 | model_reviewed_verified | reviewer verified | e1: retrieved |" in text
    assert "- Not checked: Claim verification is an AI reviewer assessment" in text
    assert "Cost: not reported (basis: not_measured)" in text
    assert "Report as_of:" in text
