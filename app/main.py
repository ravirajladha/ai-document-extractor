"""FastAPI app: upload a document, extract structured data, ask questions, export CSV."""
from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Optional

import anthropic
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse

from . import db, llm
from .checks import run_checks
from .schemas import AskResponse, DocType, DocumentSummary, ExtractResponse

load_dotenv()

MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # stays well under the 32 MB API request limit after base64
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

app = FastAPI(title="AI Document Extractor", version="0.1.0")


@app.exception_handler(anthropic.AuthenticationError)
async def _auth_error(request, exc):
    return JSONResponse(status_code=502, content={"detail": "Claude API authentication failed - check ANTHROPIC_API_KEY"})


@app.exception_handler(anthropic.RateLimitError)
async def _rate_limited(request, exc):
    # The SDK already retried twice before raising.
    return JSONResponse(status_code=429, content={"detail": "Claude API rate limit reached, try again shortly"})


@app.exception_handler(anthropic.APIError)
async def _api_error(request, exc):
    return JSONResponse(status_code=502, content={"detail": f"Claude API error: {exc.message}"})


def get_llm_client():
    """Dependency so tests can swap in a fake Anthropic client."""
    return llm.get_client()


async def _read_upload(file: UploadFile) -> tuple[bytes, str]:
    media_type = (file.content_type or "").lower()
    if media_type == "image/jpg":
        media_type = "image/jpeg"
    if media_type not in llm.SUPPORTED_MEDIA_TYPES:
        raise HTTPException(415, f"Unsupported file type '{media_type}'. Use PDF, PNG, JPEG, WEBP or GIF.")
    content = await file.read()
    if not content:
        raise HTTPException(400, "Empty file")
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "File too large (max 20 MB)")
    return content, media_type


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
def health():
    return {"status": "ok", "model": llm.model_name()}


@app.post("/extract", response_model=ExtractResponse)
async def extract(
    file: UploadFile = File(...),
    doc_type: DocType = Form("invoice"),
    client=Depends(get_llm_client),
):
    content, media_type = await _read_upload(file)
    try:
        extraction = llm.extract(client, content, media_type, doc_type)
    except llm.LLMError as e:
        raise HTTPException(422, str(e))

    warnings = run_checks(extraction)
    data = extraction.model_dump()
    saved = db.save_document(
        filename=file.filename or "upload",
        doc_type=doc_type,
        media_type=media_type,
        model=llm.model_name(),
        data=data,
        warnings=warnings,
        content=content,
    )
    return ExtractResponse(
        id=saved["id"],
        filename=file.filename or "upload",
        doc_type=doc_type,
        model=llm.model_name(),
        data=data,
        warnings=warnings,
        needs_review=bool(warnings),
        created_at=saved["created_at"],
    )


@app.post("/ask", response_model=AskResponse)
async def ask(
    question: str = Form(...),
    file: Optional[UploadFile] = File(None),
    document_id: Optional[int] = Form(None),
    client=Depends(get_llm_client),
):
    """Ask about a new upload (`file`) or a previously extracted document (`document_id`)."""
    if file is not None:
        content, media_type = await _read_upload(file)
    elif document_id is not None:
        doc = db.get_document(document_id, with_content=True)
        if doc is None:
            raise HTTPException(404, "Document not found")
        content, media_type = doc["content"], doc["media_type"]
    else:
        raise HTTPException(400, "Provide either a file or a document_id")
    try:
        answer, citations = llm.ask(client, content, media_type, question)
    except llm.LLMError as e:
        raise HTTPException(422, str(e))
    return AskResponse(document_id=document_id, question=question, answer=answer, citations=citations)


@app.get("/documents", response_model=list[DocumentSummary])
def list_documents():
    return [
        DocumentSummary(
            id=d["id"], filename=d["filename"], doc_type=d["doc_type"],
            needs_review=bool(d["warnings"]), created_at=d["created_at"],
        )
        for d in db.list_documents()
    ]


@app.get("/documents/{doc_id}", response_model=ExtractResponse)
def get_document(doc_id: int):
    d = db.get_document(doc_id)
    if d is None:
        raise HTTPException(404, "Document not found")
    return ExtractResponse(needs_review=bool(d["warnings"]), **{k: d[k] for k in ExtractResponse.model_fields if k in d})


def to_csv_rows(doc_type: str, data: dict) -> tuple[list[str], list[list]]:
    """Flatten an extraction to one row per line item (invoice/receipt) or per job (resume)."""
    if doc_type == "invoice":
        header = ["vendor_name", "invoice_number", "invoice_date", "currency",
                  "description", "quantity", "unit_price", "amount", "subtotal", "tax", "total"]
        head = [data.get(k) for k in header[:4]]
        tail = [data.get("subtotal"), data.get("tax"), data.get("total")]
        items = data.get("line_items") or [{}]
        rows = [head + [i.get("description"), i.get("quantity"), i.get("unit_price"), i.get("amount")] + tail for i in items]
    elif doc_type == "receipt":
        header = ["merchant_name", "date", "currency", "description", "amount", "subtotal", "tax", "total", "payment_method"]
        items = data.get("items") or [{}]
        rows = [[data.get("merchant_name"), data.get("date"), data.get("currency"), i.get("description"), i.get("amount"),
                 data.get("subtotal"), data.get("tax"), data.get("total"), data.get("payment_method")] for i in items]
    else:
        header = ["full_name", "email", "phone", "skills", "company", "title", "start", "end"]
        base = [data.get("full_name"), data.get("email"), data.get("phone"), "; ".join(data.get("skills") or [])]
        jobs = data.get("experience") or [{}]
        rows = [base + [j.get("company"), j.get("title"), j.get("start"), j.get("end")] for j in jobs]
    return header, rows


@app.get("/documents/{doc_id}/csv", response_class=PlainTextResponse)
def export_csv(doc_id: int):
    d = db.get_document(doc_id)
    if d is None:
        raise HTTPException(404, "Document not found")
    header, rows = to_csv_rows(d["doc_type"], d["data"])
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    writer.writerows(rows)
    return PlainTextResponse(
        buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="document-{doc_id}.csv"'},
    )
