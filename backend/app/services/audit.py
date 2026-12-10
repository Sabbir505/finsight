"""Management-accountability auditing for forward-looking statements.

A statement is only scored when a later filing provides the numbers to check
it against. The deterministic pass compares direction words ("grew",
"expanded", "strong" vs "declined", "compressed") with the linked metric
change between the statement's expected year and the year before. An optional
``judge`` callable - an LLM in production, a fake in tests - can adjudicate the
same evidence packet with more nuance; it is dependency-injected so this
module never needs the network.

Outcomes are persisted on ``management_statements`` so the scorecard can
aggregate them per company, category and fiscal year:

  realized / partially / missed / reversed / not_evaluable

``scorecard`` reports hit rate and optimism bias (misses minus hits, positive
means management over-promised) plus a per-year calibration profile.
"""

from __future__ import annotations

import re
import sqlite3

from . import statements as statement_service

OUTCOMES = ("realized", "partially", "missed", "reversed", "not_evaluable")
STATUSES = OUTCOMES + ("pending",)
MATERIAL_CHANGE = 0.05  # a 5% one-year move counts as a full hit
PAGE_LIMIT = 3000

_UP_RE = re.compile(
    r"\b(?:grew|grow(?:th|ing)?|increas(?:e|ed|ing)|expand(?:ed|ing)?|strong(?:er)?|"
    r"record|improv(?:e|ed|ing)|higher|ris(?:e|ing)|accelerat\w*)\b", re.I)
_DOWN_RE = re.compile(
    r"\b(?:declin(?:e|ed|ing)|decreas(?:e|ed|ing)|compress(?:ed|ion|ing)?|fell|"
    r"fall(?:ing)?|lower|weak(?:er)?|contract(?:ed|ing|ion)?|slow(?:ed|ing)?)\b", re.I)

# Status values written by earlier versions of the schema.
_LEGACY_STATUS = {"fulfilled": "realized", "delayed": "partially",
                  "contradicted": "missed"}


def _field(statement, key: str, default=None):
    """Read a column from a sqlite3.Row or a plain dict."""
    try:
        value = statement[key]
    except (KeyError, IndexError):
        return default
    return default if value is None else value


def _direction(text: str) -> str | None:
    up = _UP_RE.search(text or "")
    down = _DOWN_RE.search(text or "")
    if up and down:  # a mixed claim ("grew but margins declined") is not testable
        return None
    if up:
        return "up"
    if down:
        return "down"
    return None


def _document_fiscal_year(conn: sqlite3.Connection, statement) -> int | None:
    year = _field(statement, "document_fiscal_year") or _field(statement, "fiscal_year")
    if year is not None:
        return int(year)
    document_id = _field(statement, "document_id")
    if document_id is None:
        return None
    row = conn.execute("SELECT fiscal_year FROM documents WHERE id = ?",
                       (document_id,)).fetchone()
    return row["fiscal_year"] if row else None


def _statement_expected_year(conn: sqlite3.Connection, statement) -> int | None:
    return statement_service.expected_year(
        _field(statement, "expected_period"), _document_fiscal_year(conn, statement))


def metric_series(conn: sqlite3.Connection, company_id: int,
                  metric_names: list[str]) -> dict[str, dict[int, float]]:
    """First stored annual value per metric and fiscal year (lowest row id wins)."""
    if not metric_names:
        return {}
    placeholders = ",".join("?" for _ in metric_names)
    rows = conn.execute(
        "SELECT metric_name, fiscal_year, value FROM financial_metrics "
        f"WHERE company_id = ? AND fiscal_period = 'FY' AND value IS NOT NULL "
        f"AND metric_name IN ({placeholders}) ORDER BY metric_name, fiscal_year, id",
        (company_id, *metric_names),
    )
    series: dict[str, dict[int, float]] = {}
    for row in rows:
        series.setdefault(row["metric_name"], {}).setdefault(row["fiscal_year"], row["value"])
    return series


def _format_value(value: float) -> str:
    return f"{value:,.6g}"


