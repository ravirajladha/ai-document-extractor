"""Pydantic schemas.

Two kinds of models live here:
  * *Extraction* models - the exact JSON shape Claude must return. They are
    passed to the SDK as structured-output formats, so the API constrains the
    response to the schema and the SDK validates it back into these classes.
  * *API* models - what our own endpoints return (extraction + our checks).
"""
from __future__ import annotations

from typing import Literal, Optional, Union

from pydantic import BaseModel, Field

Confidence = Literal["high", "medium", "low"]


# --- Invoice -----------------------------------------------------------------
class InvoiceLineItem(BaseModel):
    description: str
    quantity: Optional[float] = None
    unit_price: Optional[float] = None
    amount: float = Field(description="Line total as printed on the document")


class InvoiceExtraction(BaseModel):
    vendor_name: str
    vendor_address: Optional[str] = None
    bill_to: Optional[str] = None
    invoice_number: str
    invoice_date: Optional[str] = Field(None, description="ISO 8601 date, YYYY-MM-DD")
    due_date: Optional[str] = Field(None, description="ISO 8601 date, YYYY-MM-DD")
    currency: str = Field(description="ISO 4217 code, e.g. USD, EUR, INR")
    line_items: list[InvoiceLineItem]
    subtotal: Optional[float] = None
    tax: Optional[float] = None
    total: float
    confidence: Confidence = Field(description="Your confidence in the extraction overall")
    notes: list[str] = Field(default_factory=list, description="Anything unreadable or ambiguous")


# --- Receipt -----------------------------------------------------------------
class ReceiptItem(BaseModel):
    description: str
    amount: float


class ReceiptExtraction(BaseModel):
    merchant_name: str
    date: Optional[str] = Field(None, description="ISO 8601 date, YYYY-MM-DD")
    currency: str
    items: list[ReceiptItem]
    subtotal: Optional[float] = None
    tax: Optional[float] = None
    total: float
    payment_method: Optional[str] = None
    confidence: Confidence
    notes: list[str] = Field(default_factory=list)


# --- Resume ------------------------------------------------------------------
class ResumeExperience(BaseModel):
    company: str
    title: str
    start: Optional[str] = None
    end: Optional[str] = Field(None, description="'present' if current role")
    highlights: list[str] = Field(default_factory=list)


class ResumeEducation(BaseModel):
    institution: str
    degree: Optional[str] = None
    year: Optional[str] = None


class ResumeExtraction(BaseModel):
    full_name: str
    email: Optional[str] = None
    phone: Optional[str] = None
    location: Optional[str] = None
    summary: Optional[str] = None
    skills: list[str] = Field(default_factory=list)
    experience: list[ResumeExperience] = Field(default_factory=list)
    education: list[ResumeEducation] = Field(default_factory=list)
    confidence: Confidence
    notes: list[str] = Field(default_factory=list)


DocType = Literal["invoice", "receipt", "resume"]
Extraction = Union[InvoiceExtraction, ReceiptExtraction, ResumeExtraction]

SCHEMA_FOR_TYPE: dict[str, type[BaseModel]] = {
    "invoice": InvoiceExtraction,
    "receipt": ReceiptExtraction,
    "resume": ResumeExtraction,
}


# --- API responses -------------------------------------------------------------
class ExtractResponse(BaseModel):
    id: int
    filename: str
    doc_type: DocType
    model: str
    data: dict
    warnings: list[str]
    needs_review: bool = Field(description="True if any check failed or confidence is low")
    created_at: str


class Citation(BaseModel):
    cited_text: str
    start_page: Optional[int] = None
    end_page: Optional[int] = None


class AskResponse(BaseModel):
    document_id: Optional[int] = None
    question: str
    answer: str
    citations: list[Citation]


class DocumentSummary(BaseModel):
    id: int
    filename: str
    doc_type: DocType
    needs_review: bool
    created_at: str
