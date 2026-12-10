import json

from app.services import extraction


def _facts() -> dict:
    def entry(end, val, form="10-K", start=None, filed="2025-01-01", fp="FY"):
        item = {"end": end, "val": val, "form": form, "filed": filed, "fp": fp,
                "accn": "0000-25-000001"}
        if start:
            item["start"] = start
        return item

    return {"facts": {"us-gaap": {
        "Revenues": {"units": {"USD": [
            entry("2024-01-28", 60_922_000_000, start="2023-01-30", filed="2024-02-21"),
            entry("2023-01-29", 26_974_000_000, start="2022-01-31", filed="2023-02-24"),
            # quarterly fact must be ignored
            entry("2024-04-28", 10_000_000_000, form="10-Q", start="2024-01-29", fp="Q1"),
            # non-annual flow window must be ignored
            entry("2024-07-28", 2_000_000_000, start="2024-04-29", form="10-Q", fp="Q2"),
        ]}},
        "GrossProfit": {"units": {"USD": [
            entry("2024-01-28", 44_301_000_000, start="2023-01-30"),
        ]}},
    }}}


def test_extract_annual_metrics_only_annual_10k(conn, tmp_path):
    conn.execute(
        "INSERT INTO documents(company_id, title, document_type, fiscal_year, content_hash, extraction_status) "
        "VALUES (1, '10-K FY2024', '10-K', 2024, 'h1', 'parsed')")
    conn.execute(
        "INSERT INTO documents(company_id, title, document_type, fiscal_year, content_hash, extraction_status) "
        "VALUES (1, '10-K FY2023', '10-K', 2023, 'h2', 'parsed')")
    conn.execute(
        "INSERT INTO document_pages(document_id, page_number, extracted_text) VALUES "
        "(1, 66, 'Revenue from customers 60,922 gross profit 44,301')")
    conn.commit()
    facts_path = tmp_path / "facts.json"
    facts_path.write_text(json.dumps(_facts()))

    result = extraction.extract_annual_metrics(conn, 1, facts_path)
    assert result["metrics_inserted"] == 3  # revenue FY2024 + FY2023, gross profit FY2024
    rows = conn.execute(
        "SELECT metric_name, fiscal_year, fiscal_period, value, source_page FROM financial_metrics "
        "ORDER BY metric_name, fiscal_year").fetchall()
    revenue = [r for r in rows if r["metric_name"] == "revenue"]
    assert [r["fiscal_year"] for r in revenue] == [2023, 2024]
    assert all(r["fiscal_period"] == "FY" for r in rows)
    assert revenue[1]["value"] == 60_922_000_000
    # page attribution: value appears on page 66 with the "revenue" hint
    assert revenue[1]["source_page"] == 66


def test_extract_skips_years_without_document(conn, tmp_path):
    conn.execute(
        "INSERT INTO documents(company_id, title, document_type, fiscal_year, content_hash, extraction_status) "
        "VALUES (1, '10-K FY2024', '10-K', 2024, 'h1', 'parsed')")
    conn.commit()
    facts_path = tmp_path / "facts.json"
    facts_path.write_text(json.dumps(_facts()))
    result = extraction.extract_annual_metrics(conn, 1, facts_path)
    years = {r["fiscal_year"] for r in conn.execute("SELECT fiscal_year FROM financial_metrics")}
    assert years == {2024}
    assert result["metrics_skipped"] >= 1


def _quarterly_facts(missing_q2: bool = False) -> dict:
    """10-Q YTD revenue 100/220/360 plus 10-K FY 500 (fiscal year ends Dec)."""
    def entry(start, end, val, form="10-Q", filed="2024-11-01"):
        return {"start": start, "end": end, "val": val, "form": form,
                "filed": filed, "accn": "0000-24-000001", "fy": 2024,
                "fp": "FY" if form == "10-K" else "Q3"}

    entries = [
        entry("2024-01-01", "2024-03-31", 100, filed="2024-05-01"),
        # earlier Q2 YTD figure, later restated: the latest filing must win
        entry("2024-01-01", "2024-06-30", 215, filed="2024-08-01"),
        entry("2024-01-01", "2024-06-30", 220, filed="2024-11-01"),
        entry("2024-01-01", "2024-09-30", 360, filed="2024-11-01"),
        # discrete Q3 figure inside the Q3 10-Q: 90 days but not YTD1
        entry("2024-07-01", "2024-09-30", 150, filed="2024-11-01"),
        entry("2024-01-01", "2024-12-31", 500, form="10-K", filed="2025-02-15"),
    ]
    if missing_q2:
        entries = [e for e in entries
                   if not (e["start"] == "2024-01-01" and e["end"] == "2024-06-30")]
    return {"facts": {"us-gaap": {"Revenues": {"units": {"USD": entries}}}}}


def test_quarterly_entries_ytd_to_discrete_quarters():
    quarters = extraction.quarterly_entries(_quarterly_facts(), "Revenues")
    assert set(quarters) == {(2024, "Q1"), (2024, "Q2"), (2024, "Q3"), (2024, "Q4")}
    assert quarters[(2024, "Q1")]["val"] == 100
    assert quarters[(2024, "Q2")]["val"] == 120  # 220 - 100
    assert quarters[(2024, "Q3")]["val"] == 140  # 360 - 220
    assert quarters[(2024, "Q4")]["val"] == 140  # 500 - 360
    # discrete windows are contiguous
    assert quarters[(2024, "Q2")]["start"] == "2024-04-01"
    assert quarters[(2024, "Q4")]["end"] == "2024-12-31"