def deterministic_outcome(conn: sqlite3.Connection, statement,
                          metrics: dict[str, dict[int, float]]) -> dict:
    """Preliminary outcome from direction words vs the linked metric change.

    ``metrics`` maps metric name -> {fiscal year: value}. Returns
    ``{outcome, note}``; never claims a verdict without metric evidence.
    """
    text = _field(statement, "statement_text", "") or ""
    direction = _direction(text)
    if direction is None:
        return {"outcome": "not_evaluable",
                "note": "no single directional claim to test"}
    year = _statement_expected_year(conn, statement)
    if year is None:
        return {"outcome": "not_evaluable", "note": "no expected period"}

    comparisons = []
    for name in sorted(metrics or {}):
        series = metrics[name] or {}
        current, previous = series.get(year), series.get(year - 1)
        if current is None or previous is None or previous == 0:
            continue
        change = (current - previous) / abs(previous)
        comparisons.append((name, previous, current, change))
    if not comparisons:
        return {"outcome": "not_evaluable",
                "note": f"no metric values for FY{year - 1} and FY{year}"}

    outcomes, notes = [], []
    for name, previous, current, change in comparisons:
        if direction == "up":
            outcome = ("realized" if change >= MATERIAL_CHANGE
                       else "partially" if change > 0 else "missed")
        else:
            outcome = ("realized" if change <= -MATERIAL_CHANGE
                       else "partially" if change < 0 else "missed")
        outcomes.append(outcome)
        notes.append(f"{name} FY{year - 1} {_format_value(previous)} -> "
                     f"FY{year} {_format_value(current)} ({change * 100:+.1f}%)")
    if all(item == "realized" for item in outcomes):
        outcome = "realized"
    elif all(item == "missed" for item in outcomes):
        outcome = "missed"
    else:
        outcome = "partially"
    expectation = "growth" if direction == "up" else "a decline"
    return {"outcome": outcome,
            "note": f"management expected {expectation}; " + "; ".join(notes)}


def _page_text(conn: sqlite3.Connection, statement) -> str | None:
    document_id = _field(statement, "document_id")
    page = _field(statement, "source_page")
    if document_id is None or page is None:
        return None
    row = conn.execute(
        "SELECT extracted_text FROM document_pages WHERE document_id = ? AND page_number = ?",
        (document_id, page)).fetchone()
    if row is None:
        return None
    text = row["extracted_text"] or ""
    return text[:PAGE_LIMIT]


def _evidence_metrics(conn: sqlite3.Connection, company_id: int, year: int,
                      metric_names: list[str]) -> list[dict]:
    series = metric_series(conn, company_id, metric_names)
    evidence = []
    for name in sorted(series):
        current, previous = series[name].get(year), series[name].get(year - 1)
        if current is None and previous is None:
            continue
        change = None
        if current is not None and previous not in (None, 0):
            change = (current - previous) / abs(previous)
        evidence.append({
            "metric": name,
            "previous_year": year - 1,
            "previous_value": previous,
            "expected_year": year,
            "expected_value": current,
            "change": change,
        })
    return evidence


def _packet(conn: sqlite3.Connection, company_id: int, statement, year: int | None) -> dict:
    category, horizon = statement_service.classify_statement(
        _field(statement, "statement_text", "") or "")
    metric_names = statement_service.CATEGORY_METRICS.get(category, [])
    evidence = _evidence_metrics(conn, company_id, year, metric_names) if year else []
    if year and not metric_names:  # give the judge something to work with anyway
        all_names = [row["metric_name"] for row in conn.execute(
            "SELECT DISTINCT metric_name FROM financial_metrics WHERE company_id = ? "
            "ORDER BY metric_name LIMIT 8", (company_id,))]
        evidence = _evidence_metrics(conn, company_id, year, all_names)
    return {
        "statement_id": _field(statement, "id"),
        "statement": _field(statement, "statement_text"),
        "stored_category": _field(statement, "statement_category"),
        "category": category,
        "horizon": horizon,
        "page": _page_text(conn, statement),
        "source_page": _field(statement, "source_page"),
        "document_id": _field(statement, "document_id"),
        "document_fiscal_year": _document_fiscal_year(conn, statement),
        "expected_period": _field(statement, "expected_period"),
        "expected_year": year,
        "metrics": evidence,
    }


