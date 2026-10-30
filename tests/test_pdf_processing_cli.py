import hashlib
import json
import os
import stat

import pytest

from scripts.ops import preprocess_pdf as cli


def success(body, **kwargs):
    return {"status": "needs_review", "original_sha256": "a" * 64,
            "derived_sha256": "b" * 64, "ocr_sha256": "c" * 64,
            "derived_pdf": b"derived", "page_map": [{"original_page": 1, "derived_page": 1}],
            "ocr_candidates": [{"page": 1, "text": "123", "status": "needs_review"}],
            "warnings": ["review required"]}


def test_private_outputs_and_password_never_persisted(tmp_path, monkeypatch, capsys):
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF-synthetic")
    out = tmp_path / "private"
    secret = "a synthetic secret"
    received = []
    def preprocess(body, **kwargs):
        received.append(kwargs["password"])
        return success(body, **kwargs)
    monkeypatch.setattr(cli, "preprocess_pdf", preprocess)
    monkeypatch.setattr(cli.getpass, "getpass", lambda _: secret)
    assert cli.main(["--input", str(source), "--output-directory", str(out), "--decrypt", "--ocr"]) == 0
    assert received == [secret]
    assert stat.S_IMODE(out.stat().st_mode) == 0o700
    assert {p.name for p in out.iterdir()} == {"original.pdf", "derived.pdf", "ocr-review.json", "manifest.json"}
    for path in out.iterdir():
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert secret.encode() not in path.read_bytes()
    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["page_map"][0]["original_page"] == 1
    assert manifest["ocr_original_pages"] == [1]
    assert manifest["ocr_review_file_sha256"] == hashlib.sha256((out / "ocr-review.json").read_bytes()).hexdigest()
    output = capsys.readouterr()
    assert secret not in output.out + output.err
    assert str(tmp_path) not in output.out + output.err


def test_existing_file_is_not_overwritten_and_partial_files_removed(tmp_path, monkeypatch):
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF-synthetic")
    out = tmp_path / "private"
    out.mkdir(mode=0o700)
    (out / "derived.pdf").write_bytes(b"do not overwrite")
    monkeypatch.setattr(cli, "preprocess_pdf", success)
    assert cli.main(["--input", str(source), "--output-directory", str(out), "--repair"]) == 1
    assert (out / "derived.pdf").read_bytes() == b"do not overwrite"
    assert not (out / "original.pdf").exists()


def test_needs_action_does_not_write_sensitive_inputs(tmp_path, monkeypatch, capsys):
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF-synthetic")
    out = tmp_path / "private"
    monkeypatch.setattr(cli, "preprocess_pdf", lambda *a, **kw: {"status": "needs_action", "reason": "unsafe detail"})
    assert cli.main(["--input", str(source), "--output-directory", str(out), "--repair"]) == 1
    assert not out.exists()
    assert "unsafe detail" not in capsys.readouterr().out


def test_rejects_insecure_output_directory(tmp_path, monkeypatch):
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF-synthetic")
    out = tmp_path / "public"
    out.mkdir()
    os.chmod(out, 0o755)
    monkeypatch.setattr(cli, "preprocess_pdf", success)
    assert cli.main(["--input", str(source), "--output-directory", str(out), "--repair"]) == 1
    assert not list(out.iterdir())


def test_insecure_password_prompt_is_rejected(tmp_path, monkeypatch, capsys):
    import warnings
    def unsafe_prompt(_):
        warnings.warn("Password input may be echoed", cli.getpass.GetPassWarning)
    monkeypatch.setattr(cli.getpass, "getpass", unsafe_prompt)
    assert cli.main(["--input", str(tmp_path / "source.pdf"), "--output-directory", str(tmp_path / "out"), "--decrypt"]) == 1
    assert "secure password input is unavailable" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_page_selection_requires_ocr(tmp_path):
    with pytest.raises(SystemExit):
        cli.main(["--input", str(tmp_path / "source.pdf"), "--output-directory", str(tmp_path / "out"),
                  "--repair", "--pages", "1"])
