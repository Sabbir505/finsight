"""Company overview, settings and health endpoints."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends

from .. import config
from ..db import row_to_dict
from .deps import get_company, get_conn

router = APIRouter(prefix="/api", tags=["company"])


@router.get("/health")
def health(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    conn.execute("SELECT 1").fetchone()
    return {"status": "ok", "database": str(config.DB_PATH)}


@router.get("/settings")
def settings() -> dict:
    return {
        "model": config.SUBQ_MODEL,
        "api_base_url": config.SUBQ_BASE_URL,
        "api_key_configured": bool(config.SUBQ_API_KEY),
        "context_budget": config.CONTEXT_BUDGET_TOKENS,
        "company": config.NVIDIA_TICKER,
    }


@router.get("/overview")
def overview(company: sqlite3.Row = Depends(get_company),
             conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    company_id = company["id"]

    def scalar(sql: str, params: tuple = ()) -> int:
        row = conn.execute(sql, params).fetchone()
        return int(row[0]) if row and row[0] is not None else 0

    docs = conn.execute(
        "SELECT fiscal_year, page_count FROM documents WHERE company_id = ? AND document_type = '10-K' "
        "ORDER BY fiscal_year", (company_id,)).fetchall()
    years = [d["fiscal_year"] for d in docs if d["fiscal_year"]]
    missing = sorted(set(range(min(years), max(years) + 1)) - set(years)) if years else []

    revenue = conn.execute(
        "SELECT fiscal_year, value, source_page, document_id FROM financial_metrics "
        "WHERE company_id = ? AND metric_name = 'revenue' AND fiscal_period = 'FY' ORDER BY fiscal_year",
        (company_id,)).fetchall()

    def series(metric: str) -> dict[int, float]:
        return {row["fiscal_year"]: row["value"] for row in conn.execute(
            "SELECT fiscal_year, value FROM financial_metrics WHERE company_id = ? "
            "AND metric_name = ? AND fiscal_period = 'FY'", (company_id, metric))}

    gross, operating, net, ocf, capex = (series(m) for m in (
        "gross_profit", "operating_income", "net_income", "operating_cash_flow", "capex"))
    trend = []
    for row in revenue:
        y = row["fiscal_year"]
        rev = row["value"]
        fcf = (ocf[y] - abs(capex[y])) if y in ocf and y in capex else None
        trend.append({
            "fiscal_year": y, "revenue": rev, "source_page": row["source_page"],
            "document_id": row["document_id"],
            "gross_margin": gross[y] / rev if y in gross and rev else None,
            "operating_margin": operating[y] / rev if y in operating and rev else None,
            "net_margin": net[y] / rev if y in net and rev else None,
            "free_cash_flow": fcf,
        })

    events = conn.execute(
        "SELECT id, event_title, event_category, fiscal_year, event_date, source_document_id, "
        "source_page, confidence FROM financial_events WHERE company_id = ? "
        "ORDER BY fiscal_year DESC, id DESC LIMIT 8", (company_id,)).fetchall()
    investigations = conn.execute(
        "SELECT id, title, status, context_tokens, output_tokens, created_at FROM investigations "
        "WHERE company_id = ? ORDER BY id DESC LIMIT 5", (company_id,)).fetchall()

    return {
        "company": row_to_dict(company),
        "coverage": {
            "first_year": min(years) if years else None,
            "last_year": max(years) if years else None,
            "years_covered": len(years),
            "missing_periods": missing,
            "document_count": len(docs),
            "page_count": sum(d["page_count"] or 0 for d in docs),
        },
        "counts": {
            "documents": scalar("SELECT COUNT(*) FROM documents WHERE company_id = ?", (company_id,)),
            "metrics": scalar("SELECT COUNT(*) FROM financial_metrics WHERE company_id = ?", (company_id,)),
            "events": scalar("SELECT COUNT(*) FROM financial_events WHERE company_id = ?", (company_id,)),
            "relationships": scalar("SELECT COUNT(*) FROM event_relationships"),
            "statements": scalar("SELECT COUNT(*) FROM management_statements WHERE company_id = ?", (company_id,)),
            "investigations": scalar("SELECT COUNT(*) FROM investigations WHERE company_id = ?", (company_id,)),
        },
        "revenue_trend": trend,
        "important_events": [row_to_dict(e) for e in events],
        "recent_investigations": [row_to_dict(i) for i in investigations],
    }