def adjudicate(conn: sqlite3.Connection, company_id: int, judge=None,
               limit: int = 20) -> dict:
    """Evaluate pending statements and persist their outcome.

    ``judge`` is any callable ``packet -> {outcome, rationale}`` (e.g. an LLM
    wrapper). Without it the deterministic comparison decides. Returns counts.

    CLI-free use from ``backend/``::

        python -c "from app import db; from app.services import audit; \\
                   c = db.connect(); print(audit.adjudicate(c, 1))"
    """
    rows = conn.execute(
        "SELECT s.*, d.fiscal_year AS document_fiscal_year FROM management_statements s "
        "JOIN documents d ON d.id = s.document_id "
        "WHERE s.company_id = ? AND s.outcome_status = 'pending' "
        "ORDER BY d.fiscal_year, s.source_page, s.id LIMIT ?",
        (company_id, limit),
    ).fetchall()
    counts = {status: 0 for status in OUTCOMES}
    for row in rows:
        year = _statement_expected_year(conn, row)
        if judge is not None:
            verdict = judge(_packet(conn, company_id, row, year)) or {}
            outcome = verdict.get("outcome")
            if outcome not in OUTCOMES:
                outcome = "not_evaluable"
            rationale = verdict.get("rationale") or verdict.get("note") or ""
        else:
            category, _horizon = statement_service.classify_statement(row["statement_text"])
            metrics = metric_series(conn, company_id,
                                    statement_service.CATEGORY_METRICS.get(category, []))
            verdict = deterministic_outcome(conn, row, metrics)
            outcome, rationale = verdict["outcome"], verdict["note"]
        conn.execute(
            "UPDATE management_statements SET outcome_status = ?, outcome_notes = ? "
            "WHERE id = ?", (outcome, rationale, row["id"]))
        counts[outcome] += 1
    conn.commit()
    return {"processed": len(rows), "by_status": counts}


def _normalize_status(status: str | None) -> str:
    if status in STATUSES:
        return status
    return _LEGACY_STATUS.get(status or "", "pending")


def _hit_rate(realized: int, partially: int, missed: int, reversed_: int) -> float | None:
    denominator = realized + partially + missed + reversed_
    return realized / denominator if denominator else None


def scorecard(conn: sqlite3.Connection, company_id: int) -> dict:
    """Promise-vs-outcome scorecard for one company."""
    company = conn.execute("SELECT ticker FROM companies WHERE id = ?",
                           (company_id,)).fetchone()
    rows = conn.execute(
        "SELECT s.statement_category, s.outcome_status, d.fiscal_year "
        "FROM management_statements s LEFT JOIN documents d ON d.id = s.document_id "
        "WHERE s.company_id = ?", (company_id,)).fetchall()

    by_status = {status: 0 for status in STATUSES}
    categories: dict[str, dict[str, int]] = {}
    years: dict[int, dict[str, int]] = {}
    for row in rows:
        status = _normalize_status(row["outcome_status"])
        by_status[status] += 1
        category = row["statement_category"] or "other"
        bucket = categories.setdefault(category, {name: 0 for name in OUTCOMES})
        if status in bucket:
            bucket[status] += 1
        year = row["fiscal_year"]
        if year is not None and status in ("realized", "partially", "missed", "reversed"):
            year_bucket = years.setdefault(int(year), {"realized": 0, "partially": 0,
                                                       "missed": 0, "reversed": 0})
            year_bucket[status] += 1

    by_category = []
    for category in sorted(categories):
        bucket = categories[category]
        total = sum(bucket.values())
        if total == 0:
            continue
        by_category.append({
            "category": category,
            "total": total,
            **bucket,
            "hit_rate": _hit_rate(bucket["realized"], bucket["partially"],
                                  bucket["missed"], bucket["reversed"]),
            "optimism_bias": bucket["missed"] + bucket["reversed"] - bucket["realized"],
        })

    calibration = []
    for year in sorted(years):
        bucket = years[year]
        hit_rate = _hit_rate(bucket["realized"], bucket["partially"],
                             bucket["missed"], bucket["reversed"])
        if hit_rate is None:
            continue
        calibration.append({"fiscal_year": year, "realized": bucket["realized"],
                            "missed": bucket["missed"], "hit_rate": hit_rate})

    evaluable = sum(by_status[status] for status in OUTCOMES[:-1])  # exclude not_evaluable
    return {
        "company": company["ticker"] if company else None,
        "total": len(rows),
        "evaluable": evaluable,
        "by_status": by_status,
        "by_category": by_category,
        "calibration": calibration,
    }
