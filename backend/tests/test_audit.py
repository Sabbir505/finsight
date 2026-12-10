import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import config, db  # noqa: E402
from app.services import audit, risk_diff, statements  # noqa: E402


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    """Fresh SQLite database with the full schema and the NVIDIA company row."""
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    connection = db.init_db()
    db.seed_company(connection, name="NVIDIA Corporation", ticker="NVDA",
                    cik="0001045810", exchange="NASDAQ", industry="Semiconductors")
    connection.commit()
    yield connection
    connection.close()


@pytest.fixture()
def client(conn, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app)


def _document(conn, fiscal_year=2024, company_id=1, document_type="10-K",
              publication_date=None):
    cursor = conn.execute(
        "INSERT INTO documents(company_id, title, document_type, fiscal_year, publication_date, "
        "content_hash, extraction_status) VALUES (?, ?, ?, ?, ?, ?, 'extracted')",
        (company_id, f"{document_type} FY{fiscal_year}", document_type, fiscal_year,
         publication_date or f"{fiscal_year}-12-31",
         f"hash-{company_id}-{document_type}-{fiscal_year}"),
    )
    conn.commit()
    return cursor.lastrowid


def _metric(conn, metric_name, fiscal_year, value, company_id=1):
    conn.execute(
        "INSERT INTO financial_metrics(company_id, metric_name, value, fiscal_year, "
        "fiscal_period, reporting_basis) VALUES (?, ?, ?, ?, 'FY', 'reported')",
        (company_id, metric_name, value, fiscal_year),
    )
    conn.commit()


def _statement(conn, document_id, text, category="strategy", expected_period=None,
               page=10, company_id=1):
    cursor = conn.execute(
        "INSERT INTO management_statements(company_id, document_id, statement_text, "
        "statement_category, expected_period, source_page) VALUES (?, ?, ?, ?, ?, ?)",
        (company_id, document_id, text, category, expected_period, page),
    )
    conn.commit()
    return cursor.lastrowid


def _page(conn, document_id, page_number, text, heading="ITEM 1A. RISK FACTORS"):
    conn.execute(
        "INSERT INTO document_pages(document_id, page_number, extracted_text, section_heading) "
        "VALUES (?, ?, ?, ?)", (document_id, page_number, text, heading))
    conn.commit()


def _statement_row(conn, statement_id):
    return conn.execute("SELECT * FROM management_statements WHERE id = ?",
                        (statement_id,)).fetchone()


def test_classify_statement_taxonomy_and_horizon():
    assert statements.classify_statement(
        "We expect data center revenue to grow next fiscal year."
    ) == ("revenue_demand", "next_year")
    assert statements.classify_statement(
        "Over the next three to five years we plan to increase capital expenditures."
    ) == ("capex", "medium_term")
    assert statements.classify_statement(
        "Gross margin may compress as competition intensifies.") == ("margin", "open_ended")
    assert statements.classify_statement(
        "We believe AI is a large opportunity.") == ("other", "open_ended")


def test_link_statement_metrics_maps_category_and_expected_year(conn):
    document_id = _document(conn, 2024)
    revenue_id = _statement(conn, document_id, "We expect data center revenue to grow.")
    margin_id = _statement(conn, document_id, "We expect gross margin to expand.",
                           expected_period="FY2026")
    strategy_id = _statement(conn, document_id, "We plan to focus on our strategy.")

    links = statements.link_statement_metrics(conn, 1)
    by_id = {link["statement_id"]: link for link in links}

    assert by_id[revenue_id]["metric_names"] == ["revenue"]
    assert by_id[revenue_id]["expected_year"] == 2025  # filing year + 1
    assert by_id[margin_id]["metric_names"] == ["gross_profit", "operating_income"]
    assert by_id[margin_id]["expected_year"] == 2026  # parsed from FY2026
    assert strategy_id not in by_id