def test_quarterly_entries_uses_fiscal_year_end_not_calendar():
    # NVIDIA-style January year end: Q1 of FY2025 ends in April 2024.
    entries = [
        {"start": "2024-01-29", "end": "2024-04-28", "val": 100, "form": "10-Q", "filed": "2024-05-30"},
        {"start": "2024-01-29", "end": "2024-07-28", "val": 220, "form": "10-Q", "filed": "2024-08-28"},
        {"start": "2024-01-29", "end": "2024-10-27", "val": 360, "form": "10-Q", "filed": "2024-11-26"},
        {"start": "2024-01-29", "end": "2025-01-26", "val": 500, "form": "10-K", "filed": "2025-02-26"},
    ]
    facts = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": entries}}}}}
    quarters = extraction.quarterly_entries(facts, "Revenues")
    assert set(quarters) == {(2025, "Q1"), (2025, "Q2"), (2025, "Q3"), (2025, "Q4")}
    assert [quarters[(2025, q)]["val"] for q in ("Q1", "Q2", "Q3", "Q4")] == [100, 120, 140, 140]


def _insert_quarterly_docs(conn) -> None:
    """One 10-Q per YTD filing date plus the 10-K, so every stored figure
    has a source document (the extraction never stores sourceless rows)."""
    for index, (pub, form, year) in enumerate((
        ("2024-05-01", "10-Q", 2024),
        ("2024-08-01", "10-Q", 2024),
        ("2024-11-01", "10-Q", 2024),
        ("2025-02-15", "10-K", 2024),
    )):
        conn.execute(
            "INSERT INTO documents(company_id, title, document_type, fiscal_year, publication_date, "
            "content_hash, extraction_status) VALUES (1, ?, ?, ?, ?, ?, 'parsed')",
            (f"AMD {form} {pub}", form, year, pub, f"q{index}"),
        )
    conn.commit()


def test_extract_quarterly_metrics_stores_explicit_bases(conn, tmp_path):
    _insert_quarterly_docs(conn)
    facts_path = tmp_path / "facts.json"
    facts_path.write_text(json.dumps(_quarterly_facts()))

    result = extraction.extract_quarterly_metrics(conn, 1, facts_path)
    assert result["ytd_inserted"] == 3
    assert result["quarterly_inserted"] == 4

    rows = conn.execute(
        "SELECT fiscal_period, value, reporting_basis, source_xbrl_tag, dedupe_key "
        "FROM financial_metrics").fetchall()
    by_period = {row["fiscal_period"]: row for row in rows}
    assert by_period["Q1_YTD"]["value"] == 100
    assert by_period["Q2_YTD"]["value"] == 220
    assert by_period["Q3_YTD"]["value"] == 360
    assert all(by_period[p]["reporting_basis"] == "reported" for p in ("Q1_YTD", "Q2_YTD", "Q3_YTD"))
    assert [by_period[q]["value"] for q in ("Q1", "Q2", "Q3", "Q4")] == [100, 120, 140, 140]
    assert all(by_period[q]["reporting_basis"] == "calculated" for q in ("Q1", "Q2", "Q3", "Q4"))
    assert all(row["source_xbrl_tag"] == "Revenues" for row in rows)
    assert by_period["Q2"]["dedupe_key"] == "1|revenue|2024|Q2|calculated|Revenues"
    assert by_period["Q2_YTD"]["dedupe_key"] == "1|revenue|2024|Q2_YTD|reported|Revenues"


def test_missing_ytd_window_is_skipped_not_guessed(conn, tmp_path):
    _insert_quarterly_docs(conn)
    facts_path = tmp_path / "facts.json"
    facts_path.write_text(json.dumps(_quarterly_facts(missing_q2=True)))
    extraction.extract_quarterly_metrics(conn, 1, facts_path)

    values = dict(conn.execute(
        "SELECT fiscal_period, value FROM financial_metrics WHERE reporting_basis = 'calculated'"))
    assert "Q2" not in values  # no YTD2 - YTD1
    assert "Q3" not in values  # no YTD3 - YTD2 either; never YTD3 - YTD1
    assert values["Q1"] == 100
    assert values["Q4"] == 140  # FY - YTD3 does not need the missing window


def test_quarterly_api_returns_labeled_points_chronologically(client, conn):
    rows = (("Q1_YTD", "reported", 100, "2024-03-31"), ("Q1", "calculated", 100, "2024-03-31"),
            ("Q2_YTD", "reported", 220, "2024-06-30"), ("Q2", "calculated", 120, "2024-06-30"))
    for period, basis, value, end in rows:
        conn.execute(
            "INSERT INTO financial_metrics(company_id, metric_name, value, fiscal_year, fiscal_period, "
            "period_end, reporting_basis, source_page, dedupe_key) "
            "VALUES (1, 'revenue', ?, 2024, ?, ?, ?, 7, ?)",
            (value, period, end, basis, period))
    conn.commit()

    data = client.get("/api/financials/quarterly",
                      params={"company_id": 1, "metric": "revenue"}).json()
    assert data["metric"] == "revenue"
    assert data["company"]["ticker"] == "NVDA"
    assert [p["fiscal_period"] for p in data["points"]] == ["Q1", "Q1_YTD", "Q2", "Q2_YTD"]
    assert [p["reporting_basis"] for p in data["points"]] == [
        "calculated", "reported", "calculated", "reported"]
    assert data["points"][0]["source_page"] == 7

