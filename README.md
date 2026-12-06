# AI Document Extractor

Upload an invoice, receipt or resume (PDF or image) and get back **validated, structured JSON**, a list of **consistency warnings**, and a way to **ask questions about the document with page citations**. Results are stored in SQLite and can be exported as CSV.

> This is a demo / portfolio project built by **Ravi Raj Ladha** to show how I build LLM document-processing pipelines. It is not a production product and has no real clients; the sample documents are fictional.
> GitHub: https://github.com/ravirajladha · Portfolio: https://attentionisallyouneed.in/

## What it does

| Endpoint | Purpose |
|---|---|
| `POST /extract` | Upload a file + `doc_type` (`invoice` \| `receipt` \| `resume`). Claude reads the PDF/image and returns JSON constrained to a Pydantic schema. Arithmetic checks then flag mismatches (line items vs subtotal, qty x price vs amount, subtotal + tax vs total). |
| `POST /ask` | Ask a question about an uploaded file or a stored `document_id`. Answers come back with the cited text and page numbers (PDFs). |
| `GET /documents` | List stored extractions (with a `needs_review` flag). |
| `GET /documents/{id}` | Full stored extraction. |
| `GET /documents/{id}/csv` | CSV export (one row per line item / receipt item / job). |
| `GET /` | Minimal upload UI (vanilla JS). |

## Architecture

```mermaid
flowchart LR
    U[Browser UI / curl] -->|multipart upload| API[FastAPI app]
    API -->|PDF or image + Pydantic schema| C[Claude API<br/>structured outputs]
    C -->|schema-valid JSON| API
    API --> K[Consistency checks<br/>sums, totals, confidence]
    K --> DB[(SQLite<br/>extraction + file)]
    API -->|question + document, citations on| Q[Claude API<br/>citations]
    Q -->|answer + page ranges| API
    DB --> CSV[CSV export]
```

Key design choices:

- **Structured outputs, not prompt-and-pray.** The Pydantic model is sent as the output format (`messages.parse(output_format=InvoiceExtraction)`), so the response is constrained to the schema and validated back into a typed object. No regex JSON scraping.
- **Trust, but verify.** The model is asked to copy values exactly and report its own confidence; deterministic code then re-checks the arithmetic. Anything off sets `needs_review: true` so a human can look at it.
- **Native PDF input.** PDFs go to Claude as `document` blocks (text + page images), so scanned and digital PDFs both work without a separate OCR step.
- **Citations for Q&A.** `/ask` turns on the Citations feature so every answer points to the exact text and page it came from.
- **Refusal fallback.** Requests opt into the API's server-side fallback (`fallbacks: "default"`) so a rare safety-classifier decline is retried on a fallback model instead of failing. Set `CLAUDE_FALLBACKS=off` to disable.

Code map:

```
app/schemas.py   Pydantic schemas (what Claude must return + API responses)
app/llm.py       Claude calls: extraction (structured outputs) and Q&A (citations)
app/checks.py    Deterministic consistency checks -> warnings
app/db.py        SQLite storage
app/main.py      FastAPI routes + CSV export
static/index.html  Upload UI
scripts/make_samples.py  Generates the fictional sample PDFs in samples/
tests/           Offline tests (Anthropic client is mocked)
```

## Quickstart (local)

Requires Python 3.10+ and Claude API credentials (`ant auth login`, or an `ANTHROPIC_API_KEY` from the Claude Console).

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env               # put your key in .env
python scripts/make_samples.py     # (re)generate samples/*.pdf
uvicorn app.main:app --reload
```

Open http://localhost:8000 for the UI, or http://localhost:8000/docs for the OpenAPI docs.

The default model is `claude-sonnet-5-5`; override it with `ANTHROPIC_MODEL`.

## Quickstart (Docker)

```bash
docker build -t ai-document-extractor .
docker run --rm -p 8000:8000 --env-file .env -v extractor-data:/data ai-document-extractor
```

## curl examples

```bash
# Extract an invoice
curl -s -X POST http://localhost:8000/extract \
  -F "file=@samples/sample_invoice.pdf;type=application/pdf" \
  -F "doc_type=invoice"