def test_deterministic_outcome_hit_miss_and_no_evidence(conn):
    document_id = _document(conn, 2024)
    growth = _statement_row(conn, _statement(
        conn, document_id, "We expect revenue to grow.", expected_period="FY2025"))

    hit = audit.deterministic_outcome(conn, growth, {"revenue": {2024: 1000.0, 2025: 1200.0}})
    assert hit["outcome"] == "realized"
    assert "revenue" in hit["note"]

    partial = audit.deterministic_outcome(conn, growth, {"revenue": {2024: 1000.0, 2025: 1020.0}})
    assert partial["outcome"] == "partially"

    miss = audit.deterministic_outcome(conn, growth, {"revenue": {2024: 1000.0, 2025: 900.0}})
    assert miss["outcome"] == "missed"

    no_evidence = audit.deterministic_outcome(conn, growth, {})
    assert no_evidence["outcome"] == "not_evaluable"


def test_deterministic_outcome_for_a_decline_claim(conn):
    document_id = _document(conn, 2024)
    decline = _statement_row(conn, _statement(
        conn, document_id, "We expect margins to compress.", expected_period="FY2025"))

    result = audit.deterministic_outcome(
        conn, decline, {"operating_income": {2024: 200.0, 2025: 150.0}})
    assert result["outcome"] == "realized"

    wrong_way = audit.deterministic_outcome(
        conn, decline, {"operating_income": {2024: 200.0, 2025: 240.0}})
    assert wrong_way["outcome"] == "missed"


def test_adjudicate_with_fake_judge_then_deterministic_fallback(conn):
    document_id = _document(conn, 2024)
    _metric(conn, "revenue", 2024, 1000.0)
    _metric(conn, "revenue", 2025, 1200.0)
    first = _statement(conn, document_id, "We expect revenue to grow.", expected_period="FY2025")
    _statement(conn, document_id, "We expect revenue to grow next fiscal year.",
               expected_period="FY2025")

    packets = []

    def judge(packet):
        packets.append(packet)
        return {"outcome": "partially", "rationale": "demand grew but less than promised"}

    result = audit.adjudicate(conn, 1, judge=judge, limit=10)

    assert result["processed"] == 2
    assert result["by_status"]["partially"] == 2
    assert len(packets) == 2
    assert packets[0]["expected_year"] == 2025
    assert packets[0]["metrics"][0]["metric"] == "revenue"
    assert packets[0]["page"] is None  # no page rows in this fixture
    row = _statement_row(conn, first)
    assert row["outcome_status"] == "partially"
    assert "demand grew" in row["outcome_notes"]

    # already-adjudicated statements are skipped; a new one uses the deterministic path
    _statement(conn, document_id, "We expect revenue to grow.", expected_period="FY2025")
    result = audit.adjudicate(conn, 1, judge=None, limit=10)
    assert result["processed"] == 1
    assert result["by_status"]["realized"] == 1

    # an invalid judge verdict is refused rather than stored
    _statement(conn, document_id, "We expect revenue to grow.", expected_period="FY2025")
    audit.adjudicate(conn, 1, judge=lambda packet: {"outcome": "vibes"}, limit=10)
    last = conn.execute("SELECT outcome_status FROM management_statements ORDER BY id DESC "
                        "LIMIT 1").fetchone()
    assert last["outcome_status"] == "not_evaluable"


