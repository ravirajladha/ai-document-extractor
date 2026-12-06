"""Tiny SQLite persistence layer (stdlib only).

The uploaded file is stored alongside the extraction so /ask can be run later
against a saved document by id. For production you'd keep blobs in object
storage (S3/GCS) and only the key here.
"""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    filename    TEXT NOT NULL,
    doc_type    TEXT NOT NULL,
    media_type  TEXT NOT NULL,
    model       TEXT NOT NULL,
    data_json   TEXT NOT NULL,
    warnings    TEXT NOT NULL,
    content     BLOB NOT NULL,
    created_at  TEXT NOT NULL
);
"""


def db_path() -> str:
    # Read on every call so tests can point DB_PATH at a temp file.
    return os.environ.get("DB_PATH", "data/documents.db")


@contextmanager
def connect():
    path = db_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute(SCHEMA)
        yield conn
        conn.commit()
    finally:
        conn.close()


def save_document(*, filename, doc_type, media_type, model, data, warnings, content) -> dict:
    created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO documents (filename, doc_type, media_type, model, data_json, warnings, content, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (filename, doc_type, media_type, model, json.dumps(data), json.dumps(warnings), content, created_at),
        )
        return {"id": cur.lastrowid, "created_at": created_at}


def _row_to_dict(row: sqlite3.Row, with_content: bool = False) -> dict:
    doc = {
        "id": row["id"],
        "filename": row["filename"],
        "doc_type": row["doc_type"],
        "media_type": row["media_type"],
        "model": row["model"],
        "data": json.loads(row["data_json"]),
        "warnings": json.loads(row["warnings"]),
        "created_at": row["created_at"],
    }
    if with_content:
        doc["content"] = row["content"]
    return doc


def list_documents() -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, filename, doc_type, media_type, model, data_json, warnings, created_at"
            " FROM documents ORDER BY id DESC"
        ).fetchall()
    return [_row_to_dict(r) for r in rows]


def get_document(doc_id: int, with_content: bool = False) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
    return _row_to_dict(row, with_content) if row else None
