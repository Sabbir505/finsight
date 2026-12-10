"""Deterministic contradiction candidates.

Surfaces pairs of claims in the database that disagree, without any LLM:

  metric_restatement   the same (company, metric, fiscal year, period) is
                       stored more than once with different values, e.g. a
                       different XBRL tag or reporting basis.
  statement_vs_outcome a management statement implies growth ("record",
                       "grew", "expanded", "increased", "strong demand") but
                       the next fiscal year's revenue or operating margin
                       moved the other way.

Candidates are leads for a human (or an investigation), not verdicts: a
restatement can be a legitimate accounting-policy change, and a statement
can be about a segment rather than the whole company. That uncertainty is
recorded in ``could_be_legitimate`` and in the explanation. Metrics are
grouped by fiscal period as well as year, so a quarterly figure is never
compared with an annual one.

Risk-factor churn (comparing risk sections across filings) is deliberately
out of scope: it needs section-level diffs, not row-level data.
TODO: add risk-factor churn once document_pages section diffs are available.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3

GROWTH_KEYWORDS = ("record", "grew", "growth", "expanded", "strong demand", "increased")
_GROWTH_RE = re.compile(r"\b(?:record|grew|growth|expanded|increased)\b|strong\s+demand", re.IGNORECASE)


def _relative_difference(a: float, b: float) -> float:
    base = max(abs(a), abs(b))
    return 0.0 if base == 0 else abs(a - b) / base


def _same_value(a: float, b: float) -> bool:
    return abs(a - b) <= max(1e-9, max(abs(a), abs(b)) * 1e-9)


def _format_value(value: float) -> str:
    return f"{value:,.6g}"


def _candidate_id(kind: str, *parts: object) -> str:
    digest = hashlib.sha1("|".join(str(part) for part in parts).encode("utf-8")).hexdigest()[:12]
    return f"{kind}:{digest}"


def _metric_claim(row: sqlite3.Row) -> str:
    bits = [f"FY{row['fiscal_year']} {row['metric_name']} = "
            f"{_format_value(row['value'])} {row['unit']} ({row['reporting_basis']}"]
    if row["source_xbrl_tag"]:
        bits.append(f", tag {row['source_xbrl_tag']}")
    if row["source_page"]:
        bits.append(f", p. {row['source_page']}")
    bits.append(")")
    return "".join(bits)


def find_metric_restatements(conn: sqlite3.Connection,
                             company_id: int | None = None) -> list[dict]:
    """Pairs of metric rows for the same company/metric/year/period with different values."""
    sql = (
        "SELECT m.id, m.company_id, m.metric_name, m.fiscal_year, m.fiscal_period, m.value, "
        "m.unit, m.reporting_basis, m.source_xbrl_tag, m.source_page, m.document_id, c.ticker "
        "FROM financial_metrics m JOIN companies c ON c.id = m.company_id"
    )
    params: list = []
    if company_id is not None:
        sql += " WHERE m.company_id = ?"
        params.append(company_id)
    sql += " ORDER BY m.company_id, m.metric_name, m.fiscal_year, m.fiscal_period, m.id"

    groups: dict[tuple, list[sqlite3.Row]] = {}
    for row in conn.execute(sql, params):
        key = (row["company_id"], row["metric_name"], row["fiscal_year"], row["fiscal_period"])
        groups.setdefault(key, []).append(row)

    candidates: list[dict] = []
    for (company, metric, year, period), rows in sorted(groups.items()):
        for i, first in enumerate(rows):
            for second in rows[i + 1:]:
                if _same_value(first["value"], second["value"]):
                    continue
                difference = _relative_difference(first["value"], second["value"])
                severity = "high" if difference > 0.01 else "low"
                candidates.append({
                    "id": _candidate_id("metric_restatement", company, metric, year,
                                        period, first["id"], second["id"]),
                    "contradiction_type": "metric_restatement",
                    "severity": severity,
                    "claim_a": _metric_claim(first),
                    "claim_b": _metric_claim(second),
                    "explanation": (
                        f"Two rows for {first['ticker']} {metric} FY{year} {period} disagree by "
                        f"{difference * 100:.2f}% (rows {first['id']} and {second['id']}). "
                        "This may be a legitimate restatement or accounting-policy change, "
                        "but the difference must be explained."
                    ),
                    "could_be_legitimate": True,
                    "company_id": company,
                    "source_document_id": first["document_id"],
                    "source_page": first["source_page"],
                })
    return candidates


def _annual_metric(conn: sqlite3.Connection, company_id: int, metric: str) -> dict[int, float]:
    """First stored annual value per fiscal year (lowest row id wins)."""
    rows = conn.execute(
        "SELECT fiscal_year, value FROM financial_metrics "
        "WHERE company_id = ? AND metric_name = ? AND fiscal_period = 'FY' "
        "AND value IS NOT NULL ORDER BY fiscal_year, id",
        (company_id, metric),
    )
    series: dict[int, float] = {}
    for row in rows:
        series.setdefault(row["fiscal_year"], row["value"])
    return series


def find_statement_vs_outcome(conn: sqlite3.Connection,
                              company_id: int | None = None) -> list[dict]:
    """Statements that imply growth while the next fiscal year moved the other way."""
    sql = (
        "SELECT s.id, s.company_id, s.document_id, s.statement_text, s.statement_category, "
        "s.source_page, d.fiscal_year, c.ticker "
        "FROM management_statements s "
        "JOIN documents d ON d.id = s.document_id "
        "JOIN companies c ON c.id = s.company_id "
        "WHERE d.fiscal_year IS NOT NULL"
    )
    params: list = []
    if company_id is not None:
        sql += " AND s.company_id = ?"
        params.append(company_id)
    sql += " ORDER BY s.company_id, s.document_id, s.source_page, s.id"

    cached: dict[tuple[int, str], dict[int, float]] = {}

    def series(company: int, metric: str) -> dict[int, float]:
        key = (company, metric)
        if key not in cached:
            cached[key] = _annual_metric(conn, company, metric)
        return cached[key]

    candidates: list[dict] = []
    for row in conn.execute(sql, params):
        if not _GROWTH_RE.search(row["statement_text"] or ""):
            continue
        anchor = row["fiscal_year"]
        revenue = series(row["company_id"], "revenue")
        next_years = sorted(year for year in revenue if year > anchor)
        if anchor not in revenue or not next_years:
            continue
        next_year = next_years[0]
        previous_value, current_value = revenue[anchor], revenue[next_year]
        if previous_value == 0:
            continue
        revenue_change = (current_value - previous_value) / abs(previous_value)

        claim_b = None
        explanation = None
        if revenue_change < 0:
            claim_b = f"FY{next_year} revenue changed {revenue_change * 100:+.1f}%"
            explanation = (
                f"Management statement implies growth, but {row['ticker']} revenue fell from "
                f"{_format_value(previous_value)} in FY{anchor} to {_format_value(current_value)} "
                f"in FY{next_year} ({revenue_change * 100:+.1f}%). The statement may refer to a "
                "segment, a different period, or an expectation that did not materialize."
            )
        else:
            income = series(row["company_id"], "operating_income")
            if anchor in income and next_year in income:
                previous_margin = income[anchor] / previous_value
                current_margin = income[next_year] / current_value
                if current_margin < previous_margin:
                    claim_b = (f"FY{next_year} operating margin changed "
                               f"{(current_margin - previous_margin) * 100:+.1f}pp")
                    explanation = (
                        f"Management statement implies growth, but {row['ticker']} operating margin "
                        f"fell from {previous_margin * 100:.1f}% in FY{anchor} to "
                        f"{current_margin * 100:.1f}% in FY{next_year}. The statement may refer to "
                        "a segment, a different period, or an expectation that did not materialize."
                    )
        if claim_b is None:
            continue
        candidates.append({
            "id": _candidate_id("statement_vs_outcome", row["id"], claim_b),
            "contradiction_type": "statement_vs_outcome",
            "severity": "medium",
            "claim_a": (row["statement_text"] or "")[:300],
            "claim_b": claim_b,
            "explanation": explanation,
            "could_be_legitimate": False,
            "company_id": row["company_id"],
            "source_document_id": row["document_id"],
            "source_page": row["source_page"],
        })
    return candidates


def generate_candidates(conn: sqlite3.Connection, company_id: int | None = None) -> list[dict]:
    """All deterministic contradiction candidates, ordered deterministically."""
    candidates = find_metric_restatements(conn, company_id) + find_statement_vs_outcome(conn, company_id)
    return sorted(candidates, key=lambda item: (item["company_id"], item["contradiction_type"], item["id"]))
