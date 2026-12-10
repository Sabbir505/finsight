"""Context assembly for long-context investigations.

Three context levels (PRD section 4.3):
  Level 1 - company-wide digests: metrics, events, statements
  Level 2 - investigation-specific document pages, budgeted and ranked
  Level 3 - evidence: every supplied source keeps a stable [S#] id that the
            model must cite and that maps back to document + page

Any number of companies can be supplied. The assembler never silently
truncates: whatever does not fit is recorded in ``excluded_documents``.
"""

from __future__ import annotations

import re
import sqlite3

from .. import config
from ..schemas import ContextBundle, EvidenceSource
from . import calculations, savant

STOPWORDS = set("""a an and are as at be by for from has have how in into is it its
of on or over that the their this to was were what when which why with across
identify explain compare determine available period years year company financial
analyze most significant""".split())

SECTION_PRIORITY = [
    (re.compile(r"item\s*7|management.{0,5}s discussion", re.I), 5),
    (re.compile(r"item\s*8|financial statements", re.I), 5),
    (re.compile(r"item\s*1a|risk factors", re.I), 3),
    (re.compile(r"item\s*1\b|business", re.I), 2),
    (re.compile(r"item\s*6|selected financial", re.I), 2),
]

COVERAGE_MODES = ("exhaustive", "hybrid", "focused")


class _SectionedContextBundle(ContextBundle):
    """ContextBundle plus the section bookkeeping of section-based assembly."""

    sections_supplied: int = 0
    sections_total: int = 0


def question_terms(question: str) -> list[str]:
    words = re.findall(r"[a-zA-Z][a-zA-Z0-9\-]{3,}", question.lower())
    return sorted({w for w in words if w not in STOPWORDS})


def _section_priority(heading: str | None) -> int:
    if not heading:
        return 1
    for pattern, priority in SECTION_PRIORITY:
        if pattern.search(heading):
            return priority
    return 1


def _companies(conn: sqlite3.Connection, company_ids: list[int]) -> list[sqlite3.Row]:
    placeholders = ",".join("?" for _ in company_ids)
    rows = conn.execute(
        f"SELECT * FROM companies WHERE id IN ({placeholders}) ORDER BY id", company_ids
    ).fetchall()
    return list(rows)


def _metric_digest_one(conn: sqlite3.Connection, company: sqlite3.Row) -> list[str]:
    company_id = company["id"]
    rows = conn.execute(
        "SELECT metric_name, fiscal_year, value, unit, source_page "
        "FROM financial_metrics WHERE company_id = ? AND fiscal_period = 'FY' "
        "ORDER BY metric_name, fiscal_year",
        (company_id,),
    ).fetchall()
    by_metric: dict[str, list[sqlite3.Row]] = {}
    for row in rows:
        by_metric.setdefault(row["metric_name"], []).append(row)
    lines = [f"[{company['ticker']}] {company['name']}"]
    for metric, series in sorted(by_metric.items()):
        unit = series[0]["unit"]
        values = ", ".join(
            f"FY{r['fiscal_year']}: {r['value']:,.0f}" + (f" (p{r['source_page']})" if r["source_page"] else "")
            for r in series
        )
        lines.append(f"- {metric} [{unit}]: {values}")

    def get(metric: str, year: int) -> float | None:
        row = conn.execute(
            "SELECT value FROM financial_metrics WHERE company_id = ? AND metric_name = ? "
            "AND fiscal_year = ? AND fiscal_period = 'FY'",
            (company_id, metric, year),
        ).fetchone()
        return row["value"] if row else None

    revenue_rows = by_metric.get("revenue", [])
    if revenue_rows:
        years = [r["fiscal_year"] for r in revenue_rows]
        lines.append(f"  derived metrics for {company['ticker']} (computed by the application):")
        for row in revenue_rows:
            y = row["fiscal_year"]
            rev = row["value"]
            parts = [f"FY{y}"]
            for result in (
                calculations.gross_margin(get("gross_profit", y), rev),
                calculations.operating_margin(get("operating_income", y), rev),
                calculations.net_margin(get("net_income", y), rev),
            ):
                if result.value is not None:
                    parts.append(f"{result.metric_name}={result.value:.1%}")
            fcf = calculations.free_cash_flow(get("operating_cash_flow", y), get("capex", y))
            if fcf.value is not None:
                parts.append(f"FCF=${fcf.value / 1e9:,.2f}B")
                fcfm = calculations.fcf_margin(fcf.value, rev)
                if fcfm.value is not None:
                    parts.append(f"FCF_margin={fcfm.value:.1%}")
            lines.append("- " + " | ".join(parts))
        first, last = years[0], years[-1]
        rev_start, rev_end = get("revenue", first), get("revenue", last)
        if rev_start and rev_end and last > first:
            result = calculations.cagr(rev_start, rev_end, last - first)
            if result.value is not None:
                lines.append(
                    f"- revenue CAGR FY{first}-FY{last}: {result.value:.1%} "
                    f"({result.formula}; computed)"
                )
    return lines


