"""Management statement extraction.

Forward-looking sentences are pulled from the MD&A pages of each 10-K with a
deterministic rule set (marker words + length bounds) so every statement is
traceable to a real page. Classification and outcome evaluation are left to
the investigation layer, which can compare statements with later results.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3

FORWARD_MARKERS = (
    "expect", "anticipate", "believe", "intend", "plan", "will ", "outlook",
    "guidance", "forecast", "project", "may ", "could ", "should ",
)
CATEGORY_PATTERNS = {
    "outlook": re.compile(r"expect|anticipate|outlook|guidance|forecast|project", re.I),
    "strategy": re.compile(r"intend|plan|strategy|focus|will ", re.I),
    "risk": re.compile(r"may |could |risk|uncertain", re.I),
    "capital_allocation": re.compile(r"dividend|repurchas|buyback|capital return", re.I),
}
PERIOD_RE = re.compile(r"fiscal (?:year )?(20\d\d)", re.I)
SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")


def _mdna_pages(conn: sqlite3.Connection, document_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT page_number, extracted_text, section_heading FROM document_pages "
        "WHERE document_id = ? AND ("
        "  section_heading LIKE 'ITEM 7%' OR section_heading LIKE '%Management%Discussion%'"
        "  OR section_heading LIKE 'Item 7%') ORDER BY page_number",
        (document_id,),
    ).fetchall()


def _classify(sentence: str) -> str:
    for category, pattern in CATEGORY_PATTERNS.items():
        if pattern.search(sentence):
            return category
    return "other"


def _expected_period(sentence: str, fiscal_year: int | None) -> str | None:
    match = PERIOD_RE.search(sentence)
    if match:
        return f"FY{match.group(1)}"
    if re.search(r"next fiscal year", sentence, re.I) and fiscal_year:
        return f"FY{fiscal_year + 1}"
    return None


# --- accountability layer -------------------------------------------------
# A second, finer taxonomy than the extraction categories above. Statements
# are classified by topic and horizon so they can be linked to the metrics
# that would prove or disprove them.

STATEMENT_CATEGORIES = (
    "revenue_demand", "margin", "capex", "competition", "liquidity",
    "strategy", "risk", "other",
)
STATEMENT_HORIZONS = ("next_year", "medium_term", "open_ended")

# Ordered: the first matching rule wins, so specific topics come before the
# broad risk/strategy vocabulary.
CATEGORY_RULES: tuple[tuple[str, re.Pattern], ...] = (
    ("liquidity", re.compile(
        r"\bliquidity\b|cash flow|cash and equivalents|balance sheet|credit facility|"
        r"\bdebt\b|dividend|repurchas|buyback|capital return", re.I)),
    ("capex", re.compile(
        r"\bcapex\b|capital expenditure|capital spending|property and equipment|"
        r"\bfab(?:rication)?\b|construction|infrastructure|manufacturing capacity|"
        r"capacity expansion", re.I)),
    ("margin", re.compile(
        r"\bmargin|gross profit|operating income|profitab|cost structure|pricing|"
        r"average selling price|\basp\b|operating expense", re.I)),
    ("competition", re.compile(r"\bcompet|market share|\brival|competitive", re.I)),
    ("revenue_demand", re.compile(
        r"\brevenue|\bdemand\b|\bsales\b|bookings|backlog|\border\b|\bcustomer|"
        r"shipment|unit volume|data center|gaming", re.I)),
    ("risk", re.compile(
        r"\brisk|uncertain|\bmay\b|\bcould\b|regulat|litigation|supply chain|"
        r"tariff|volatil|headwind", re.I)),
    ("strategy", re.compile(
        r"strateg|\bintend|\bplan\b|focus|acquisition|acquire|partnership|roadmap|"
        r"\binvest", re.I)),
)

MEDIUM_HORIZON_RE = re.compile(
    r"three[- ]to[- ]five years|3[- ](?:to|-)5 years|three[- ]year|five[- ]year|"
    r"medium[- ]term|multi[- ]year|over the next (?:few|several) years|several years", re.I)
NEXT_YEAR_HORIZON_RE = re.compile(
    r"next (?:fiscal )?year|next twelve months|near[- ]term|coming year|"
    r"(?:in|during) (?:fiscal )?20\d\d|fiscal 20\d\d|fy\s?20\d\d", re.I)

# Which stored metric can test a statement of each category.
CATEGORY_METRICS = {
    "revenue_demand": ["revenue"],
    "margin": ["gross_profit", "operating_income"],
    "capex": ["capex"],
    "liquidity": ["operating_cash_flow", "cash_and_equivalents"],
}


def classify_statement(text: str) -> tuple[str, str]:
    """Return ``(category, horizon)`` for one statement sentence.

    Categories follow the research taxonomy (revenue/demand, margin, capex,
    competition, liquidity, strategy, risk, other); horizons are next year,
    medium term (3-5 years) or open ended.
    """
    lowered = text or ""
    category = "other"
    for name, pattern in CATEGORY_RULES:
        if pattern.search(lowered):
            category = name
            break
    if MEDIUM_HORIZON_RE.search(lowered):
        horizon = "medium_term"
    elif NEXT_YEAR_HORIZON_RE.search(lowered):
        horizon = "next_year"
    else:
        horizon = "open_ended"
    return category, horizon


def expected_year(expected_period: str | None, fiscal_year: int | None) -> int | None:
    """Fiscal year a statement is expected to show up in.

    ``FYxxxx`` in the period wins; otherwise the year after the filing.
    """
    if expected_period:
        match = re.search(r"(20\d\d)", expected_period)
        if match:
            return int(match.group(1))
    if fiscal_year is not None:
        return int(fiscal_year) + 1
    return None


def link_statement_metrics(conn: sqlite3.Connection, company_id: int) -> list[dict]:
    """Map statements to the metrics that could test them (no schema change).

    Returns ``[{statement_id, metric_names, expected_year}]`` for statements
    whose category has metric evidence; strategy/risk/competition statements
    are intentionally left unlinked.
    """
    rows = conn.execute(
        "SELECT s.id, s.statement_text, s.statement_category, s.expected_period, "
        "s.document_id, d.fiscal_year FROM management_statements s "
        "JOIN documents d ON d.id = s.document_id WHERE s.company_id = ? "
        "ORDER BY d.fiscal_year, s.source_page, s.id",
        (company_id,),
    ).fetchall()
    links: list[dict] = []
    for row in rows:
        category, _horizon = classify_statement(row["statement_text"])
        metric_names = CATEGORY_METRICS.get(category)
        if not metric_names:
            continue
        period = row["expected_period"] or _expected_period(row["statement_text"],
                                                            row["fiscal_year"])
        links.append({
            "statement_id": row["id"],
            "metric_names": metric_names,
            "expected_year": expected_year(period, row["fiscal_year"]),
        })
    return links


def extract_management_statements(conn: sqlite3.Connection, company_id: int) -> dict:
    docs = conn.execute(
        "SELECT id, fiscal_year, publication_date FROM documents "
        "WHERE company_id = ? AND document_type = '10-K' ORDER BY fiscal_year",
        (company_id,),
    ).fetchall()
    inserted = 0
    pages_scanned = 0
    for doc in docs:
        for page in _mdna_pages(conn, doc["id"]):
            pages_scanned += 1
            text = page["extracted_text"]
            for sentence in SENTENCE_RE.split(text):
                sentence = " ".join(sentence.split())
                if not (40 <= len(sentence) <= 500):
                    continue
                lowered = sentence.lower()
                if not any(marker in lowered for marker in FORWARD_MARKERS):
                    continue
                if sentence.count("|") > 3:  # table rows are not statements
                    continue
                category = _classify(sentence)
                expected = _expected_period(sentence, doc["fiscal_year"])
                dedupe = hashlib.sha256(
                    f"{doc['id']}|{page['page_number']}|{sentence}".encode()
                ).hexdigest()
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO management_statements(company_id, document_id,
                        statement_text, statement_category, publication_date, expected_period,
                        source_page, source_section, dedupe_key)
                    VALUES (?,?,?,?,?,?,?,?,?)
                    """,
                    (company_id, doc["id"], sentence, category, doc["publication_date"],
                     expected, page["page_number"], page["section_heading"], dedupe),
                )
                inserted += cur.rowcount
    conn.commit()
    return {"statements_inserted": inserted, "pages_scanned": pages_scanned}