def test_scorecard_aggregation(conn, client):
    older = _document(conn, 2023)
    newer = _document(conn, 2024)
    rows = [
        (_statement(conn, older, "Revenue promise", category="revenue_demand"), "realized"),
        (_statement(conn, older, "Revenue promise two", category="revenue_demand"), "missed"),
        (_statement(conn, newer, "Revenue promise three", category="revenue_demand"), "partially"),
        (_statement(conn, newer, "Margin promise", category="margin"), "reversed"),
        (_statement(conn, newer, "Margin caveat", category="margin"), "not_evaluable"),
        (_statement(conn, newer, "Strategy note", category="strategy"), "pending"),
    ]
    for statement_id, status in rows:
        conn.execute("UPDATE management_statements SET outcome_status = ? WHERE id = ?",
                     (status, statement_id))
    conn.commit()

    card = audit.scorecard(conn, 1)

    assert card["company"] == "NVDA"
    assert card["total"] == 6
    assert card["evaluable"] == 4
    assert card["by_status"] == {"realized": 1, "partially": 1, "missed": 1,
                                 "reversed": 1, "not_evaluable": 1, "pending": 1}
    by_category = {item["category"]: item for item in card["by_category"]}
    assert set(by_category) == {"margin", "revenue_demand"}  # pending-only category is dropped
    assert by_category["revenue_demand"]["total"] == 3
    assert by_category["revenue_demand"]["hit_rate"] == pytest.approx(1 / 3)
    assert by_category["revenue_demand"]["optimism_bias"] == 0  # one miss, one hit
    assert by_category["margin"]["hit_rate"] == 0.0
    assert by_category["margin"]["optimism_bias"] == 1
    calibration = {item["fiscal_year"]: item for item in card["calibration"]}
    assert calibration[2023]["hit_rate"] == 0.5
    assert calibration[2024]["hit_rate"] == 0.0

    endpoint = client.get("/api/management-scorecard", params={"company_id": 1})
    assert endpoint.status_code == 200
    assert endpoint.json()["by_status"] == card["by_status"]


def test_risk_changes_between_consecutive_10ks(conn, client):
    older = _document(conn, 2023)
    newer = _document(conn, 2024)
    shared = "The company depends on a limited number of suppliers for wafer fabrication."
    old_only = "A prolonged pandemic could disrupt our manufacturing operations significantly."
    new_only = "New export controls could restrict our ability to sell in certain countries."
    _page(conn, older, 1, f"{shared} {old_only}")
    _page(conn, newer, 1, f"{shared} {new_only}")

    changes = risk_diff.risk_changes(conn, 1)

    assert len(changes) == 1
    assert changes[0]["from_year"] == 2023
    assert changes[0]["to_year"] == 2024
    assert changes[0]["counts"] == {"added": 1, "removed": 1, "unchanged": 1}
    assert changes[0]["added"] == [new_only]
    assert changes[0]["removed"] == [old_only]
    assert client.get("/api/risk-changes", params={"company_id": 1}).json() == changes


def test_what_changed_endpoint(client, conn):
    older = _document(conn, 2023, publication_date="2023-12-31")
    newer = _document(conn, 2024, publication_date="2024-12-31")
    _page(conn, older, 1, "An old risk about component shortages across the supply chain remains.")
    _page(conn, newer, 1, "A new risk about export controls restricting sales in some countries.")
    _metric(conn, "revenue", 2023, 1000.0)
    _metric(conn, "revenue", 2024, 1200.0)

    response = client.get("/api/what-changed", params={"company_id": 1})

    assert response.status_code == 200
    payload = response.json()
    assert payload["latest_document"]["fiscal_year"] == 2024
    assert payload["previous_document"]["fiscal_year"] == 2023
    assert payload["risk"]["added"] == [
        "A new risk about export controls restricting sales in some countries."]
    assert payload["risk"]["removed"] == [
        "An old risk about component shortages across the supply chain remains."]
    metric = {item["metric"]: item for item in payload["metrics"]}["revenue"]
    assert metric["latest_year"] == 2024
    assert metric["latest_value"] == 1200.0
    assert metric["previous_value"] == 1000.0
    assert metric["change_pct"] == 20.0


def test_documents_before_filter_replays_the_corpus(client, conn):
    old = _document(conn, 2023, publication_date="2023-06-01")
    new = _document(conn, 2024, publication_date="2024-06-01")

    replayed = client.get("/api/documents", params={"before": "2023-12-31"}).json()

    assert [document["id"] for document in replayed] == [old]
    assert {document["id"] for document in client.get("/api/documents").json()} == {old, new}
