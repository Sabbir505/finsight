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