# The deliberately broken invoice (subtotal is wrong) -> needs_review: true
curl -s -X POST http://localhost:8000/extract \
  -F "file=@samples/sample_invoice_bad.pdf;type=application/pdf" \
  -F "doc_type=invoice"

# Ask a question about stored document 1
curl -s -X POST http://localhost:8000/ask \
  -F "document_id=1" -F "question=What are the payment terms?"

# List and export
curl -s http://localhost:8000/documents
curl -s http://localhost:8000/documents/1/csv -o invoice-1.csv
```

## Sample output

Illustrative `/extract` response for `samples/sample_invoice_bad.pdf`. The values are what the fictional PDF contains and the warning is what `app/checks.py` produces for them; it is written by hand, not copied from a recorded API call, so wording of fields like `notes` may differ in a live run.

```json
{
  "id": 2,
  "filename": "sample_invoice_bad.pdf",
  "doc_type": "invoice",
  "model": "claude-sonnet-5-5",
  "data": {
    "vendor_name": "Northwind Pixel Studio (fictional)",
    "vendor_address": "42 Example Lane, Springfield 00000",
    "bill_to": "Acme Demo Retail Ltd. (fictional), 7 Sample Road, Gotham 11111",
    "invoice_number": "NPS-2026-0117",
    "invoice_date": "2026-11-03",
    "due_date": "2026-12-03",
    "currency": "USD",
    "line_items": [
      {"description": "Website redesign - discovery workshop", "quantity": 1, "unit_price": 450.0, "amount": 450.0},
      {"description": "Frontend development (hours)", "quantity": 32, "unit_price": 40.0, "amount": 1280.0},
      {"description": "Backend API development (hours)", "quantity": 24, "unit_price": 45.0, "amount": 1080.0},
      {"description": "Cloud hosting setup", "quantity": 1, "unit_price": 120.0, "amount": 120.0},
      {"description": "Monthly maintenance (3 months)", "quantity": 3, "unit_price": 80.0, "amount": 240.0}
    ],
    "subtotal": 3500.0,
    "tax": 317.0,
    "total": 3817.0,
    "confidence": "high",
    "notes": []
  },
  "warnings": ["Line items sum to 3170.00 but subtotal is 3500.00"],
  "needs_review": true,
  "created_at": "2026-12-06T12:00:00+00:00"
}
```

`/ask` response:

```json
{
  "document_id": 1,
  "question": "What are the payment terms?",
  "answer": "Payment is due within 30 days (Net 30), with a 1.5% monthly fee on late payments.",
  "citations": [
    {"cited_text": "Payment terms: Net 30. Late payments incur a 1.5% monthly fee.", "start_page": 2, "end_page": 2}
  ]
}
```

## Tests

```bash
pytest -q
```

The tests never hit the network: a fake Anthropic client is injected via FastAPI dependency overrides. They cover schema validation, the sum check flagging a bad invoice, the `/extract` happy path (including the request sent to Claude), refusal handling, CSV export and citation mapping in `/ask`.

## How I'd adapt this for your documents

1. **Your schema.** Replace or add a Pydantic model in `app/schemas.py` (purchase orders, bank statements, delivery notes, contracts, lab reports...). The extraction call and the API pick it up from `SCHEMA_FOR_TYPE`.
2. **Your business rules.** Add checks in `app/checks.py`: VAT/GST rates, PO number matching, vendor allow-lists, duplicate invoice detection, date sanity.
3. **Accuracy measurement.** Build a small labelled set from 20-50 of your real documents and score field-level accuracy, so prompt or model changes are measured rather than guessed.
4. **Volume and cost.** Use the Message Batches API for overnight bulk runs (about half the price), prompt caching for long shared instructions, and pick the model tier per document type.
5. **Storage and integration.** Swap SQLite for Postgres, files for S3/GCS, and push results to your ERP/accounting tool, Google Sheets or a webhook. Add auth and a review queue for `needs_review` documents.
6. **Classification.** Add an auto-detect step so users don't have to choose the document type.

## License

MIT, see [LICENSE](LICENSE).
