"""Generate fictional sample documents into samples/ using reportlab.

    python scripts/make_samples.py

All names, addresses and numbers are made up for demo purposes.
  * sample_invoice.pdf      - a consistent 2-page invoice (totals add up)
  * sample_invoice_bad.pdf  - same layout but the subtotal is wrong on purpose,
                              so the consistency check should flag it
"""
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

OUT = Path(__file__).resolve().parent.parent / "samples"

LINE_ITEMS = [
    ("Website redesign - discovery workshop", 1, 450.00),
    ("Frontend development (hours)", 32, 40.00),
    ("Backend API development (hours)", 24, 45.00),
    ("Cloud hosting setup", 1, 120.00),
    ("Monthly maintenance (3 months)", 3, 80.00),
]


def make_invoice(path: Path, subtotal_override: float | None = None) -> None:
    c = canvas.Canvas(str(path), pagesize=A4)
    w, h = A4

    # Page 1: header, parties, line items
    c.setFont("Helvetica-Bold", 20)
    c.drawString(50, h - 60, "INVOICE")
    c.setFont("Helvetica", 10)
    c.drawString(50, h - 90, "Northwind Pixel Studio (fictional)")
    c.drawString(50, h - 104, "42 Example Lane, Springfield 00000")
    c.drawString(380, h - 90, "Invoice No: NPS-2026-0117")
    c.drawString(380, h - 104, "Invoice Date: 2026-11-03")
    c.drawString(380, h - 118, "Due Date: 2026-12-03")
    c.drawString(50, h - 140, "Bill To: Acme Demo Retail Ltd. (fictional), 7 Sample Road, Gotham 11111")

    y = h - 180
    c.setFont("Helvetica-Bold", 10)
    for x, label in [(50, "Description"), (330, "Qty"), (390, "Unit Price"), (480, "Amount")]:
        c.drawString(x, y, label)
    c.setFont("Helvetica", 10)
    subtotal = 0.0
    for desc, qty, price in LINE_ITEMS:
        y -= 20
        amount = qty * price
        subtotal += amount
        c.drawString(50, y, desc)
        c.drawString(330, y, str(qty))
        c.drawString(390, y, f"{price:,.2f}")
        c.drawString(480, y, f"{amount:,.2f}")
    c.drawString(50, 60, "Continued on page 2")
    c.showPage()

    # Page 2: totals and payment terms (gives /ask something to cite on page 2)
    shown_subtotal = subtotal if subtotal_override is None else subtotal_override
    tax = round(subtotal * 0.10, 2)
    total = round(shown_subtotal + tax, 2)
    c.setFont("Helvetica", 11)
    c.drawString(350, h - 80, f"Subtotal:   USD {shown_subtotal:,.2f}")
    c.drawString(350, h - 98, f"Tax (10%):  USD {tax:,.2f}")
    c.setFont("Helvetica-Bold", 12)
    c.drawString(350, h - 120, f"Total:      USD {total:,.2f}")
    c.setFont("Helvetica", 10)
    c.drawString(50, h - 170, "Payment terms: Net 30. Late payments incur a 1.5% monthly fee.")
    c.drawString(50, h - 186, "Bank transfer to: Example Bank, account 000-000000 (fictional).")
    c.drawString(50, h - 202, "Questions? billing@northwind-pixel.example")
    c.save()


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    make_invoice(OUT / "sample_invoice.pdf")
    make_invoice(OUT / "sample_invoice_bad.pdf", subtotal_override=3500.00)
    print(f"Wrote samples to {OUT}")
