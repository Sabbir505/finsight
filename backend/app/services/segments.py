"""Business segment revenue extraction from 10-K tables.

NVIDIA reports revenue by market/platform in tables such as:

    Data Center | $ 115,186 | $ 47,525
    Gaming      | $ 11,350  | $ 10,447

We parse rows whose label starts with a known segment name, then *validate the
page*: the parsed rows must sum to the fiscal year's total revenue (within a
tolerance). Pages that do not validate are discarded - this prevents prose
mentions and partial tables from becoming numbers. Values are stored in USD
(the filings report millions; the validated scale factor confirms it).
"""

from __future__ import annotations

import re
import sqlite3

SEGMENT_LABELS = [
    "Data Center", "Gaming", "Professional Visualization", "Automotive",
    "OEM & Other", "OEM and Other", "OEM", "Tegra Processor", "GPU Business",
    "Tegra", "GPU", "Other",
]
NAME_RE = re.compile(
    r"^(?P<label>" + "|".join(re.escape(label) for label in SEGMENT_LABELS) + r")\b",
    re.IGNORECASE,
)
NUMBER_RE = re.compile(r"\(?\$?\s?\d[\d,]*(?:\.\d+)?\)?")


def _parse_number(token: str) -> float | None:
    negative = token.strip().startswith("(")
    cleaned = re.sub(r"[^\d.]", "", token)
    if not cleaned or cleaned == ".":
        return None
    value = float(cleaned)
    return -value if negative else value


def parse_segment_rows(text: str) -> list[tuple[str, float]]:
    """Rows of (label, first numeric value) from table lines."""
    rows: list[tuple[str, float]] = []
    for line in text.splitlines():
        match = NAME_RE.match(line.strip())
        if not match:
            continue
        label = match.group("label")
        if "total" in line.lower()[:40]:
            continue
        numbers = [_parse_number(t) for t in NUMBER_RE.findall(line[match.end():])]
        numbers = [n for n in numbers if n is not None]
        if numbers:
            rows.append((label, numbers[0]))
    return rows


def extract_segment_revenue(conn: sqlite3.Connection, company_id: int) -> dict:
    docs = conn.execute(
        "SELECT id, fiscal_year FROM documents WHERE company_id = ? AND document_type = '10-K' "
        "ORDER BY fiscal_year", (company_id,)).fetchall()
    inserted = 0
    validated_docs = 0
    missing_years: list[int] = []
    for doc in docs:
        revenue_row = conn.execute(
            "SELECT value FROM financial_metrics WHERE company_id = ? AND metric_name = 'revenue' "
            "AND fiscal_year = ? AND fiscal_period = 'FY'", (company_id, doc["fiscal_year"])).fetchone()
        if revenue_row is None:
            missing_years.append(doc["fiscal_year"])
            continue
        revenue_millions = revenue_row["value"] / 1e6
        best: tuple[int, list[tuple[str, float]]] | None = None
        for page in conn.execute(
            "SELECT page_number, extracted_text FROM document_pages "
            "WHERE document_id = ? ORDER BY page_number", (doc["id"],)):
            rows = parse_segment_rows(page["extracted_text"])
            if len(rows) < 3:
                continue
            # deduplicate labels keeping the first occurrence
            seen: dict[str, float] = {}
            for label, value in rows:
                seen.setdefault(label, value)
            total = sum(seen.values())
            if revenue_millions and abs(total - revenue_millions) / revenue_millions <= 0.03:
                best = (page["page_number"], list(seen.items()))
                break
        if best is None:
            missing_years.append(doc["fiscal_year"])
            continue
        validated_docs += 1
        page_number, segments = best
        for label, value_millions in segments:
            dedupe = f"{company_id}|segment_revenue:{label}|{doc['fiscal_year']}|FY|reported"
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO financial_metrics(company_id, document_id, metric_name,
                    metric_category, value, currency, unit, fiscal_year, fiscal_period,
                    reporting_basis, source_page, source_section, extraction_confidence, dedupe_key)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (company_id, doc["id"], f"segment_revenue:{label}", "segment",
                 round(value_millions * 1e6, 2), "USD", "USD", doc["fiscal_year"], "FY",
                 "reported", page_number, "Segment revenue table", 0.95, dedupe),
            )
            inserted += cur.rowcount
    conn.commit()
    return {"segments_inserted": inserted, "documents_validated": validated_docs,
            "documents_without_segment_data": missing_years}
