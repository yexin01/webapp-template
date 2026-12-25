"""The export's answer in the API contract (CSV-03): a file, documented as ``text/csv``, and how the response checker
(``tests/openapi_contract.py``) holds it to that."""

from __future__ import annotations

from typing import Any

from tests.openapi_contract import Contract, Record

DOCUMENT: dict[str, Any] = {
    "paths": {
        "/api/v1/exports/{kind}": {
            "get": {"responses": {"200": {"content": {"text/csv": {"schema": {"type": "string", "maxLength": 9}}}}}}
        }
    }
}


def answered(body: bytes) -> list[str]:
    record = Record("GET", "/api/v1/exports/things", 200, "text/csv; charset=utf-8", body)
    return Contract(DOCUMENT).conformance(record)


def test_a_csv_answer_is_utf_8_text() -> None:
    assert answered("\ufeffa,b\r\n".encode()) == []
    assert answered(b"\xff\xfe") == ["GET /api/v1/exports/{kind} -> 200: the body is not UTF-8"]
    assert answered(b"too long for this") != []


def test_the_committed_document_declares_every_export_as_a_csv_file_with_its_name() -> None:
    contract = Contract()
    exports = [op for op in contract.operations if "/exports/{kind}" in op.template]

    assert len(exports) == 2
    for operation in exports:
        answer = operation.spec["responses"]["200"]
        assert answer["content"] == {"text/csv": {"schema": {"type": "string"}}}
        assert answer["headers"]["Content-Disposition"]["required"] is True
        assert "Link" in answer["headers"]
