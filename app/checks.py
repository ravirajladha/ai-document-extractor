"""Deterministic checks run *after* the model answers.

LLM extraction is good but not infallible: a digit can be misread, a line
item skipped. Cheap arithmetic checks catch most of those cases and turn them
into human-readable warnings instead of silently wrong data.
"""
from __future__ import annotations

from .schemas import Extraction, InvoiceExtraction, ReceiptExtraction, ResumeExtraction


def _close(a: float, b: float) -> bool:
    """Money comparison: allow 1 cent or 0.5% (rounding on printed invoices)."""
    return abs(a - b) <= max(0.01, 0.005 * max(abs(a), abs(b)))


def check_invoice(inv: InvoiceExtraction) -> list[str]:
    warnings: list[str] = []
    for i, item in enumerate(inv.line_items, start=1):
        if item.quantity is not None and item.unit_price is not None:
            expected = item.quantity * item.unit_price
            if not _close(expected, item.amount):
                warnings.append(
                    f"Line {i} ('{item.description}'): quantity x unit_price = "
                    f"{expected:.2f} but amount is {item.amount:.2f}"
                )
    items_sum = sum(item.amount for item in inv.line_items)
    if inv.subtotal is not None and not _close(items_sum, inv.subtotal):
        warnings.append(
            f"Line items sum to {items_sum:.2f} but subtotal is {inv.subtotal:.2f}"
        )
    base = inv.subtotal if inv.subtotal is not None else items_sum
    if not _close(base + (inv.tax or 0.0), inv.total):
        warnings.append(
            f"Subtotal + tax = {base + (inv.tax or 0.0):.2f} but total is {inv.total:.2f}"
        )
    if not inv.line_items:
        warnings.append("No line items found")
    if inv.invoice_date is None:
        warnings.append("Invoice date missing")
    return warnings


def check_receipt(rec: ReceiptExtraction) -> list[str]:
    warnings: list[str] = []
    items_sum = sum(item.amount for item in rec.items)
    if rec.subtotal is not None:
        if not _close(items_sum, rec.subtotal):
            warnings.append(f"Items sum to {items_sum:.2f} but subtotal is {rec.subtotal:.2f}")
        if not _close(rec.subtotal + (rec.tax or 0.0), rec.total):
            warnings.append(
                f"Subtotal + tax = {rec.subtotal + (rec.tax or 0.0):.2f} but total is {rec.total:.2f}"
            )
    elif rec.items and not _close(items_sum + (rec.tax or 0.0), rec.total):
        warnings.append(f"Items (+tax) sum to {items_sum + (rec.tax or 0.0):.2f} but total is {rec.total:.2f}")
    return warnings


def check_resume(cv: ResumeExtraction) -> list[str]:
    warnings: list[str] = []
    if not cv.email and not cv.phone:
        warnings.append("No contact details (email or phone) found")
    if not cv.experience:
        warnings.append("No work experience entries found")
    return warnings


def run_checks(extraction: Extraction) -> list[str]:
    """Return a list of warnings; the model's own notes and low confidence are included."""
    if isinstance(extraction, InvoiceExtraction):
        warnings = check_invoice(extraction)
    elif isinstance(extraction, ReceiptExtraction):
        warnings = check_receipt(extraction)
    else:
        warnings = check_resume(extraction)
    if extraction.confidence == "low":
        warnings.append("Model reported low confidence")
    warnings.extend(f"Model note: {n}" for n in extraction.notes)
    return warnings
