from app.schemas import Claim, EvidenceSource
from app.services import evidence

import pytest


def _source(eid="S1", text="Revenue was 60,922 million and margin was 74.6%.", **kwargs):
    return EvidenceSource(evidence_id=eid, document_id=1, page_number=10, text=text, **kwargs)


@pytest.fixture(autouse=True)
def investigation_row(conn):
    conn.execute(
        "INSERT INTO documents(id, company_id, title, document_type, content_hash, extraction_status) "
        "VALUES (1, 1, '10-K', '10-K', 'h-doc', 'parsed')")
    conn.execute(
        "INSERT INTO investigations(id, company_id, title, research_question) VALUES (1, 1, 't', 'q')")
    conn.commit()


def test_verified_claim(conn):
    claim = Claim(claim_id="C1", text="Revenue reached $60.9 billion with 74.6% margin.",
                  claim_type="FACT", evidence_ids=["S1"])
    summary = evidence.validate_claims(conn, 1, [claim], {"S1": _source()}, [])
    assert summary["verified"] == 1
    row = conn.execute("SELECT validation_status FROM evidence_references WHERE claim_id = 'C1'").fetchone()
    assert row["validation_status"] == "verified"


def test_claim_with_unmatched_figure_is_unverifiable(conn):
    claim = Claim(claim_id="C2", text="Revenue reached $99.9 billion.",
                  claim_type="FACT", evidence_ids=["S1"])
    summary = evidence.validate_claims(conn, 1, [claim], {"S1": _source()}, [])
    assert summary["unverifiable"] == 1
    row = conn.execute("SELECT validation_notes FROM evidence_references WHERE claim_id = 'C2'").fetchone()
    assert "not found" in row["validation_notes"]


def test_fact_without_evidence_is_unsupported(conn):
    claim = Claim(claim_id="C3", text="Margins doubled.", claim_type="FACT", evidence_ids=[])
    summary = evidence.validate_claims(conn, 1, [claim], {}, [])
    assert summary["unsupported"] == 1
    assert summary["unsupported_claims"] == ["C3"]


def test_unknown_evidence_id(conn):
    claim = Claim(claim_id="C4", text="Revenue grew.", claim_type="FACT", evidence_ids=["S9"])
    summary = evidence.validate_claims(conn, 1, [claim], {"S1": _source()}, [])
    assert summary["unverifiable"] == 1
    row = conn.execute("SELECT validation_notes FROM evidence_references WHERE claim_id = 'C4'").fetchone()
    assert "S9" in row["validation_notes"]


def test_check_claim_always_unverifiable(conn):
    claim = Claim(claim_id="C5", text="Possibly a supply issue.", claim_type="CHECK", evidence_ids=["S1"])
    summary = evidence.validate_claims(conn, 1, [claim], {"S1": _source()}, [])
    assert summary["unverifiable"] == 1


def test_calculation_claim_matches_calc_values(conn):
    claim = Claim(claim_id="C6", text="Revenue CAGR was 23.0%.",
                  claim_type="CALCULATION", evidence_ids=["S1"])
    summary = evidence.validate_claims(conn, 1, [claim], {"S1": _source("S1", "Annual data.")}, [0.23])
    assert summary["verified"] == 1


def test_inference_without_evidence_is_unverifiable_not_unsupported(conn):
    claim = Claim(claim_id="C7", text="Growth appears demand-driven.",
                  claim_type="INFERENCE", evidence_ids=[])
    summary = evidence.validate_claims(conn, 1, [claim], {}, [])
    assert summary["unverifiable"] == 1
    assert summary["unsupported"] == 0


def test_typed_claim_matches_calculation_record(conn):
    claim = Claim(claim_id="C10", text="Revenue CAGR was computed from the annual figures.",
                  claim_type="CALCULATION", evidence_ids=["S1"],
                  metric="Revenue CAGR", period="FY2020", value=23.0, unit="%")
    records = [{"metric_name": "revenue_cagr", "fiscal_year": 2020, "value": 23.0, "unit": "%"}]
    summary = evidence.validate_claims(conn, 1, [claim], {"S1": _source("S1", "Annual data.")},
                                       calculation_records=records)
    assert summary["verified"] == 1
    row = conn.execute("SELECT validation_status FROM evidence_references WHERE claim_id = 'C10'").fetchone()
    assert row["validation_status"] == "verified"


def test_typed_claim_contradicts_calculation_record(conn):
    claim = Claim(claim_id="C11", text="Revenue CAGR was 23.0%.",
                  claim_type="CALCULATION", evidence_ids=["S1"],
                  metric="Revenue CAGR", period="FY2020", value=23.0, unit="%")
    records = [{"metric_name": "Revenue CAGR", "fiscal_year": 2020, "value": 18.0, "unit": "%"}]
    summary = evidence.validate_claims(conn, 1, [claim], {"S1": _source("S1", "Annual data.")},
                                       calculation_records=records)
    assert summary["contradictory"] == 1
    row = conn.execute("SELECT validation_notes FROM evidence_references WHERE claim_id = 'C11'").fetchone()
    assert "Revenue CAGR" in row["validation_notes"]
    assert "FY2020" in row["validation_notes"]


def test_claim_period_mismatched_source_is_unverifiable(conn):
    source = _source("S1", "Revenue was 60,922 million.", fiscal_year=2015,
                     document_title="NVIDIA Corporation 10-K FY2015")
    claim = Claim(claim_id="C12", text="Revenue was 60,922 million.",
                  claim_type="FACT", evidence_ids=["S1"], period="FY2020")
    summary = evidence.validate_claims(conn, 1, [claim], {"S1": source})
    assert summary["unverifiable"] == 1
    row = conn.execute("SELECT validation_notes FROM evidence_references WHERE claim_id = 'C12'").fetchone()
    assert "source period FY2015 does not match claim period FY2020" in row["validation_notes"]


def test_claim_entity_mismatched_source_is_unverifiable(conn):
    source = _source("S1", "Revenue was 60,922 million.", fiscal_year=2020,
                     document_title="NVIDIA Corporation 10-K FY2020")
    claim = Claim(claim_id="C13", text="Revenue was 60,922 million.",
                  claim_type="FACT", evidence_ids=["S1"], entity="AMD")
    summary = evidence.validate_claims(conn, 1, [claim], {"S1": source})
    assert summary["unverifiable"] == 1
    row = conn.execute("SELECT validation_notes FROM evidence_references WHERE claim_id = 'C13'").fetchone()
    assert "does not match claim entity 'AMD'" in row["validation_notes"]


def test_flat_calc_values_still_accepted_as_keyword(conn):
    claim = Claim(claim_id="C14", text="Revenue CAGR was 23.0%.",
                  claim_type="CALCULATION", evidence_ids=["S1"])
    summary = evidence.validate_claims(conn, 1, [claim],
                                       {"S1": _source("S1", "Annual data.")},
                                       calc_values=[0.23])
    assert summary["verified"] == 1


def test_extract_numbers_ignores_bare_years():
    numbers = evidence.extract_numbers("In FY2024 revenue was $60.9B, up 125%.")
    values = [value for value, _ in numbers]
    assert 2024 not in values
    assert 60_900_000_000 in values
    assert 125 in values
