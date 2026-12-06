"""Tests run fully offline: the Anthropic client is replaced by a fake."""
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import llm
from app.checks import run_checks
from app.main import app, get_llm_client
from app.schemas import InvoiceExtraction, ReceiptExtraction

GOOD_INVOICE = {
    "vendor_name": "Northwind Pixel Studio",
    "vendor_address": "42 Example Lane, Springfield 00000",
    "bill_to": "Acme Demo Retail Ltd.",
    "invoice_number": "NPS-2026-0117",
    "invoice_date": "2026-11-03",
    "due_date": "2026-12-03",
    "currency": "USD",
    "line_items": [
        {"description": "Discovery workshop", "quantity": 1, "unit_price": 450.0, "amount": 450.0},
        {"description": "Frontend development (hours)", "quantity": 32, "unit_price": 40.0, "amount": 1280.0},
    ],
    "subtotal": 1730.0,
    "tax": 173.0,
    "total": 1903.0,
    "confidence": "high",
    "notes": [],
}


class FakeMessages:
    """Mimics client.beta.messages.parse / .create and records the calls."""

    def __init__(self, parsed=None, ask_content=None, stop_reason="end_turn"):
        self.parsed, self.ask_content, self.stop_reason = parsed, ask_content or [], stop_reason
        self.calls = []

    def parse(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(stop_reason=self.stop_reason, parsed_output=self.parsed)

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(stop_reason=self.stop_reason, content=self.ask_content)


def fake_client(messages: FakeMessages):
    return SimpleNamespace(beta=SimpleNamespace(messages=messages))


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "test.db"))
    messages = FakeMessages(parsed=InvoiceExtraction(**GOOD_INVOICE))
    app.dependency_overrides[get_llm_client] = lambda: fake_client(messages)
    yield TestClient(app), messages
    app.dependency_overrides.clear()


PDF = ("invoice.pdf", b"%PDF-1.4 fake bytes", "application/pdf")


# --- schema validation ----------------------------------------------------------
def test_invoice_schema_accepts_valid_data():
    inv = InvoiceExtraction(**GOOD_INVOICE)
    assert inv.total == 1903.0 and len(inv.line_items) == 2


def test_invoice_schema_rejects_missing_total_and_bad_confidence():
    bad = {**GOOD_INVOICE, "confidence": "very sure"}
    bad.pop("total")
    with pytest.raises(ValidationError) as exc:
        InvoiceExtraction(**bad)
    fields = {e["loc"][0] for e in exc.value.errors()}
    assert {"total", "confidence"} <= fields


# --- consistency checks -----------------------------------------------------------
def test_good_invoice_has_no_warnings():
    assert run_checks(InvoiceExtraction(**GOOD_INVOICE)) == []


def test_sum_check_flags_bad_invoice():
    bad = InvoiceExtraction(**{**GOOD_INVOICE, "subtotal": 1800.0, "total": 1973.0})
    warnings = run_checks(bad)
    assert any("Line items sum to 1730.00 but subtotal is 1800.00" in w for w in warnings)


def test_line_math_and_total_mismatch_flagged():
    data = {**GOOD_INVOICE, "total": 2500.0}
    data["line_items"] = [dict(GOOD_INVOICE["line_items"][0], amount=500.0), GOOD_INVOICE["line_items"][1]]
    data["subtotal"] = 1780.0
    warnings = run_checks(InvoiceExtraction(**data))
    assert any(w.startswith("Line 1") for w in warnings)
    assert any("but total is 2500.00" in w for w in warnings)


def test_receipt_check_and_low_confidence():
    rec = ReceiptExtraction(merchant_name="Cafe", currency="USD", total=9.0, confidence="low",
                            items=[{"description": "Coffee", "amount": 4.0}, {"description": "Bagel", "amount": 3.0}])
    warnings = run_checks(rec)
    assert any("but total is 9.00" in w for w in warnings)
    assert "Model reported low confidence" in warnings


# --- endpoints --------------------------------------------------------------------
def test_extract_happy_path(api):
    client, messages = api
    res = client.post("/extract", files={"file": PDF}, data={"doc_type": "invoice"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["data"]["invoice_number"] == "NPS-2026-0117"
    assert body["warnings"] == [] and body["needs_review"] is False

    # The request sent to Claude: PDF document block + schema as output format.
    call = messages.calls[0]
    assert call["model"] == llm.model_name()
    assert call["output_format"] is InvoiceExtraction
    assert call["messages"][0]["content"][0]["type"] == "document"

    # Persisted and listed.
    docs = client.get("/documents").json()
    assert [d["id"] for d in docs] == [body["id"]]


def test_extract_rejects_unsupported_type(api):
    client, _ = api
    res = client.post("/extract", files={"file": ("a.txt", b"hi", "text/plain")}, data={"doc_type": "invoice"})
    assert res.status_code == 415


def test_extract_refusal_returns_422(api):
    client, messages = api
    messages.stop_reason = "refusal"
    res = client.post("/extract", files={"file": PDF}, data={"doc_type": "invoice"})
    assert res.status_code == 422


def test_csv_export(api):
    client, _ = api
    doc_id = client.post("/extract", files={"file": PDF}, data={"doc_type": "invoice"}).json()["id"]
    res = client.get(f"/documents/{doc_id}/csv")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/csv")
    lines = res.text.strip().splitlines()
    assert lines[0].startswith("vendor_name,invoice_number")
    assert len(lines) == 3  # header + one row per line item
    assert "Frontend development (hours)" in lines[2]


def test_ask_returns_page_citations(api):
    client, messages = api
    doc_id = client.post("/extract", files={"file": PDF}, data={"doc_type": "invoice"}).json()["id"]
    cite = SimpleNamespace(type="page_location", cited_text="Payment terms: Net 30.",
                           start_page_number=2, end_page_number=3)
    messages.ask_content = [
        SimpleNamespace(type="text", text="Payment is due in 30 days.", citations=[cite]),
    ]
    res = client.post("/ask", data={"document_id": doc_id, "question": "When is payment due?"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["answer"] == "Payment is due in 30 days."
    assert body["citations"] == [{"cited_text": "Payment terms: Net 30.", "start_page": 2, "end_page": 2}]
    assert messages.calls[-1]["messages"][0]["content"][0]["citations"] == {"enabled": True}
