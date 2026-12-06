"""Claude calls: structured extraction and cited question answering.

* Extraction uses structured outputs (`messages.parse` + a Pydantic model), so
  the response is constrained to our schema and validated by the SDK.
* Q&A uses the Citations feature: the document block has citations enabled
  and each answer sentence comes back with the page range it was drawn from.
  (Citations and structured outputs can't be combined in one request, which is
  why these are two separate calls.)
"""
from __future__ import annotations

import base64
import os
from functools import lru_cache

import anthropic

from .schemas import SCHEMA_FOR_TYPE, Citation, Extraction

DEFAULT_MODEL = "claude-sonnet-5-5"

# Server-side refusal fallback ("default" routing): if a safety classifier
# declines a request, the API retries it on a fallback model within the same
# call. On models without fallback support the request simply runs as-is.
# Set CLAUDE_FALLBACKS=off to disable.
FALLBACK_BETA = "server-side-fallback-2026-07-01"

SUPPORTED_MEDIA_TYPES = {"application/pdf", "image/png", "image/jpeg", "image/webp", "image/gif"}

EXTRACT_SYSTEM = (
    "You extract structured data from business documents. Copy values exactly as "
    "printed; never invent data. Use null for fields that are absent. Dates in "
    "ISO 8601 (YYYY-MM-DD) when the date is unambiguous. Amounts are plain numbers "
    "without currency symbols. Set confidence to 'low' if the document is blurry, "
    "partial, or not the expected type, and explain issues in notes."
)

ASK_SYSTEM = (
    "Answer questions about the provided document using only its contents. "
    "If the document does not contain the answer, say so plainly."
)


class LLMError(RuntimeError):
    """Raised when Claude declines or returns no usable output."""


def model_name() -> str:
    return os.environ.get("ANTHROPIC_MODEL", DEFAULT_MODEL)


@lru_cache(maxsize=1)
def get_client() -> anthropic.Anthropic:
    # Credentials come from the environment (ANTHROPIC_API_KEY or an
    # `ant auth login` profile). The SDK retries 429/5xx twice by default.
    return anthropic.Anthropic()


def _fallback_kwargs() -> dict:
    if os.environ.get("CLAUDE_FALLBACKS", "on") != "off":
        return {"betas": [FALLBACK_BETA], "fallbacks": "default"}
    return {}


def document_block(content: bytes, media_type: str, citations: bool = False) -> dict:
    """Build the content block for a PDF (document) or an image."""
    data = base64.standard_b64encode(content).decode("ascii")
    if media_type == "application/pdf":
        block = {"type": "document", "source": {"type": "base64", "media_type": media_type, "data": data}}
        if citations:
            block["citations"] = {"enabled": True}
        return block
    return {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": data}}


def extract(client, content: bytes, media_type: str, doc_type: str) -> Extraction:
    """Send the document to Claude and return a validated extraction model."""
    schema = SCHEMA_FOR_TYPE[doc_type]
    model = model_name()
    response = client.beta.messages.parse(
        model=model,
        max_tokens=16000,
        system=EXTRACT_SYSTEM,
        messages=[{
            "role": "user",
            "content": [
                document_block(content, media_type),
                {"type": "text", "text": f"Extract the fields of this {doc_type}."},
            ],
        }],
        output_format=schema,
        **_fallback_kwargs(),
    )
    if response.stop_reason == "refusal":
        raise LLMError("The model declined to process this document")
    if response.stop_reason == "max_tokens" or response.parsed_output is None:
        raise LLMError(f"No valid structured output (stop_reason={response.stop_reason})")
    return response.parsed_output


def ask(client, content: bytes, media_type: str, question: str) -> tuple[str, list[Citation]]:
    """Answer a question about one document; returns (answer, page citations)."""
    model = model_name()
    response = client.beta.messages.create(
        model=model,
        max_tokens=16000,
        system=ASK_SYSTEM,
        messages=[{
            "role": "user",
            "content": [document_block(content, media_type, citations=True), {"type": "text", "text": question}],
        }],
        **_fallback_kwargs(),
    )
    if response.stop_reason == "refusal":
        raise LLMError("The model declined to answer")

    answer_parts: list[str] = []
    citations: list[Citation] = []
    for block in response.content:
        if block.type != "text":
            continue  # skip thinking / fallback marker blocks
        answer_parts.append(block.text)
        for c in getattr(block, "citations", None) or []:
            if c.type == "page_location":
                # API page numbers are 1-indexed; end_page_number is exclusive.
                citations.append(Citation(
                    cited_text=c.cited_text,
                    start_page=c.start_page_number,
                    end_page=max(c.start_page_number, c.end_page_number - 1),
                ))
            else:
                citations.append(Citation(cited_text=c.cited_text))
    return "".join(answer_parts).strip(), citations
