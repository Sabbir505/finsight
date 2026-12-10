"""Year-over-year risk-factor disclosure changes (Item 1A diff).

Pure sentence diffs, no LLM: consecutive 10-Ks are compared page by page over
their Item 1A sections, sentences are normalized (case, punctuation,
whitespace) and the added/removed ones are reported in filing order. This is
the deterministic candidate generator behind the "Lazy Prices" style signal -
a human or an investigation can then read the changed sentences in context.
"""

from __future__ import annotations

import re
import sqlite3

SENTENCE_RE = re.compile(r"(?<=[.!?])\s+|\n+")
MIN_SENTENCE_LENGTH = 40
MAX_ITEMS = 15


def _normalize(sentence: str) -> str:
    text = sentence.lower()
    text = re.sub(r"[^a-z0-9%\s]", " ", text)
    return " ".join(text.split())


def _section_sentences(conn: sqlite3.Connection, document_id: int) -> dict[str, str]:
    """Normalized sentence -> original sentence for one document's Item 1A."""
    pages = conn.execute(
        "SELECT extracted_text FROM document_pages WHERE document_id = ? "
        "AND section_heading LIKE 'ITEM 1A%' ORDER BY page_number",
        (document_id,),
    )
    sentences: dict[str, str] = {}
    for page in pages:
        for raw in SENTENCE_RE.split(page["extracted_text"] or ""):
            sentence = " ".join(raw.split())
            if len(sentence) < MIN_SENTENCE_LENGTH:
                continue
            normalized = _normalize(sentence)
            if normalized and normalized not in sentences:
                sentences[normalized] = sentence
    return sentences


def diff_documents(conn: sqlite3.Connection, previous_document_id: int,
                   latest_document_id: int) -> dict:
    """Added/removed Item 1A sentences between two documents."""
    previous = _section_sentences(conn, previous_document_id)
    latest = _section_sentences(conn, latest_document_id)
    added = [normalized for normalized in latest if normalized not in previous]
    removed = [normalized for normalized in previous if normalized not in latest]
    unchanged = sum(1 for normalized in latest if normalized in previous)
    return {
        "added": [latest[normalized] for normalized in added][:MAX_ITEMS],
        "removed": [previous[normalized] for normalized in removed][:MAX_ITEMS],
        "counts": {"added": len(added), "removed": len(removed), "unchanged": unchanged},
    }


def risk_changes(conn: sqlite3.Connection, company_id: int) -> list[dict]:
    """Item 1A changes for every consecutive pair of 10-Ks of one company."""
    documents = conn.execute(
        "SELECT d.id, d.fiscal_year FROM documents d "
        "WHERE d.company_id = ? AND d.document_type = '10-K' AND d.fiscal_year IS NOT NULL "
        "AND d.id = (SELECT MAX(id) FROM documents x WHERE x.company_id = d.company_id "
        "           AND x.document_type = '10-K' AND x.fiscal_year = d.fiscal_year) "
        "ORDER BY d.fiscal_year, d.id",
        (company_id,),
    ).fetchall()
    changes = []
    for previous, latest in zip(documents, documents[1:]):
        diff = diff_documents(conn, previous["id"], latest["id"])
        if not any(diff["counts"].values()):
            continue
        changes.append({"from_year": previous["fiscal_year"],
                        "to_year": latest["fiscal_year"], **diff})
    return changes
