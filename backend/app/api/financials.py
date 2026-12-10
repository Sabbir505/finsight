"""Financial metrics, events and management statements endpoints."""

from __future__ import annotations

import json
import sqlite3

from fastapi import APIRouter, Depends, HTTPException

from ..db import row_to_dict
from ..services import audit, calculations, contradictions, risk_diff
from .deps import get_company, get_conn

router = APIRouter(prefix="/api", tags=["financials"])


@router.get("/financials")
def financials(conn: sqlite3.Connection = Depends(get_conn),
               company: sqlite3.Row = Depends(get_company)) -> dict:
    rows = conn.execute(
        "SELECT metric_name, metric_category, fiscal_year, value, unit, source_page, "
        "document_id, reporting_basis FROM financial_metrics WHERE company_id = ? "
        "AND fiscal_period = 'FY' ORDER BY metric_name, fiscal_year", (company["id"],)).fetchall()
    series: dict[str, list[dict]] = {}
    for row in rows:
        series.setdefault(row["metric_name"], []).append({
            "fiscal_year": row["fiscal_year"], "value": row["value"], "unit": row["unit"],
            "source_page": row["source_page"], "document_id": row["document_id"],
            "reporting_basis": row["reporting_basis"],
        })
    derived = []
    for row in series.get("revenue", []):
        year = row["fiscal_year"]

        def get(metric: str) -> float | None:
            for item in series.get(metric, []):
                if item["fiscal_year"] == year:
                    return item["value"]
            return None

        revenue = row["value"]
        gross_margin = calculations.gross_margin(get("gross_profit"), revenue)
        operating_margin = calculations.operating_margin(get("operating_income"), revenue)
        net_margin = calculations.net_margin(get("net_income"), revenue)
        fcf = calculations.free_cash_flow(get("operating_cash_flow"),
                                         calculations.normalize_capex(get("capex")))
        derived.append({
            "fiscal_year": year,
            "gross_margin": gross_margin.value,
            "operating_margin": operating_margin.value,
            "net_margin": net_margin.value,
            "free_cash_flow": fcf.value,
            "fcf_margin": calculations.fcf_margin(fcf.value, revenue).value,
        })
    first = series.get("revenue", [None])[0]
    last = series.get("revenue", [None])[-1]
    cagr_value = None
    if first and last and last["fiscal_year"] > first["fiscal_year"]:
        cagr_value = calculations.cagr(first["value"], last["value"],
                                       last["fiscal_year"] - first["fiscal_year"]).value
    return {
        "series": series,
        "derived": derived,
        "revenue_cagr": cagr_value,
        "period_range": [first["fiscal_year"], last["fiscal_year"]] if first and last else None,
    }


@router.get("/financials/quarterly")
def quarterly_financials(conn: sqlite3.Connection = Depends(get_conn),
                         company: sqlite3.Row = Depends(get_company),
                         metric: str = "revenue") -> dict:
    """Quarterly series for one metric, with the reporting basis explicit.

    ``Q1_YTD``..``Q3_YTD`` are the 10-Q figures as filed (year-to-date);
    ``Q1``..``Q4`` are discrete quarters derived from them. ``reporting_basis``
    on every point says which is which, so the two are never mixed silently.
    """
    periods = ("Q1", "Q1_YTD", "Q2", "Q2_YTD", "Q3", "Q3_YTD", "Q4")
    period_rank = {period: rank for rank, period in enumerate(periods)}
    placeholders = ",".join("?" for _ in periods)
    rows = conn.execute(
        f"SELECT fiscal_year, fiscal_period, value, reporting_basis, source_page, period_end "
        f"FROM financial_metrics WHERE company_id = ? AND metric_name = ? "
        f"AND fiscal_period IN ({placeholders})",
        (company["id"], metric, *periods),
    ).fetchall()
    ordered = sorted(rows, key=lambda row: (row["period_end"] or "",
                                            period_rank.get(row["fiscal_period"], 99)))
    points = [{
        "fiscal_year": row["fiscal_year"],
        "fiscal_period": row["fiscal_period"],
        "value": row["value"],
        "reporting_basis": row["reporting_basis"],
        "source_page": row["source_page"],
    } for row in ordered]
    return {
        "metric": metric,
        "company": {"id": company["id"], "ticker": company["ticker"], "name": company["name"]},
        "points": points,
    }


@router.get("/events")
def list_events(conn: sqlite3.Connection = Depends(get_conn),
                company: sqlite3.Row = Depends(get_company),
                category: str | None = None, year: int | None = None) -> list[dict]:
    sql = ("SELECT e.*, d.title AS document_title FROM financial_events e "
           "LEFT JOIN documents d ON d.id = e.source_document_id WHERE e.company_id = ?")
    params: list = [company["id"]]
    if category:
        sql += " AND e.event_category = ?"
        params.append(category)
    if year:
        sql += " AND e.fiscal_year = ?"
        params.append(year)
    sql += " ORDER BY e.fiscal_year, e.id"
    events = []
    for row in conn.execute(sql, params):
        data = row_to_dict(row)
        data["related_metrics"] = json.loads(data["related_metrics"] or "[]")
        data["relationships"] = [row_to_dict(r) for r in conn.execute(
            "SELECT r.*, s.event_title AS source_title, t.event_title AS target_title "
            "FROM event_relationships r JOIN financial_events s ON s.id = r.source_event_id "
            "JOIN financial_events t ON t.id = r.target_event_id "
            "WHERE r.source_event_id = ? OR r.target_event_id = ? ORDER BY r.id",
            (row["id"], row["id"]))]
        events.append(data)
    return events


