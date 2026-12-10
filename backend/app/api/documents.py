"""Document explorer, page viewer, full-text search and upload."""

from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse

from ..db import row_to_dict
from ..services import documents as document_service
from .deps import get_company, get_conn

router = APIRouter(prefix="/api/documents", tags=["documents"])

MAX_UPLOAD_BYTES = 200 * 1024 * 1024


async def _read_upload(file: UploadFile, limit: int) -> bytes:
    """Read an upload in chunks, refusing to buffer more than ``limit`` bytes."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise HTTPException(
                status_code=413,
                detail=f"file too large (max {limit // (1024 * 1024)} MB)",
            )
        chunks.append(chunk)
    return b"".join(chunks)


@router.get("")
def list_documents(conn: sqlite3.Connection = Depends(get_conn),
                   company: sqlite3.Row = Depends(get_company),
                   all_companies: bool = False,
                   before: str | None = None) -> list[dict]:
    sql = ("SELECT id, company_id, title, document_type, fiscal_year, fiscal_period, publication_date, "
           "source_url, page_count, accession_number, amendment, extraction_status, created_at "
           "FROM documents")
    clauses: list[str] = []
    params: list = []
    if not all_companies:
        clauses.append("company_id = ?")
        params.append(company["id"])
    if before:
        # ISO dates sort lexicographically: point-in-time replay of the corpus.
        clauses.append("publication_date IS NOT NULL AND publication_date <= ?")
        params.append(before)
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY fiscal_year DESC, id DESC"
    rows = conn.execute(sql, params).fetchall()
    return [row_to_dict(r) for r in rows]


@router.get("/search")
def search(q: str, limit: int = 20, conn: sqlite3.Connection = Depends(get_conn)) -> list[dict]:
    if not q.strip():
        return []
    try:
        return [row_to_dict(r) for r in document_service.search_pages(conn, q, limit)]
    except sqlite3.OperationalError as exc:
        raise HTTPException(status_code=400, detail=f"invalid search query: {exc}") from exc


@router.get("/{document_id}")
def get_document(document_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    row = conn.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="document not found")
    pages = conn.execute(
        "SELECT page_number, section_heading, LENGTH(extracted_text) AS text_length "
        "FROM document_pages WHERE document_id = ? ORDER BY page_number", (document_id,)).fetchall()
    data = row_to_dict(row)
    data["pages"] = [row_to_dict(p) for p in pages]
    return data


@router.get("/{document_id}/pages/{page_number}")
def get_page(document_id: int, page_number: int,
             conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    row = document_service.find_page(document_id, page_number, conn)
    if row is None:
        raise HTTPException(status_code=404, detail="page not found")
    return row_to_dict(row)


@router.get("/{document_id}/file")
def get_document_file(document_id: int, conn: sqlite3.Connection = Depends(get_conn)):
    row = conn.execute("SELECT local_path FROM documents WHERE id = ?", (document_id,)).fetchone()
    if row is None or not row["local_path"] or not Path(row["local_path"]).exists():
        raise HTTPException(status_code=404, detail="document file not available")
    return FileResponse(row["local_path"], media_type="application/pdf",
                        filename=Path(row["local_path"]).name)


@router.post("/upload")
async def upload_document(
    file: UploadFile = File(...),
    title: str = Form("Uploaded document"),
    fiscal_year: int | None = Form(None),
    document_type: str = Form("upload"),
    company_id: int | None = Form(None),
    new_company_name: str | None = Form(None),
    new_company_ticker: str | None = Form(None),
    conn: sqlite3.Connection = Depends(get_conn),
    company: sqlite3.Row = Depends(get_company),
) -> dict:
    if not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="only PDF uploads are supported")
    payload = await _read_upload(file, MAX_UPLOAD_BYTES)
    target = company
    if company_id is not None:
        target = conn.execute("SELECT * FROM companies WHERE id = ?", (company_id,)).fetchone()
        if target is None:
            raise HTTPException(status_code=404, detail="company not found")
    elif new_company_name and new_company_ticker:
        from .. import db
        new_id = db.seed_company(conn, name=new_company_name.strip(),
                                 ticker=new_company_ticker.strip().upper(), cik="")
        conn.commit()
        target = conn.execute("SELECT * FROM companies WHERE id = ?", (new_id,)).fetchone()
    with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
        tmp.write(payload)
        tmp_path = Path(tmp.name)
    try:
        document_id, status = document_service.ingest_pdf(
            conn, target["id"], tmp_path, title=title,
            document_type=document_type, fiscal_year=fiscal_year,
        )
        if document_id is None:
            raise HTTPException(status_code=422, detail=f"upload rejected: {status}")
        # move the file into the filings directory for persistence
        from .. import config
        dest = config.FILINGS_DIR / f"upload_{document_id}.pdf"
        dest.write_bytes(payload)
        conn.execute("UPDATE documents SET local_path = ? WHERE id = ?", (str(dest), document_id))
        conn.commit()
        return {"document_id": document_id, "status": status,
                "company_id": target["id"], "company": target["ticker"]}
    finally:
        tmp_path.unlink(missing_ok=True)
