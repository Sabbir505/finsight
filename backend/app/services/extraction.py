"""Financial extraction.

Structured figures come from the SEC XBRL company-facts API: they are
authoritative machine-readable values filed by NVIDIA itself, not values the
LLM guessed. Each metric keeps its taxonomy tag, fiscal period, and (best
effort) the page of the local 10-K rendition where the number appears.

Two bases are kept apart explicitly. 10-K facts are annual (``FY``). 10-Q
facts are year-to-date, so they are stored twice: as filed under
``Q1_YTD``..``Q3_YTD`` (``reporting_basis='reported'``) and transformed into
discrete quarters ``Q1``..``Q4`` (``reporting_basis='calculated'``), where
``Q4 = FY - Q3_YTD`` and the other quarters are consecutive YTD differences.
A quarter is never guessed: a missing YTD window simply leaves the following
discrete quarter out.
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


# ---------------------------------------------------------------------------
# Quarterly (10-Q) facts: YTD windows -> discrete quarters
# ---------------------------------------------------------------------------

# YTD duration in days -> fiscal quarter ordinal (13/26/39-week years plus
# 4-4-5 calendars fit these ranges).
YTD_DURATION_WINDOWS: dict[int, tuple[int, int]] = {
    1: (80, 100),
    2: (170, 200),
    3: (260, 290),
}


def _entry_unit_ok(unit: str) -> bool:
    return unit in ("USD", "shares")


def _ytd_ordinal(days: int | None) -> int | None:
    """Which YTD window a duration is (~90/180/270 days), or None."""
    if days is None:
        return None
    for ordinal, (low, high) in YTD_DURATION_WINDOWS.items():
        if low <= days <= high:
            return ordinal
    return None


def _fiscal_year_end_month(facts: dict, tag: str) -> int:
    """Month (1-12) in which the fiscal year ends, derived from the facts.

    NVIDIA ends in January, AMD/Intel in December; comparing a period end
    month against this month assigns each 10-Q window to the fiscal year it
    belongs to without calendar assumptions. The tag's 10-K facts decide it;
    without any, the longest YTD window (a Q3 window ends about three months
    before year end) is used, then December.
    """
    node = facts.get("facts", {}).get("us-gaap", {}).get(tag)
    months: dict[int, int] = {}
    longest = 0
    fallback_month = 12
    if node:
        for unit, entries in node.get("units", {}).items():
            if not _entry_unit_ok(unit):
                continue
            for entry in entries:
                end = entry.get("end")
                if not end:
                    continue
                days = _duration_days(entry.get("start"), end)
                form = entry.get("form")
                if form in ("10-K", "10-K/A") and days is not None and 300 <= days <= 430:
                    month = int(end[5:7])
                    months[month] = months.get(month, 0) + 1
                elif form in ("10-Q", "10-Q/A"):
                    ordinal = _ytd_ordinal(days)
                    if ordinal and ordinal > longest:
                        longest = ordinal
                        # a Qn YTD window ends n quarters into the fiscal year
                        fallback_month = (int(end[5:7]) - 1 + 12 - 3 * ordinal) % 12 + 1
    if months:
        return max(months, key=lambda m: (months[m], m))
    return fallback_month


def _fiscal_year_for_end(end: str, fye_month: int) -> int:
    """Fiscal year that a period end belongs to (year in which it ends)."""
    year, month = int(end[:4]), int(end[5:7])
    return year if month <= fye_month else year + 1


def _day_after(end: str) -> str:
    from datetime import date, timedelta
    y, m, d = (int(x) for x in end.split("-"))
    return (date(y, m, d) + timedelta(days=1)).isoformat()


def _ytd_windows(facts: dict, tag: str) -> dict[tuple[int, int], dict]:
    """Latest-filed 10-Q YTD window per (fiscal year, ordinal)."""
    node = facts.get("facts", {}).get("us-gaap", {}).get(tag)
    if not node:
        return {}
    fye_month = _fiscal_year_end_month(facts, tag)
    candidates: list[tuple[int, int, str, dict, str]] = []
    for unit, entries in node.get("units", {}).items():
        if not _entry_unit_ok(unit):
            continue
        for entry in entries:
            if entry.get("form") not in ("10-Q", "10-Q/A"):
                continue
            start, end = entry.get("start"), entry.get("end")
            if not start or not end or entry.get("val") is None:
                continue
            ordinal = _ytd_ordinal(_duration_days(start, end))
            if ordinal is None:
                continue
            fiscal_year = _fiscal_year_for_end(end, fye_month)
            candidates.append((fiscal_year, ordinal, start, entry, unit))
    if not candidates:
        return {}
    # A fiscal year's YTD windows all start on the same day. The longest
    # window (~270 days) can only start at the fiscal year start, so it is
    # the anchor; 90-day facts filed mid-year are single quarters, not YTD1.
    origins: dict[int, tuple[int, str]] = {}
    for fiscal_year, ordinal, start, _entry, _unit in candidates:
        current = origins.get(fiscal_year)
        if current is None or ordinal > current[0]:
            origins[fiscal_year] = (ordinal, start)
    best: dict[tuple[int, int], dict] = {}
    for fiscal_year, ordinal, start, entry, unit in candidates:
        if start != origins[fiscal_year][1]:
            continue
        key = (fiscal_year, ordinal)
        current = best.get(key)
        if current is None or (entry.get("filed", ""), entry["end"]) > (
                current.get("filed", ""), current["end"]):
            best[key] = {**entry, "unit": unit}
    return best


def quarterly_entries(facts: dict, tag: str) -> dict[tuple[int, str], dict]:
    """Discrete quarters for a tag: {(fiscal_year, 'Q1'..'Q4'): entry}.

    Q1..Q3 are differences of consecutive YTD windows of the same fiscal
    year and Q4 is the 10-K annual figure minus Q3 YTD. A quarter whose
    inputs are missing is omitted, never interpolated.
    """
    windows = _ytd_windows(facts, tag)
    annual = annual_entries(facts, tag)
    quarters: dict[tuple[int, str], dict] = {}

    def record(fiscal_year: int, period: str, value: float, start: str | None,
               end: str, filed: str | None, form: str, unit: str) -> None:
        quarters[(fiscal_year, period)] = {
            "start": start, "end": end, "val": value,
            "filed": filed, "form": form, "unit": unit,
        }

    for fiscal_year in sorted({fy for fy, _ in windows}):
        ytd = {ordinal: windows.get((fiscal_year, ordinal)) for ordinal in (1, 2, 3)}
        if ytd[1]:
            entry = ytd[1]
            record(fiscal_year, "Q1", entry["val"], entry.get("start"), entry["end"],
                   entry.get("filed"), "10-Q", entry["unit"])
        if ytd[1] and ytd[2]:
            entry = ytd[2]
            record(fiscal_year, "Q2", entry["val"] - ytd[1]["val"],
                   _day_after(ytd[1]["end"]), entry["end"],
                   entry.get("filed"), "10-Q", entry["unit"])
        if ytd[2] and ytd[3]:
            entry = ytd[3]
            record(fiscal_year, "Q3", entry["val"] - ytd[2]["val"],
                   _day_after(ytd[2]["end"]), entry["end"],
                   entry.get("filed"), "10-Q", entry["unit"])
        annual_entry = annual.get(fiscal_year)
        if ytd[3] and annual_entry and annual_entry.get("val") is not None:
            record(fiscal_year, "Q4", annual_entry["val"] - ytd[3]["val"],
                   _day_after(ytd[3]["end"]), annual_entry["end"],
                   annual_entry.get("filed"), "10-K", annual_entry["unit"])
    return quarters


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


def extract_quarterly_metrics(conn: sqlite3.Connection, company_id: int,
                              facts_path: Path) -> dict:
    """Store 10-Q YTD figures and their discrete-quarter transformation.

    YTD originals keep the filed label (Q1_YTD..Q3_YTD) and
    reporting_basis='reported'; derived quarters are Q1..Q4 with
    reporting_basis='calculated'. Both keep the originating XBRL tag, so a
    reported and a calculated figure for the same period are never confused.
    """
    facts = json.loads(facts_path.read_text(encoding="utf-8"))
    docs = conn.execute(
        "SELECT id, fiscal_year, fiscal_period, publication_date FROM documents "
        "WHERE company_id = ? AND document_type = '10-Q' ORDER BY publication_date, id",
        (company_id,),
    ).fetchall()
    doc_by_filed: dict[str, int] = {}
    for row in docs:
        if row["publication_date"]:
            doc_by_filed.setdefault(row["publication_date"], int(row["id"]))
    annual_docs = {
        row["fiscal_year"]: int(row["id"])
        for row in conn.execute(
            "SELECT id, fiscal_year FROM documents WHERE company_id = ? AND document_type = '10-K'",
            (company_id,),
        )
    }

    insert_sql = """
        INSERT OR IGNORE INTO financial_metrics(
            company_id, document_id, metric_name, metric_category, value,
            currency, unit, fiscal_year, fiscal_period, period_start,
            period_end, reporting_basis, source_page, source_section,
            source_xbrl_tag, extraction_confidence, dedupe_key)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    """
    inserted_ytd = inserted_quarters = 0
    years_seen: set[int] = set()
    for metric_name, (category, tags) in METRIC_MAP.items():
        ytd_by_key: dict[tuple[int, int], dict] = {}
        quarters_by_key: dict[tuple[int, str], dict] = {}
        for tag in tags:  # tags are in priority order
            for key, entry in _ytd_windows(facts, tag).items():
                ytd_by_key.setdefault(key, {**entry, "tag": tag})
            for key, entry in quarterly_entries(facts, tag).items():
                quarters_by_key.setdefault(key, {**entry, "tag": tag})
        if not ytd_by_key and not quarters_by_key:
            continue

        ytd_pages: dict[tuple[int, int], tuple[int | None, str | None]] = {}
        for (fiscal_year, ordinal), entry in sorted(ytd_by_key.items()):
            years_seen.add(fiscal_year)
            value = float(entry["val"])
            doc_id = doc_by_filed.get(entry.get("filed") or "")
            if doc_id is None:
                # no 10-Q document for this period: never store a metric
                # without a source document
                continue
            page = section = None
            if doc_id:
                page, section = attribute_page(conn, doc_id, metric_name, value, entry["unit"])
            ytd_pages[(fiscal_year, ordinal)] = (page, section)
            period = f"Q{ordinal}_YTD"
            dedupe = f"{company_id}|{metric_name}|{fiscal_year}|{period}|reported|{entry['tag']}"
            cur = conn.execute(insert_sql, (
                company_id, doc_id, metric_name, category, value,
                "USD", entry["unit"], fiscal_year, period,
                entry.get("start"), entry["end"], "reported",
                page, section or ("XBRL company facts" if doc_id else None),
                entry["tag"], 0.98 if page else 0.9, dedupe,
            ))
            inserted_ytd += cur.rowcount

        for (fiscal_year, period), entry in sorted(quarters_by_key.items()):
            years_seen.add(fiscal_year)
            value = float(entry["val"])
            ordinal = int(period[1])
            if period == "Q4":
                doc_id = annual_docs.get(fiscal_year)
            else:
                ytd = ytd_by_key.get((fiscal_year, ordinal))
                doc_id = doc_by_filed.get(ytd.get("filed") or "") if ytd else None
            if doc_id is None:
                # no source document for this quarter: skip instead of guessing
                continue
            page = section = None
            if doc_id:
                page, section = attribute_page(conn, doc_id, metric_name, value, entry["unit"])
            if page is None and period != "Q4":
                page, section = ytd_pages.get((fiscal_year, ordinal), (None, None))
            dedupe = f"{company_id}|{metric_name}|{fiscal_year}|{period}|calculated|{entry['tag']}"
            cur = conn.execute(insert_sql, (
                company_id, doc_id, metric_name, category, value,
                "USD", entry["unit"], fiscal_year, period,
                entry.get("start"), entry["end"], "calculated",
                page, section or ("XBRL company facts" if doc_id else None),
                entry["tag"], 0.95 if page else 0.85, dedupe,
            ))
            inserted_quarters += cur.rowcount

    conn.execute(
        "UPDATE documents SET extraction_status = 'extracted' "
        "WHERE company_id = ? AND document_type = '10-Q'",
        (company_id,),
    )
    conn.commit()
    return {
        "ytd_inserted": inserted_ytd,
        "quarterly_inserted": inserted_quarters,
        "fiscal_years": sorted(years_seen),
        "documents_matched": len(docs),
    }
