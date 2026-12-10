"""Financial event intelligence.

Deterministic events are derived from reported metrics with explicit rules
(thresholds recorded in the event description). Each event points back at
the source document and page of the metric that triggered it.
"""

from __future__ import annotations

import json
import sqlite3

from . import calculations

# rules: (metric, category, threshold description)
REVENUE_GROWTH_PCT = 0.10
MARGIN_DELTA_PP = 0.02       # 2 percentage points
NET_INCOME_SWING_PCT = 0.30
CAPEX_GROWTH_PCT = 0.30
RD_GROWTH_PCT = 0.30
WORKING_CAPITAL_GAP_PP = 0.25
DEBT_CHANGE_PCT = 0.20


def _series(conn: sqlite3.Connection, company_id: int, metric: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM financial_metrics WHERE company_id = ? AND metric_name = ? "
        "AND fiscal_period = 'FY' ORDER BY fiscal_year",
        (company_id, metric),
    ).fetchall()


def _pct(value: float) -> str:
    return f"{value * 100:+.1f}%"


def _usd(value: float) -> str:
    for scale, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(value) >= scale:
            return f"${value / scale:,.1f}{suffix}"
    return f"${value:,.0f}"


def _add_event(
    conn: sqlite3.Connection,
    company_id: int,
    *,
    title: str,
    category: str,
    description: str,
    event_date: str | None,
    fiscal_year: int | None,
    metric_row: sqlite3.Row | None,
    evidence_text: str,
    related_metrics: list[str],
    confidence: float = 1.0,
    status: str = "extracted",
) -> int | None:
    dedupe = f"{company_id}|{category}|{fiscal_year}|{title}"
    cur = conn.execute(
        """
        INSERT OR IGNORE INTO financial_events(company_id, event_title, event_category,
            description, event_date, fiscal_year, source_document_id, source_page,
            source_section, evidence_text, related_metrics, confidence, extraction_status, dedupe_key)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            company_id, title, category, description, event_date, fiscal_year,
            metric_row["document_id"] if metric_row else None,
            metric_row["source_page"] if metric_row else None,
            metric_row["source_section"] if metric_row else None,
            evidence_text, json.dumps(related_metrics), confidence, status, dedupe,
        ),
    )
    return int(cur.lastrowid) if cur.rowcount else None


def detect_deterministic_events(conn: sqlite3.Connection, company_id: int) -> dict:
    created = 0

    def add(**kwargs) -> None:
        nonlocal created
        if _add_event(conn, company_id, **kwargs) is not None:
            created += 1

    revenue = _series(conn, company_id, "revenue")
    by_year = {row["fiscal_year"]: row for row in revenue}
    for prev, cur in zip(revenue, revenue[1:]):
        result = calculations.growth(cur["value"], prev["value"])
        if result.value is None:
            continue
        if result.value >= REVENUE_GROWTH_PCT:
            add(title=f"Revenue grew {_pct(result.value)} in FY{cur['fiscal_year']}",
                category="revenue_growth",
                description=(f"Revenue increased from {_usd(prev['value'])} to {_usd(cur['value'])} "
                             f"({_pct(result.value)}), above the {REVENUE_GROWTH_PCT:.0%} detection threshold."),
                event_date=cur["period_end"], fiscal_year=cur["fiscal_year"], metric_row=cur,
                evidence_text=calculations.serialize_inputs(result.inputs),
                related_metrics=["revenue"])
        elif result.value <= -REVENUE_GROWTH_PCT:
            add(title=f"Revenue contracted {_pct(result.value)} in FY{cur['fiscal_year']}",
                category="revenue_contraction",
                description=(f"Revenue fell from {_usd(prev['value'])} to {_usd(cur['value'])} "
                             f"({_pct(result.value)})."),
                event_date=cur["period_end"], fiscal_year=cur["fiscal_year"], metric_row=cur,
                evidence_text=calculations.serialize_inputs(result.inputs),
                related_metrics=["revenue"])

    for metric, name, category_up, category_down in (
        ("gross_profit", "gross_margin", "gross_margin_expansion", "gross_margin_compression"),
        ("operating_income", "operating_margin", "operating_margin_expansion", "operating_margin_compression"),
    ):
        profits = {row["fiscal_year"]: row for row in _series(conn, company_id, metric)}
        for year, row in profits.items():
            if year not in by_year or year - 1 not in by_year or year - 1 not in profits:
                continue
            margin = calculations.margin(row["value"], by_year[year]["value"], name)
            prev_margin = calculations.margin(profits[year - 1]["value"], by_year[year - 1]["value"], name)
            if margin.value is None or prev_margin.value is None:
                continue
            delta = margin.value - prev_margin.value
            if abs(delta) >= MARGIN_DELTA_PP:
                up = delta > 0
                add(title=f"{name.replace('_', ' ').title()} {'expanded' if up else 'compressed'} "
                          f"{(delta * 100):+.1f}pp in FY{year}",
                    category=category_up if up else category_down,
                    description=(f"{name.replace('_', ' ')} moved from {prev_margin.value:.1%} to "
                                 f"{margin.value:.1%} (change {(delta * 100):+.1f} percentage points; "
                                 f"threshold {MARGIN_DELTA_PP * 100:.0f}pp)."),
                    event_date=row["period_end"], fiscal_year=year, metric_row=row,
                    evidence_text=calculations.serialize_inputs({"margin": margin.inputs,
                                                                "previous_margin": prev_margin.inputs}),
                    related_metrics=[metric, "revenue"])

    net_income = _series(conn, company_id, "net_income")
    for prev, cur in zip(net_income, net_income[1:]):
        result = calculations.growth(cur["value"], prev["value"])
        if (result.value is not None and abs(result.value) >= NET_INCOME_SWING_PCT) or (
            prev["value"] > 0 > cur["value"]
        ):
            add(title=f"Net income moved {_pct(result.value) if result.value is not None else 'to a loss'} "
                      f"in FY{cur['fiscal_year']}",
                category="net_income_swing",
                description=(f"Net income changed from {_usd(prev['value'])} to {_usd(cur['value'])}."),
                event_date=cur["period_end"], fiscal_year=cur["fiscal_year"], metric_row=cur,
                evidence_text=calculations.serialize_inputs(result.inputs),
                related_metrics=["net_income"])

    for metric, threshold, category, label in (
        ("capex", CAPEX_GROWTH_PCT, "capex_increase", "Capital expenditure"),
        ("research_and_development", RD_GROWTH_PCT, "rd_increase", "R&D expense"),
    ):
        rows = _series(conn, company_id, metric)
        for prev, cur in zip(rows, rows[1:]):
            result = calculations.growth(cur["value"], prev["value"])
            if result.value is not None and result.value >= threshold:
                add(title=f"{label} rose {_pct(result.value)} in FY{cur['fiscal_year']}",
                    category=category,
                    description=(f"{label} increased from {_usd(prev['value'])} to {_usd(cur['value'])} "
                                 f"({_pct(result.value)}; threshold {threshold:.0%})."),
                    event_date=cur["period_end"], fiscal_year=cur["fiscal_year"], metric_row=cur,
                    evidence_text=calculations.serialize_inputs(result.inputs),
                    related_metrics=[metric])

    inventory = {row["fiscal_year"]: row for row in _series(conn, company_id, "inventory")}
    receivables = {row["fiscal_year"]: row for row in _series(conn, company_id, "receivables")}
    for label, series in (("Inventory", inventory), ("Receivables", receivables)):
        years = sorted(set(series) & set(by_year))
        for prev_year, year in zip(years, years[1:]):
            wc_growth = calculations.growth(series[year]["value"], series[prev_year]["value"])
            rev_growth = calculations.growth(by_year[year]["value"], by_year[prev_year]["value"])
            if wc_growth.value is None or rev_growth.value is None:
                continue
            gap = wc_growth.value - rev_growth.value
            if gap >= WORKING_CAPITAL_GAP_PP:
                add(title=f"{label} grew {gap * 100:+.0f}pp faster than revenue in FY{year}",
                    category="working_capital_gap",
                    description=(f"{label} changed {_pct(wc_growth.value)} while revenue changed "
                                 f"{_pct(rev_growth.value)}; the {gap * 100:.0f}pp gap exceeds the "
                                 f"{WORKING_CAPITAL_GAP_PP * 100:.0f}pp anomaly threshold. "
                                 f"This is an anomaly signal, not an explanation."),
                    event_date=series[year]["period_end"], fiscal_year=year, metric_row=series[year],
                    evidence_text=calculations.serialize_inputs({"working_capital_growth": wc_growth.inputs,
                                                                "revenue_growth": rev_growth.inputs}),
                    related_metrics=[label.lower(), "revenue"])

    debt = _series(conn, company_id, "long_term_debt")
    for prev, cur in zip(debt, debt[1:]):
        result = calculations.growth(cur["value"], prev["value"])
        if result.value is not None and abs(result.value) >= DEBT_CHANGE_PCT:
            add(title=f"Long-term debt changed {_pct(result.value)} in FY{cur['fiscal_year']}",
                category="debt_change",
                description=(f"Long-term debt moved from {_usd(prev['value'])} to {_usd(cur['value'])}."),
                event_date=cur["period_end"], fiscal_year=cur["fiscal_year"], metric_row=cur,
                evidence_text=calculations.serialize_inputs(result.inputs),
                related_metrics=["long_term_debt"])

    conn.commit()
    return {"events_created": created}


def build_event_relationships(conn: sqlite3.Connection, company_id: int) -> dict:
    """Deterministic relationships between events.

    Chain relationships only assert temporal order. Demand-chain links are
    explicitly labelled as *possible* cause with low confidence - the system
    never asserts causation from correlation.
    """
    events = conn.execute(
        "SELECT * FROM financial_events WHERE company_id = ? ORDER BY fiscal_year, id",
        (company_id,),
    ).fetchall()
    created = 0

    def rel(source: int, target: int, rel_type: str, explanation: str, confidence: float) -> None:
        nonlocal created
        cur = conn.execute(
            "INSERT OR IGNORE INTO event_relationships(source_event_id, target_event_id, "
            "relationship_type, explanation, confidence) VALUES (?,?,?,?,?)",
            (source, target, rel_type, explanation, confidence),
        )
        created += cur.rowcount

    by_category: dict[str, list[sqlite3.Row]] = {}
    for event in events:
        by_category.setdefault(event["event_category"], []).append(event)
    for category, group in by_category.items():
        for prev, cur in zip(group, group[1:]):
            rel(prev["id"], cur["id"], "precedes",
                f"Consecutive '{category}' events in FY{prev['fiscal_year']} and FY{cur['fiscal_year']}. "
                "Temporal ordering only.", 1.0)

    growth_years = {e["fiscal_year"]: e for e in by_category.get("revenue_growth", [])}
    for category, label in (
        ("capex_increase", "capital expenditure"),
        ("working_capital_gap", "working-capital buildup"),
        ("rd_increase", "R&D spending"),
    ):
        for event in by_category.get(category, []):
            source = growth_years.get(event["fiscal_year"])
            if source is not None:
                rel(source["id"], event["id"], "possible_cause",
                    f"Revenue growth in FY{event['fiscal_year']} temporally coincides with the "
                    f"{label} event. This is an association, NOT established causation; it is "
                    "listed so the investigation can examine the evidence.", 0.4)
    conn.commit()
    return {"relationships_created": created}
