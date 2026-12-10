"""Financial extraction.

Structured figures come from the SEC XBRL company-facts API: they are
authoritative machine-readable values filed by NVIDIA itself, not values the
LLM guessed. Each metric keeps its taxonomy tag, fiscal period, and (best
effort) the page of the local 10-K rendition where the number appears.

Annual only: quarterly XBRL facts are year-to-date and require a YTD ->
discrete-quarter transformation that is deliberately left for a later
iteration (see DEVELOPMENT_STATUS.md).
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

# metric_name -> (category, [candidate us-gaap tags in priority order])
METRIC_MAP: dict[str, tuple[str, list[str]]] = {
    "revenue": ("income_statement", [
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
        "Revenues",
        "SalesRevenueNet",
    ]),
    "cost_of_revenue": ("income_statement", ["CostOfRevenue", "CostOfGoodsAndServicesSold"]),
    "gross_profit": ("income_statement", ["GrossProfit"]),
    "operating_income": ("income_statement", ["OperatingIncomeLoss"]),
    "net_income": ("income_statement", ["NetIncomeLoss"]),
    "research_and_development": ("income_statement", ["ResearchAndDevelopmentExpense"]),
    "sga_expense": ("income_statement", ["SellingGeneralAndAdministrativeExpense"]),
    "operating_cash_flow": ("cash_flow", ["NetCashProvidedByUsedInOperatingActivities"]),
    "capex": ("cash_flow", ["PaymentsToAcquirePropertyPlantAndEquipment"]),
    "dividends_paid": ("cash_flow", ["PaymentsOfDividends"]),
    "buybacks": ("cash_flow", ["PaymentsForRepurchaseOfCommonStock"]),
    "assets": ("balance_sheet", ["Assets"]),
    "current_assets": ("balance_sheet", ["AssetsCurrent"]),
    "current_liabilities": ("balance_sheet", ["LiabilitiesCurrent"]),
    "liabilities": ("balance_sheet", ["Liabilities"]),
    "equity": ("balance_sheet", ["StockholdersEquity"]),
    "cash_and_equivalents": ("balance_sheet", ["CashAndCashEquivalentsAtCarryingValue"]),
    "long_term_debt": ("balance_sheet", ["LongTermDebtNoncurrent", "LongTermDebt"]),
    "inventory": ("balance_sheet", ["InventoryNet"]),
    "receivables": ("balance_sheet", ["AccountsReceivableNetCurrent"]),
    "diluted_shares": ("income_statement", [
        "WeightedAverageNumberOfDilutedSharesOutstanding"
    ]),
}

# label fragments used to disambiguate page attribution
PAGE_HINTS: dict[str, list[str]] = {
    "revenue": ["revenue", "net sales"],
    "cost_of_revenue": ["cost of revenue", "cost of sales"],
    "gross_profit": ["gross profit", "gross margin"],
    "operating_income": ["operating income", "income from operations"],
    "net_income": ["net income"],
    "research_and_development": ["research and development"],
    "sga_expense": ["selling, general", "sales, general"],
    "operating_cash_flow": ["operating activities"],
    "capex": ["capital expenditure", "property and equipment", "purchases of property"],
    "dividends_paid": ["dividend"],
    "buybacks": ["repurchase", "share repurchase"],
    "assets": ["total assets"],
    "current_assets": ["current assets"],
    "current_liabilities": ["current liabilities"],
    "liabilities": ["total liabilities"],
    "equity": ["shareholders' equity", "stockholders' equity"],
    "cash_and_equivalents": ["cash and cash equivalent"],
    "long_term_debt": ["long-term debt", "debt"],
    "inventory": ["inventory"],
    "receivables": ["accounts receivable"],
    "diluted_shares": ["diluted", "shares used"],
}


def _fiscal_year_from_end(end: str) -> int:
    """NVIDIA's fiscal year is named for the calendar year it ends in."""
    return int(end[:4])


def _duration_days(start: str | None, end: str) -> int | None:
    if not start:
        return None
    from datetime import date
    y1, m1, d1 = (int(x) for x in start.split("-"))
    y2, m2, d2 = (int(x) for x in end.split("-"))
    return (date(y2, m2, d2) - date(y1, m1, d1)).days


