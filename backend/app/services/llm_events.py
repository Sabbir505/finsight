"""LLM-assisted qualitative event extraction.

The deterministic detector only sees numbers. This pass reads the Business
and MD&A pages of a 10-K and asks SubQ Savant for qualitative events
(product launches, acquisitions, supply-chain disruptions, regulatory
changes, strategy shifts...). Every proposed event must carry a page number
and a verbatim quote; the quote is checked against the stored page text
before the event is accepted, so a hallucinated event or page is dropped.
"""

from __future__ import annotations

import json
import re
import sqlite3

from .. import config  # noqa: F401 - kept for symmetry with other services
from . import savant

SYSTEM = """You extract historical business events from SEC filings.
Return ONLY JSON. Rules:
- Every event MUST have "page" (an integer page number from the supplied pages) and
  "quote" (a verbatim sentence fragment copied exactly from that page).
- If you cannot find a verbatim quote for an event, do not include the event.
- Do not infer events that are not stated in the text.
- Categories: product, acquisition, supply_chain, regulatory, strategy, competition,
  workforce, capital, legal, other.
"""

CATEGORIES = {"product", "acquisition", "supply_chain", "regulatory", "strategy",
              "competition", "workforce", "capital", "legal", "other"}


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def _candidate_pages(conn: sqlite3.Connection, document_id: int, limit: int = 18) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT page_number, extracted_text, section_heading FROM document_pages "
        "WHERE document_id = ? AND (section_heading LIKE 'ITEM 1%' OR section_heading LIKE 'ITEM 7%' "
        "OR section_heading LIKE 'Item 1%' OR section_heading LIKE 'Item 7%') "
        "ORDER BY page_number LIMIT ?",
        (document_id, limit),
    ).fetchall()


def _validate_quote(quote: str, page_text: str) -> bool:
    quote_norm = _norm(quote)
    if len(quote_norm) < 20:
        return False
    return quote_norm[:120] in _norm(page_text)


def extract_llm_events(conn: sqlite3.Connection, company_id: int, limit_documents: int = 3) -> dict:
    docs = conn.execute(
        "SELECT id, fiscal_year, title FROM documents WHERE company_id = ? "
        "AND document_type = '10-K' ORDER BY fiscal_year DESC LIMIT ?",
        (company_id, limit_documents),
    ).fetchall()
    inserted = rejected = 0
    for doc in docs:
        pages = _candidate_pages(conn, doc["id"])
        if not pages:
            continue
        context_text = "\n\n".join(
            f"[PAGE {p['page_number']}] (section: {p['section_heading'] or 'n/a'})\n{p['extracted_text'][:4000]}"
            for p in pages
        )
        prompt = (
            f"Filing: {doc['title']}. Extract up to 10 important qualitative business events "
            f"from the following pages.\n\nReturn JSON: {{\"events\": [{{\"title\": str, "
            f"\"category\": str, \"date\": str|null, \"description\": str, \"page\": int, "
            f"\"quote\": str}}]}}\n\n{context_text}"
        )
        try:
            parsed, raw, _text = savant.structured_call(
                prompt, instructions=SYSTEM, timeout=600, max_output_tokens=8000)
        except savant.SavantError:
            continue
        page_text = {p["page_number"]: p["extracted_text"] for p in pages}
        for event in parsed.get("events", [])[:15]:
            if not isinstance(event, dict):
                continue
            try:
                page_number = int(event.get("page"))
            except (TypeError, ValueError):
                rejected += 1
                continue
            quote = str(event.get("quote") or "")
            title = str(event.get("title") or "").strip()
            if not title or page_number not in page_text or not _validate_quote(quote, page_text[page_number]):
                rejected += 1
                continue
            category = str(event.get("category") or "other").lower()
            if category not in CATEGORIES:
                category = "other"
            dedupe = f"llm|{doc['id']}|{category}|{_norm(title)[:120]}"
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO financial_events(company_id, event_title, event_category,
                    description, event_date, fiscal_year, source_document_id, source_page,
                    source_section, evidence_text, related_metrics, confidence,
                    extraction_status, dedupe_key)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (company_id, title, category, str(event.get("description") or ""),
                 event.get("date"), doc["fiscal_year"], doc["id"], page_number,
                 page_text[page_number][:80], quote, json.dumps([]), 0.8,
                 "llm_extracted", dedupe),
            )
            inserted += cur.rowcount
    conn.commit()
    return {"llm_events_inserted": inserted, "events_rejected_quote_check": rejected,
            "documents_processed": len(docs)}
