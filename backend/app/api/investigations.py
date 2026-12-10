"""Investigation endpoints: create (async), list, detail, report export."""

from __future__ import annotations

import json
import sqlite3

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import FileResponse

from .. import db
from ..db import row_to_dict
from ..schemas import InvestigationRequest
from ..services import investigations, reports
from .deps import get_company, get_conn

router = APIRouter(prefix="/api/investigations", tags=["investigations"])


def _run_in_background(investigation_id: int, budget: int | None) -> None:
    conn = db.connect()
    try:
        investigations.run_investigation(conn, investigation_id, budget)
    except Exception:  # noqa: BLE001 - the failure is recorded on the investigation row
        pass
    finally:
        conn.close()


@router.post("")
def create_investigation(request: InvestigationRequest, background: BackgroundTasks,
                         conn: sqlite3.Connection = Depends(get_conn),
                         company: sqlite3.Row = Depends(get_company)) -> dict:
    company_ids = request.company_ids or [company["id"]]
    valid = {row["id"] for row in conn.execute(
        f"SELECT id FROM companies WHERE id IN ({','.join('?' for _ in company_ids)})",
        company_ids)}
    unknown = [cid for cid in company_ids if cid not in valid]
    if unknown:
        raise HTTPException(status_code=400, detail=f"unknown company ids: {unknown}")
    investigation_id = investigations.create_investigation(
        conn, company_ids, request.question, request.title)
    background.add_task(_run_in_background, investigation_id, request.context_budget)
    return {"investigation_id": investigation_id, "status": "pending"}


@router.get("")
def list_investigations(conn: sqlite3.Connection = Depends(get_conn),
                        company: sqlite3.Row = Depends(get_company)) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM investigations WHERE company_id = ? ORDER BY id DESC",
        (company["id"],)).fetchall()
    return [row_to_dict(r) for r in rows]


@router.get("/{investigation_id}")
def get_investigation(investigation_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    row = conn.execute("SELECT * FROM investigations WHERE id = ?", (investigation_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="investigation not found")
    messages = conn.execute(
        "SELECT id, role, content, created_at FROM investigation_messages "
        "WHERE investigation_id = ? ORDER BY id", (investigation_id,)).fetchall()
    assistant = conn.execute(
        "SELECT structured_response FROM investigation_messages WHERE investigation_id = ? "
        "AND role = 'assistant' ORDER BY id DESC LIMIT 1", (investigation_id,)).fetchone()
    evidence = conn.execute(
        "SELECT e.*, d.title AS document_title FROM evidence_references e "
        "LEFT JOIN documents d ON d.id = e.document_id "
        "WHERE e.investigation_id = ? ORDER BY e.claim_id, e.id", (investigation_id,)).fetchall()
    calculations = conn.execute(
        "SELECT * FROM calculation_records WHERE investigation_id = ? ORDER BY id",
        (investigation_id,)).fetchall()
    context_run = conn.execute(
        "SELECT * FROM context_runs WHERE investigation_id = ? ORDER BY id DESC LIMIT 1",
        (investigation_id,)).fetchone()
    context_data = row_to_dict(context_run) if context_run else None
    if context_data and context_data.get("sources_meta"):
        context_data["sources_meta"] = json.loads(context_data["sources_meta"])
    if context_data and context_data.get("reporting_periods"):
        context_data["reporting_periods"] = json.loads(context_data["reporting_periods"])
    return {
        "investigation": row_to_dict(row),
        "messages": [row_to_dict(m) for m in messages],
        "response": json.loads(assistant["structured_response"]) if assistant and assistant["structured_response"] else None,
        "evidence": [row_to_dict(e) for e in evidence],
        "calculations": [row_to_dict(c) for c in calculations],
        "context_run": context_data,
    }


@router.get("/{investigation_id}/report.pdf")
def get_report(investigation_id: int, conn: sqlite3.Connection = Depends(get_conn)):
    try:
        path = reports.generate_report_pdf(conn, investigation_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(str(path), media_type="application/pdf", filename=path.name)