@router.get("/events/categories")
def event_categories(conn: sqlite3.Connection = Depends(get_conn),
                     company: sqlite3.Row = Depends(get_company)) -> list[dict]:
    rows = conn.execute(
        "SELECT event_category, COUNT(*) AS count FROM financial_events "
        "WHERE company_id = ? GROUP BY event_category ORDER BY count DESC", (company["id"],))
    return [row_to_dict(r) for r in rows]


@router.get("/events/{event_id}")
def get_event(event_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    row = conn.execute("SELECT * FROM financial_events WHERE id = ?", (event_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="event not found")
    data = row_to_dict(row)
    data["related_metrics"] = json.loads(data["related_metrics"] or "[]")
    data["relationships"] = [row_to_dict(r) for r in conn.execute(
        "SELECT * FROM event_relationships WHERE source_event_id = ? OR target_event_id = ?",
        (event_id, event_id))]
    return data


@router.get("/management-statements")
def management_statements(conn: sqlite3.Connection = Depends(get_conn),
                          company: sqlite3.Row = Depends(get_company),
                          category: str | None = None) -> list[dict]:
    sql = ("SELECT s.*, d.fiscal_year, d.title AS document_title FROM management_statements s "
           "JOIN documents d ON d.id = s.document_id WHERE s.company_id = ?")
    params: list = [company["id"]]
    if category:
        sql += " AND s.statement_category = ?"
        params.append(category)
    sql += " ORDER BY d.fiscal_year, s.source_page"
    return [row_to_dict(r) for r in conn.execute(sql, params)]


@router.get("/contradictions")
def contradiction_candidates(conn: sqlite3.Connection = Depends(get_conn),
                             company: sqlite3.Row = Depends(get_company)) -> list[dict]:
    """Deterministic contradiction candidates (no LLM) for one company."""
    return contradictions.generate_candidates(conn, company_id=company["id"])


@router.get("/management-scorecard")
def management_scorecard(conn: sqlite3.Connection = Depends(get_conn),
                         company: sqlite3.Row = Depends(get_company)) -> dict:
    """Promise-vs-outcome scorecard, by category and by fiscal year."""
    return audit.scorecard(conn, company["id"])


@router.get("/risk-changes")
def risk_factor_changes(conn: sqlite3.Connection = Depends(get_conn),
                        company: sqlite3.Row = Depends(get_company)) -> list[dict]:
    """Item 1A sentences added or removed between consecutive 10-Ks."""
    return risk_diff.risk_changes(conn, company["id"])


@router.get("/what-changed")
def what_changed(conn: sqlite3.Connection = Depends(get_conn),
                 company: sqlite3.Row = Depends(get_company)) -> dict:
    """Risk-factor and metric changes between the two most recent 10-Ks."""
    documents = conn.execute(
        "SELECT id, title, document_type, fiscal_year, publication_date FROM documents "
        "WHERE company_id = ? AND document_type = '10-K' "
        "ORDER BY fiscal_year DESC, id DESC LIMIT 2", (company["id"],)).fetchall()
    latest = documents[0] if documents else None
    previous = documents[1] if len(documents) > 1 else None
    result = {
        "latest_document": row_to_dict(latest) if latest else None,
        "previous_document": row_to_dict(previous) if previous else None,
        "risk": {"added": [], "removed": []},
        "metrics": [],
    }
    if latest is None or previous is None:
        return result
    diff = risk_diff.diff_documents(conn, previous["id"], latest["id"])
    result["risk"] = {"added": diff["added"], "removed": diff["removed"]}

    latest_year, previous_year = latest["fiscal_year"], previous["fiscal_year"]
    if latest_year is None or previous_year is None:
        return result
    values: dict[str, dict[int, float]] = {}
    for row in conn.execute(
            "SELECT metric_name, fiscal_year, value FROM financial_metrics "
            "WHERE company_id = ? AND fiscal_period = 'FY' AND fiscal_year IN (?, ?) "
            "ORDER BY metric_name, fiscal_year, id",
            (company["id"], previous_year, latest_year)):
        values.setdefault(row["metric_name"], {}).setdefault(row["fiscal_year"], row["value"])
    for name in sorted(values):
        series = values[name]
        if latest_year not in series:
            continue
        latest_value = series[latest_year]
        previous_value = series.get(previous_year)
        change_pct = None
        if previous_value not in (None, 0):
            change_pct = round((latest_value - previous_value) / abs(previous_value) * 100, 2)
        result["metrics"].append({
            "metric": name, "latest_year": latest_year, "latest_value": latest_value,
            "previous_value": previous_value, "change_pct": change_pct,
        })
    return result
