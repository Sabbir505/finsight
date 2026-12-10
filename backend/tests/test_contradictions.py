import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import config, db  # noqa: E402
from app.services import contradictions  # noqa: E402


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


def _document(conn, fiscal_year=2024, company_id=1):
    cursor = conn.execute(
        "INSERT INTO documents(company_id, title, document_type, fiscal_year, content_hash, "
        "extraction_status) VALUES (?, ?, '10-K', ?, ?, 'extracted')",
        (company_id, f"10-K FY{fiscal_year}", fiscal_year, f"hash-{company_id}-{fiscal_year}"),
    )
    conn.commit()
    return cursor.lastrowid


def _metric(conn, metric_name, fiscal_year, value, *, company_id=1, document_id=None,
            reporting_basis="reported", source_xbrl_tag=None, source_page=None):
    conn.execute(
        "INSERT INTO financial_metrics(company_id, document_id, metric_name, value, fiscal_year, "
        "fiscal_period, reporting_basis, source_xbrl_tag, source_page) "
        "VALUES (?, ?, ?, ?, ?, 'FY', ?, ?, ?)",
        (company_id, document_id, metric_name, value, fiscal_year, reporting_basis,
         source_xbrl_tag, source_page),
    )
    conn.commit()


def _statement(conn, document_id, text, page=10, category="strategy", company_id=1):
    conn.execute(
        "INSERT INTO management_statements(company_id, document_id, statement_text, "
        "statement_category, source_page) VALUES (?, ?, ?, ?, ?)",
        (company_id, document_id, text, category, page),
    )
    conn.commit()


def test_metric_restatement_high_severity(conn):
    document_id = _document(conn, 2024)
    _metric(conn, "revenue", 2024, 1000.0, document_id=document_id, source_page=40,
            source_xbrl_tag="us-gaap:Revenues")
    _metric(conn, "revenue", 2024, 1100.0, document_id=document_id, source_page=41,
            source_xbrl_tag="us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax")

    candidates = contradictions.find_metric_restatements(conn)

    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate["contradiction_type"] == "metric_restatement"
    assert candidate["severity"] == "high"  # 9.09% relative difference
    assert candidate["could_be_legitimate"] is True
    assert candidate["company_id"] == 1
    assert candidate["source_document_id"] == document_id
    assert candidate["source_page"] == 40
    assert "1,000" in candidate["claim_a"] and "1,100" in candidate["claim_b"]
    assert candidate["id"].startswith("metric_restatement:")
    assert candidate["id"] == contradictions.find_metric_restatements(conn)[0]["id"]


def test_metric_restatement_low_severity(conn):
    _metric(conn, "revenue", 2024, 1000.0, source_xbrl_tag="tag-a")
    _metric(conn, "revenue", 2024, 1005.0, source_xbrl_tag="tag-b")

    candidates = contradictions.find_metric_restatements(conn)

    assert len(candidates) == 1
    assert candidates[0]["severity"] == "low"


def test_equal_values_or_other_years_are_not_flagged(conn):
    _metric(conn, "revenue", 2024, 1000.0, source_xbrl_tag="tag-a")
    _metric(conn, "revenue", 2024, 1000.0, source_xbrl_tag="tag-b")
    _metric(conn, "revenue", 2025, 1200.0)

    assert contradictions.find_metric_restatements(conn) == []


def test_statement_vs_outcome_revenue(conn):
    document_id = _document(conn, 2024)
    _metric(conn, "revenue", 2024, 1000.0)
    _metric(conn, "revenue", 2025, 900.0)
    _statement(conn, document_id, "Record data center revenue grew sharply.", page=12)

    candidates = contradictions.find_statement_vs_outcome(conn)

    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate["contradiction_type"] == "statement_vs_outcome"
    assert candidate["severity"] == "medium"
    assert candidate["claim_a"].startswith("Record data center")
    assert "FY2025 revenue changed -10.0%" in candidate["claim_b"]
    assert candidate["source_document_id"] == document_id
    assert candidate["source_page"] == 12
    assert candidate["could_be_legitimate"] is False


def test_statement_vs_outcome_operating_margin(conn):
    document_id = _document(conn, 2024)
    _metric(conn, "revenue", 2024, 1000.0)
    _metric(conn, "operating_income", 2024, 200.0)  # 20% margin
    _metric(conn, "revenue", 2025, 1100.0)
    _metric(conn, "operating_income", 2025, 110.0)  # 10% margin
    _statement(conn, document_id, "We expanded operating leverage.", page=13)

    candidates = contradictions.find_statement_vs_outcome(conn)

    assert len(candidates) == 1
    assert "operating margin changed" in candidates[0]["claim_b"]


def test_statement_that_agrees_is_not_flagged(conn):
    document_id = _document(conn, 2024)
    _metric(conn, "revenue", 2024, 1000.0)
    _metric(conn, "revenue", 2025, 1200.0)
    _statement(conn, document_id, "Revenue grew on strong demand.")
    _statement(conn, document_id, "We maintain a disciplined cost structure.")

    assert contradictions.find_statement_vs_outcome(conn) == []


def test_clean_data_produces_no_candidates(conn):
    document_id = _document(conn, 2024)
    for year, value in ((2024, 1000.0), (2025, 1200.0)):
        _metric(conn, "revenue", year, value, document_id=document_id)
        _metric(conn, "net_income", year, value / 5, document_id=document_id)
    _statement(conn, document_id, "Revenue grew year over year.")

    assert contradictions.generate_candidates(conn) == []


def test_contradictions_endpoint(client, conn):
    document_id = _document(conn, 2024)
    _metric(conn, "revenue", 2024, 1000.0, document_id=document_id)
    _metric(conn, "revenue", 2024, 1100.0, document_id=document_id)
    _metric(conn, "revenue", 2025, 900.0)
    _statement(conn, document_id, "Record revenue grew.", page=12)

    response = client.get("/api/contradictions", params={"company_id": 1})

    assert response.status_code == 200
    payload = response.json()
    types = {item["contradiction_type"] for item in payload}
    assert types == {"metric_restatement", "statement_vs_outcome"}
    assert all(item["company_id"] == 1 for item in payload)
    # unknown company is still a clean 404 from the shared dependency
    assert client.get("/api/contradictions", params={"company_id": 999}).status_code == 404
