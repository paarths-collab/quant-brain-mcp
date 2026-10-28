"""Exercise the actual PDF extraction subprocess with a generated public fixture.

No issuer documents, private files, network calls or mocked parser are involved.
This covers the optional PDF dependencies that the text-only unit tests bypass.
"""
import base64
from io import BytesIO

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from core.filing_service import FilingService, inspect_filings


def statement_pdf(*, encrypted=False):
    writer = PdfWriter()
    page = writer.add_blank_page(width=720, height=800)
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Courier"),
    })
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)}),
    })
    lines = [
        "Demo Corp",
        "Consolidated Statement of Profit and Loss",
        "For the year ended 31st March, 2025",
        "INR in crore",
        "Notes".ljust(42) + "2024-25".center(20) + "2023-24".center(20),
        "Revenue from Operations".ljust(42) + "120".center(20) + "100".center(20),
    ]
    commands = ["BT /F1 10 Tf 40 740 Td 16 TL"]
    for index, line in enumerate(lines):
        if index:
            commands.append("T*")
        commands.append(f"({line}) Tj")
    commands.append("ET")
    stream = DecodedStreamObject()
    stream.set_data("\n".join(commands).encode("ascii"))
    page[NameObject("/Contents")] = writer._add_object(stream)
    if encrypted:
        writer.encrypt("synthetic-test-password")
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def document(body, pages=None):
    value = {
        "market": "IN", "entity_id": "IN:DEMO", "entity_name": "Demo Corp",
        "content_base64": base64.b64encode(body).decode("ascii"),
        "available_at": "2025-05-01T00:00:00Z",
    }
    if pages is not None:
        value["pages"] = pages
    return value


@pytest.mark.parametrize("pages", [None, [1]])
def test_real_pdf_worker_to_saved_evidence(tmp_path, pages):
    service = FilingService(tmp_path / "facts.sqlite3")
    result = service.analyze(
        "demo-owner", [document(statement_pdf(), pages)],
        question="How did revenue change from FY2024 to FY2025?",
        as_of="2025-06-01T00:00:00Z",
    )
    assert result["answers"][0]["status"] == "computed"
    facts = sorted(result["facts"], key=lambda fact: fact["period_end"])
    assert [fact["value"] for fact in facts] == ["100", "120"]
    assert all(fact["source_locator"].startswith("pdf:page=1;line=") for fact in facts)
    assert all(fact["scale"] == "crore" and fact["extraction_status"] == "unverified" for fact in facts)
    growth = next(item for item in result["calculations"] if item["operation"] == "pct_change")
    assert growth["value"] == "20"
    saved = service.store.get_run("demo-owner", result["job_id"])
    assert saved["report"] == result["report"]
    assert service.store.get_run("other-owner", result["job_id"]) is None


def test_encrypted_pdf_does_not_produce_partial_facts():
    result = inspect_filings(
        [document(statement_pdf(encrypted=True), [1])],
        question="How did revenue change from FY2024 to FY2025?",
    )
    assert result["answers"][0]["status"] == "refused"
    assert result["facts"] == []
    assert result["calculations"] == []
