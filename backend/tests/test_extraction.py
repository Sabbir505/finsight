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
