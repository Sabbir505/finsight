import json

import httpx
import pytest

from app import config
from app.services import context, investigations, savant


def test_parse_json_response_tolerates_fences_and_prose():
    assert savant.parse_json_response('```json\n{"a": 1}\n```') == {"a": 1}
    assert savant.parse_json_response('Here is the result: {"a": 2} hope it helps') == {"a": 2}


def test_extract_text_from_output_array():
    data = {"output": [{"content": [{"type": "output_text", "text": "hello"}]}]}
    assert savant.extract_text(data) == "hello"
    assert savant.extract_text({"output_text": "direct"}) == "direct"


def test_extract_usage():
    usage = savant.extract_usage({"usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}})
    assert usage == {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}
    assert savant.extract_usage({}) is None


def test_coerce_response_fills_missing_fields():
    response, warnings = investigations.coerce_response(
        {"executive_summary": "Summary", "claims": [{"text": "Rev was 5", "claim_type": "FACT"}]}, "Q?")
    assert response.research_question == "Q?"
    assert response.claims[0].claim_id == "C1"
    assert response.claims[0].evidence_ids == []
    assert response.key_findings == []


def test_coerce_response_bad_claim_type_becomes_check():
    response, _ = investigations.coerce_response(
        {"claims": [{"claim_id": "C9", "text": "x", "claim_type": "GUESS"}]}, "Q?")
    assert response.claims[0].claim_type == "CHECK"


def test_context_assembly_respects_budget(conn):
    conn.execute(
        "INSERT INTO documents(company_id, title, document_type, fiscal_year, content_hash, extraction_status) "
        "VALUES (1, '10-K FY2024', '10-K', 2024, 'h1', 'parsed')")
    for page in range(1, 51):
        conn.execute(
            "INSERT INTO document_pages(document_id, page_number, extracted_text, section_heading) "
            "VALUES (1, ?, ?, ?)",
            (page, ("ITEM 8. FINANCIAL STATEMENTS revenue data " * 40) + f" page {page}",
             "ITEM 8. FINANCIAL STATEMENTS"))
    conn.commit()
    bundle = context.assemble_investigation_context(conn, 1, "How did revenue evolve?", budget=5000)
    assert bundle.estimated_tokens <= 5000
    assert bundle.document_count == 1
    assert bundle.reporting_periods == [2024]
    ids = [s.evidence_id for s in bundle.sources]
    assert ids == [f"S{i}" for i in range(1, len(ids) + 1)]
    # not everything fits: the remainder is recorded, never silently dropped
    assert sum(1 for s in bundle.sources if s.kind == "document_page") < 50


def test_context_excludes_unbudgeted_documents(conn):
    for doc_id, year in ((1, 2020), (2, 2021)):
        conn.execute(
            "INSERT INTO documents(id, company_id, title, document_type, fiscal_year, content_hash, extraction_status) "
            "VALUES (?, 1, ?, '10-K', ?, ?, 'parsed')", (doc_id, f"10-K {year}", year, f"h{doc_id}"))
        for page in range(1, 21):
            conn.execute(
                "INSERT INTO document_pages(document_id, page_number, extracted_text) VALUES (?, ?, ?)",
                (doc_id, page, "revenue table " * 60))
    conn.commit()
    bundle = context.assemble_investigation_context(conn, 1, "revenue", budget=3000)
    assert len(bundle.excluded_documents) >= 1


class _FakeClient:
    calls = 0

    def __init__(self, exc):
        self.exc = exc

    def post(self, *args, **kwargs):
        type(self).calls += 1
        raise self.exc

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_call_retries_fast_transport_failures(monkeypatch):
    monkeypatch.setattr(config, "SUBQ_API_KEY", "test")
    _FakeClient.calls = 0
    exc = httpx.ConnectError("connection refused")
    monkeypatch.setattr(savant.httpx, "Client", lambda timeout: _FakeClient(exc))
    monkeypatch.setattr(savant.time, "sleep", lambda s: None)
    with pytest.raises(savant.SavantError):
        savant.call("hello", retries=2)
    assert _FakeClient.calls == 3  # initial attempt + 2 retries


def test_call_fails_fast_after_long_transport_failure(monkeypatch):
    monkeypatch.setattr(config, "SUBQ_API_KEY", "test")
    _FakeClient.calls = 0
    exc = httpx.RemoteProtocolError("Server disconnected without sending a response.")
    monkeypatch.setattr(savant.httpx, "Client", lambda timeout: _FakeClient(exc))
    monkeypatch.setattr(savant.time, "sleep", lambda s: None)
    monkeypatch.setattr(savant, "LONG_REQUEST_S", -1)  # pretend the attempt ran for minutes
    with pytest.raises(savant.SavantError, match="smaller context budget"):
        savant.call("hello", retries=2)
    assert _FakeClient.calls == 1  # no doomed retries