def _metric_digest(conn: sqlite3.Connection, companies: list[sqlite3.Row]) -> str:
    lines = ["ANNUAL FINANCIAL METRICS (USD unless noted; source = fiscal-year 10-K page)"]
    for company in companies:
        lines.extend(_metric_digest_one(conn, company))
        lines.append("")
    return "\n".join(lines)


def _event_digest(conn: sqlite3.Connection, companies: list[sqlite3.Row]) -> str:
    lines = []
    total = 0
    for company in companies:
        rows = conn.execute(
            "SELECT fiscal_year, event_category, event_title, source_page "
            "FROM financial_events WHERE company_id = ? ORDER BY fiscal_year, id",
            (company["id"],),
        ).fetchall()
        total += len(rows)
        if rows:
            lines.append(f"[{company['ticker']}] events:")
            for row in rows:
                page = f", p{row['source_page']}" if row["source_page"] else ""
                lines.append(f"- FY{row['fiscal_year']} [{row['event_category']}] {row['event_title']}{page}")
    if not lines:
        return "NO EVENTS EXTRACTED YET."
    return f"FINANCIAL EVENT TIMELINE ({total} events, deterministically detected)\n" + "\n".join(lines)


def _statement_digest(conn: sqlite3.Connection, companies: list[sqlite3.Row], limit: int = 60) -> str:
    lines = []
    for company in companies:
        rows = conn.execute(
            "SELECT s.statement_text, s.statement_category, s.expected_period, s.source_page, "
            "d.fiscal_year FROM management_statements s JOIN documents d ON d.id = s.document_id "
            "WHERE s.company_id = ? ORDER BY d.fiscal_year DESC, s.source_page LIMIT ?",
            (company["id"], limit),
        ).fetchall()
        if rows:
            lines.append(f"[{company['ticker']}] management statements:")
            for row in rows:
                period = f" expected {row['expected_period']}" if row["expected_period"] else ""
                lines.append(
                    f"- FY{row['fiscal_year']} p{row['source_page']} "
                    f"[{row['statement_category']}{period}] {row['statement_text'][:400]}"
                )
    if not lines:
        return "NO MANAGEMENT STATEMENTS EXTRACTED YET."
    return "MANAGEMENT STATEMENTS (forward-looking sentences from 10-K MD&A)\n" + "\n".join(lines)


def _normalized_text(text: str) -> str:
    """Whitespace-collapsed text used to recognise repeated pages across years."""
    return " ".join(text.split())


def coverage_receipt(bundle: ContextBundle, mode: str, pages_total: int) -> dict:
    """What the bundle actually covers - exhaustiveness as a visible output.

    Pages whose text was deduplicated are counted as supplied through their
    ``[alias: ...]`` line on the canonical source, so the receipt still
    accounts for every page.
    """
    page_sources = [s for s in bundle.sources if s.kind == "document_page"]
    aliases = sum(s.text.count("[alias: ") for s in page_sources)
    pages_supplied = len(page_sources) + aliases
    return {
        "mode": mode,
        "pages_supplied": pages_supplied,
        "pages_total": pages_total,
        "documents_supplied": bundle.document_count,
        "documents_excluded": len(bundle.excluded_documents),
        "estimated_tokens": bundle.estimated_tokens,
        "budget": bundle.context_budget,
        "exhaustive": bool(
            mode == "exhaustive"
            and not bundle.excluded_documents
            and pages_supplied >= pages_total
        ),
    }


def section_summary(bundle: ContextBundle) -> dict:
    """How much of the section structure the bundle actually covers.

    Sections are keyed by (document_id, section_heading), matching the
    grouping used by section-based assembly. Aliased duplicate pages count as
    supplied pages, exactly like the coverage receipt.
    """
    page_sources = [s for s in bundle.sources if s.kind == "document_page"]
    aliases = sum(s.text.count("[alias: ") for s in page_sources)
    sections_supplied = getattr(bundle, "sections_supplied", None)
    if sections_supplied is None:
        sections_supplied = len({
            (s.document_id, s.section_heading or "") for s in page_sources
        })
    sections_total = getattr(bundle, "sections_total", sections_supplied)
    return {
        "sections_supplied": sections_supplied,
        "sections_total": sections_total,
        "pages_supplied": len(page_sources) + aliases,
    }


