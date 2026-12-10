"""Company overview, settings and health endpoints."""

from __future__ import annotations

import json
import sqlite3

from fastapi import APIRouter, BackgroundTasks, Depends
from pydantic import BaseModel

from .. import config, db
from ..db import row_to_dict
from .deps import get_company, get_conn

router = APIRouter(prefix="/api", tags=["company"])


class CompanyIn(BaseModel):
    name: str
    ticker: str
    cik: str | None = None
    exchange: str | None = None
    industry: str | None = None
    description: str | None = None
    acquire: bool = True  # download filings from SEC EDGAR when a CIK is known
    max_years: int = 10


def _load_in_background(company_id: int, max_years: int) -> None:
    from ..services import company_loader
    conn = db.connect()
    try:
        company_loader.load_company_filings(conn, company_id, max_years=max_years)
    except Exception as exc:  # noqa: BLE001 - recorded on the company row's job
        conn.execute(
            "INSERT INTO ingestion_jobs(job_type, status, payload, error) VALUES "
            "('company_load', 'failed', ?, ?)",
            (json.dumps({"company_id": company_id}), str(exc)[:1000]),
        )
        conn.commit()
    finally:
        conn.close()


@router.get("/companies")
def list_companies(conn: sqlite3.Connection = Depends(get_conn)) -> list[dict]:
    return [row_to_dict(row) for row in db.list_companies(conn)]


@router.post("/companies")
def create_company(payload: CompanyIn, background: BackgroundTasks,
                   conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    company_id = db.seed_company(
        conn, name=payload.name.strip(), ticker=payload.ticker.strip().upper(),
        cik=(payload.cik or "").strip(), exchange=payload.exchange or "NASDAQ",
        industry=payload.industry or "", description=payload.description or "",
    )
    conn.commit()
    row = conn.execute("SELECT * FROM companies WHERE id = ?", (company_id,)).fetchone()
    if payload.acquire and (payload.cik or "").strip():
        # Download and process the filings from the official SEC EDGAR source.
        background.add_task(_load_in_background, company_id, max(1, min(payload.max_years, 20)))
    return row_to_dict(row)


@router.get("/compare")
def compare(company_ids: str, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """Side-by-side fundamentals for two or more companies."""
    ids = [int(part) for part in company_ids.split(",") if part.strip().isdigit()]
    if not ids:
        return {"companies": [], "years": [], "series": []}
    placeholders = ",".join("?" for _ in ids)
    companies = conn.execute(
        f"SELECT * FROM companies WHERE id IN ({placeholders}) ORDER BY id", ids
    ).fetchall()
    series = []
    all_years: set[int] = set()
    for company in companies:
        rows = conn.execute(
            "SELECT metric_name, fiscal_year, value FROM financial_metrics "
            "WHERE company_id = ? AND fiscal_period = 'FY' AND metric_name IN "
            "('revenue', 'gross_profit', 'operating_income', 'net_income', 'operating_cash_flow', 'capex')",
            (company["id"],),
        ).fetchall()
        by_metric: dict[str, dict[int, float]] = {}
        for row in rows:
            by_metric.setdefault(row["metric_name"], {})[row["fiscal_year"]] = row["value"]
            all_years.add(row["fiscal_year"])
        years = sorted(by_metric.get("revenue", {}))
        gross = by_metric.get("gross_profit", {})
        operating = by_metric.get("operating_income", {})
        revenue = by_metric.get("revenue", {})
        series.append({
            "company_id": company["id"],
            "ticker": company["ticker"],
            "name": company["name"],
            "revenue": revenue,
            "gross_margin": {y: gross[y] / revenue[y] for y in years if y in gross and revenue[y]},
            "operating_margin": {y: operating[y] / revenue[y] for y in years if y in operating and revenue[y]},
            "first_year": years[0] if years else None,
            "last_year": years[-1] if years else None,
        })
    return {
        "companies": [row_to_dict(c) for c in companies],
        "years": sorted(all_years),
        "series": series,
    }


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