def annual_entries(facts: dict, tag: str) -> dict[int, dict]:
    """Best 10-K annual entry per fiscal year for a tag.

    A valid annual entry is a 10-K fact whose period is roughly one year.
    For each fiscal year the entry with the latest period end (and latest
    filing among equals) wins.
    """
    node = facts.get("facts", {}).get("us-gaap", {}).get(tag)
    if not node:
        return {}
    best: dict[int, dict] = {}
    for unit, entries in node.get("units", {}).items():
        if unit != "USD" and unit != "shares":
            continue
        for entry in entries:
            if entry.get("form") not in ("10-K", "10-K/A"):
                continue
            end = entry.get("end")
            if not end:
                continue
            days = _duration_days(entry.get("start"), end)
            # flow facts must be ~annual; balance facts have no start
            if days is not None and not (300 <= days <= 430):
                continue
            fy = _fiscal_year_from_end(end)
            current = best.get(fy)
            if current is None or (end, entry.get("filed", "")) > (current["end"], current.get("filed", "")):
                best[fy] = {**entry, "unit": unit}
    return best


def attribute_page(conn: sqlite3.Connection, document_id: int, metric_name: str,
                   value: float, unit: str) -> tuple[int | None, str | None]:
    """Find the page of the local rendition where a figure appears.

    Filings report in different scales (dollars, thousands, millions), so we
    search several formatted candidates and prefer pages that also mention
    the metric's label. Returns (page_number, section_heading) or (None, None).
    """
    magnitude = abs(value)
    candidates: list[str] = []
    for scaled, threshold in ((magnitude, 1000), (magnitude / 1e3, 1e3), (magnitude / 1e6, 1e6)):
        if magnitude >= threshold:
            text = f"{scaled:,.0f}"
            if text not in candidates:
                candidates.append(text)
    if not candidates:
        candidates = [f"{magnitude:,.0f}"]
    hints = PAGE_HINTS.get(metric_name, [])
    first_match: tuple[int, str | None] | None = None
    for candidate in candidates:
        rows = conn.execute(
            "SELECT page_number, extracted_text, section_heading FROM document_pages "
            "WHERE document_id = ? AND extracted_text LIKE ? ORDER BY page_number",
            (document_id, f"%{candidate}%"),
        ).fetchall()
        for row in rows:
            if first_match is None:
                first_match = (int(row["page_number"]), row["section_heading"])
            text = row["extracted_text"].lower()
            if any(hint in text for hint in hints):
                return int(row["page_number"]), row["section_heading"]
    return first_match if first_match else (None, None)


def extract_annual_metrics(conn: sqlite3.Connection, company_id: int,
                           facts_path: Path) -> dict:
    facts = json.loads(facts_path.read_text(encoding="utf-8"))
    docs = {
        row["fiscal_year"]: row["id"]
        for row in conn.execute(
            "SELECT id, fiscal_year FROM documents WHERE company_id = ? AND document_type = '10-K'",
            (company_id,),
        )
    }
    inserted = 0
    skipped = 0
    years_seen: set[int] = set()
    for metric_name, (category, tags) in METRIC_MAP.items():
        per_year: dict[int, dict] = {}
        for tag in tags:
            for fy, entry in annual_entries(facts, tag).items():
                if fy not in per_year:  # tags are in priority order
                    per_year[fy] = {**entry, "tag": tag}
        for fy, entry in sorted(per_year.items()):
            if fy not in docs:
                # keep only years covered by an ingested 10-K so every metric
                # can point at a source document
                skipped += 1
                continue
            years_seen.add(fy)
            value = entry.get("val")
            if value is None:
                skipped += 1
                continue
            doc_id = docs.get(fy)
            tag_used = entry["tag"]
            page = section = None
            if doc_id:
                page, section = attribute_page(conn, doc_id, metric_name, float(value), entry["unit"])
            dedupe = f"{company_id}|{metric_name}|{fy}|FY|reported|{tag_used}"
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO financial_metrics(
                    company_id, document_id, metric_name, metric_category, value,
                    currency, unit, fiscal_year, fiscal_period, period_start,
                    period_end, reporting_basis, source_page, source_section,
                    source_xbrl_tag, extraction_confidence, dedupe_key)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    company_id, doc_id, metric_name, category, float(value),
                    "USD", entry["unit"], fy, "FY",
                    entry.get("start"), entry.get("end"), "reported",
                    page, section or ("XBRL company facts" if doc_id else None),
                    tag_used, 0.98 if page else 0.9, dedupe,
                ),
            )
            inserted += cur.rowcount
    conn.execute(
        "UPDATE documents SET extraction_status = 'extracted' "
        "WHERE company_id = ? AND document_type = '10-K'",
        (company_id,),
    )
    conn.commit()
    return {
        "metrics_inserted": inserted,
        "metrics_skipped": skipped,
        "fiscal_years": sorted(years_seen),
        "documents_matched": len(docs),
    }