def assemble_investigation_context(
    conn: sqlite3.Connection,
    company_ids: list[int] | int,
    question: str,
    budget: int | None = None,
    mode: str = "hybrid",
) -> ContextBundle:
    if mode not in COVERAGE_MODES:
        raise ValueError(f"unknown coverage mode {mode!r}; expected one of {COVERAGE_MODES}")
    budget = budget or config.CONTEXT_BUDGET_TOKENS
    ids = [company_ids] if isinstance(company_ids, int) else list(company_ids)
    companies = _companies(conn, ids)
    if not companies:
        raise ValueError("no companies found for the investigation")
    sources: list[EvidenceSource] = []

    def add(kind: str, text: str, **meta) -> None:
        sources.append(EvidenceSource(
            evidence_id=f"S{len(sources) + 1}", text=text, kind=kind, **meta
        ))

    profile = "\n".join(
        f"COMPANY: {c['name']} ({c['ticker']}), SEC CIK {c['cik'] or 'n/a'}." for c in companies
    )
    add("digest", profile + "\nCOVERAGE: annual 10-K filings secured from SEC EDGAR for each "
        "company above. All figures below come from those filings.", document_title="Company profile")
    add("metric_digest", _metric_digest(conn, companies), document_title="Financial metrics digest")
    add("event_digest", _event_digest(conn, companies), document_title="Event timeline")
    add("statement_digest", _statement_digest(conn, companies), document_title="Management statements")

    used = sum(savant.estimate_tokens(s.text) for s in sources)
    terms = question_terms(question)
    placeholders = ",".join("?" for _ in ids)
    docs = conn.execute(
        f"SELECT d.id, d.company_id, d.title, d.fiscal_year, c.ticker FROM documents d "
        f"JOIN companies c ON c.id = d.company_id WHERE d.company_id IN ({placeholders}) "
        f"AND d.document_type IN ('10-K', 'upload') ORDER BY d.fiscal_year DESC",
        ids,
    ).fetchall()

    candidates: list[tuple[float, int, int, sqlite3.Row, sqlite3.Row]] = []
    for doc in docs:
        pages = conn.execute(
            "SELECT page_number, extracted_text, section_heading FROM document_pages "
            "WHERE document_id = ? ORDER BY page_number",
            (doc["id"],),
        ).fetchall()
        for page in pages:
            text_lower = page["extracted_text"].lower()
            hits = sum(text_lower.count(term) for term in terms)
            score = _section_priority(page["section_heading"]) * 10 + min(hits, 60)
            candidates.append((score, doc["id"], page["page_number"], page, doc))

    company_rank = {company_id: rank for rank, company_id in enumerate(ids)}
    if mode == "exhaustive":
        # every page of every selected document, in chronological reading order
        ordered = sorted(candidates, key=lambda c: (
            company_rank.get(c[4]["company_id"], len(company_rank)),
            c[4]["fiscal_year"] or 0, c[4]["id"], c[2]))
    elif mode == "hybrid":
        # all pages of the primary company first (most relevant first), then
        # the ranked pages of the peer companies
        primary_id = ids[0]
        ordered = sorted(candidates, key=lambda c: (
            0 if c[4]["company_id"] == primary_id else 1,
            -c[0], -(c[4]["fiscal_year"] or 0), c[2]))
    else:  # focused: pure ranking
        ordered = sorted(candidates, key=lambda c: (
            -c[0], -(c[4]["fiscal_year"] or 0), c[2]))

    selected: list[tuple[float, int, int, sqlite3.Row, sqlite3.Row]] = []
    seen_pages: dict[str, tuple[int, int]] = {}
    aliases: dict[tuple[int, int], list[str]] = {}

    # Sections are the semantic unit: group pages by (document, heading).
    # Pages stay the provenance unit, but a high-value Item 7 is supplied as a
    # whole section instead of being half-included by a page-level budget.
    sections: dict[tuple[int, str], list[tuple[float, int, int, sqlite3.Row, sqlite3.Row]]] = {}
    for candidate in ordered:
        key = (candidate[1], candidate[3]["section_heading"] or "")
        sections.setdefault(key, []).append(candidate)
    for pages in sections.values():
        pages.sort(key=lambda c: c[2])
    primary_id = ids[0]

    def section_rank(item) -> tuple:
        _key, pages = item
        doc = pages[0][4]
        best = max(page[0] for page in pages)
        first_page = pages[0][2]
        if mode == "exhaustive":
            return (company_rank.get(doc["company_id"], len(company_rank)),
                    doc["fiscal_year"] or 0, doc["id"], first_page)
        if mode == "hybrid":
            return (0 if doc["company_id"] == primary_id else 1,
                    -best, -(doc["fiscal_year"] or 0), doc["id"], first_page)
        return (-best, -(doc["fiscal_year"] or 0), doc["id"], first_page)

    state = {
        "used": used,
        "seen": seen_pages,
        "aliases": aliases,
        "selected": selected,
        "sections": set(),
        "supplied_pages": set(),
    }

    def attempt(page_state: dict, candidate) -> bool:
        score, doc_id, page_number, page, doc = candidate
        normalized = _normalized_text(page["extracted_text"])
        if normalized and normalized in page_state["seen"]:
            # identical page already supplied: keep the canonical [S#] and
            # record this occurrence as an alias instead of a second source
            canonical = page_state["seen"][normalized]
            alias = f"[alias: {doc['title']} p.{page_number}]"
            alias_cost = savant.estimate_tokens(alias)
            if page_state["used"] + alias_cost > budget:
                return False
            page_state["aliases"].setdefault(canonical, []).append(alias)
            page_state["used"] += alias_cost
            page_state["sections"].add((doc_id, page["section_heading"] or ""))
            page_state["supplied_pages"].add((doc_id, page_number))
            return True
        cost = savant.estimate_tokens(page["extracted_text"]) + 30
        if page_state["used"] + cost > budget:
            return False
        page_state["used"] += cost
        if normalized:
            page_state["seen"][normalized] = (doc_id, page_number)
        page_state["selected"].append(candidate)
        page_state["sections"].add((doc_id, page["section_heading"] or ""))
        page_state["supplied_pages"].add((doc_id, page_number))
        return True

    def snapshot(page_state: dict) -> dict:
        return {
            "used": page_state["used"],
            "seen": dict(page_state["seen"]),
            "aliases": {key: list(value) for key, value in page_state["aliases"].items()},
            "selected": list(page_state["selected"]),
            "sections": set(page_state["sections"]),
            "supplied_pages": set(page_state["supplied_pages"]),
        }

    # 1. whole sections first: the best section for the mode is supplied together
    for _key, pages in sorted(sections.items(), key=section_rank):
        trial = snapshot(state)
        if all(attempt(trial, candidate) for candidate in pages):
            state = trial

    # 2. leftover ranked pages fill whatever budget the sections left behind
    for candidate in ordered:
        if (candidate[1], candidate[2]) in state["supplied_pages"]:
            continue
        attempt(state, candidate)

    selected = state["selected"]
    aliases = state["aliases"]

    # Order for the middle: keep documents grouped per company and
    # chronological, but inside each document put the weakest page first and
    # the most relevant page last (closest to the question).
    selected.sort(key=lambda item: (
        company_rank.get(item[4]["company_id"], len(company_rank)),
        item[4]["fiscal_year"] or 0,
        item[4]["id"],
        item[0],
        item[2],
    ))
    for score, doc_id, page_number, page, doc in selected:
        text = page["extracted_text"]
        for alias in aliases.get((doc_id, page_number), []):
            text = text.rstrip() + "\n" + alias
        add("document_page", text, document_id=doc_id,
            document_title=doc["title"], page_number=page_number,
            section_heading=page["section_heading"], fiscal_year=doc["fiscal_year"])

    included_doc_ids = {item[1] for item in selected}
    excluded = [doc["title"] for doc in docs if doc["id"] not in included_doc_ids]
    periods = sorted({doc["fiscal_year"] for doc in docs
                      if doc["id"] in included_doc_ids and doc["fiscal_year"]})
    return _SectionedContextBundle(
        sources=sources,
        estimated_tokens=state["used"],
        context_budget=budget,
        document_count=len(included_doc_ids),
        reporting_periods=periods,
        excluded_documents=excluded,
        sections_supplied=len(state["sections"]),
        sections_total=len(sections),
    )


def render_context(bundle: ContextBundle) -> str:
    """Turn the bundle into prompt text with citable [S#] markers."""
    parts: list[str] = []
    for source in bundle.sources:
        location = ""
        if source.kind == "document_page":
            location = f" | {source.document_title} | page {source.page_number}"
            if source.section_heading:
                location += f" | section: {source.section_heading[:120]}"
        else:
            location = f" | {source.document_title or source.kind}"
        parts.append(f"[SOURCE {source.evidence_id}]{location}\n{source.text}\n[/SOURCE {source.evidence_id}]")
    return "\n\n".join(parts)
