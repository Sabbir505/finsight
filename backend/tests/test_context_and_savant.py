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


def _insert_document(conn, doc_id, company_id, title, year, pages):
    conn.execute(
        "INSERT INTO documents(id, company_id, title, document_type, fiscal_year, content_hash, extraction_status) "
        "VALUES (?, ?, ?, '10-K', ?, ?, 'parsed')",
        (doc_id, company_id, title, year, f"hash-{doc_id}"),
    )
    for page_number, text in enumerate(pages, 1):
        conn.execute(
            "INSERT INTO document_pages(document_id, page_number, extracted_text, section_heading) "
            "VALUES (?, ?, ?, 'ITEM 8. FINANCIAL STATEMENTS')",
            (doc_id, page_number, text),
        )
    conn.commit()


def test_context_coverage_modes(conn):
    pages = [f"ITEM 8. FINANCIAL STATEMENTS revenue page {n} " + "filler " * 100
             for n in range(1, 13)]
    _insert_document(conn, 1, 1, "10-K FY2024", 2024, pages)

    exhaustive = context.assemble_investigation_context(
        conn, 1, "revenue", budget=100_000, mode="exhaustive")
    exhaustive_pages = [s for s in exhaustive.sources if s.kind == "document_page"]
    assert len(exhaustive_pages) == 12
    receipt = context.coverage_receipt(exhaustive, "exhaustive", 12)
    assert receipt["exhaustive"] is True
    assert receipt["pages_supplied"] == 12
    assert receipt["pages_total"] == 12
    assert receipt["documents_supplied"] == 1
    assert receipt["documents_excluded"] == 0

    focused = context.assemble_investigation_context(
        conn, 1, "revenue", budget=1500, mode="focused")
    focused_pages = [s for s in focused.sources if s.kind == "document_page"]
    assert 0 < len(focused_pages) < 12
    focused_receipt = context.coverage_receipt(focused, "focused", 12)
    assert focused_receipt["mode"] == "focused"
    assert focused_receipt["exhaustive"] is False

    hybrid = context.assemble_investigation_context(conn, 1, "revenue", budget=1500)
    assert 0 < len([s for s in hybrid.sources if s.kind == "document_page"]) < 12


def test_context_hybrid_prioritises_primary_company(conn):
    conn.execute("INSERT INTO companies(name, ticker, cik) VALUES ('AMD', 'AMD', '0000002488')")
    conn.commit()
    _insert_document(conn, 1, 1, "NVDA 10-K FY2024", 2024,
                     [f"revenue nvda page {n} " * 50 for n in range(1, 4)])
    _insert_document(conn, 2, 2, "AMD 10-K FY2024", 2024,
                     [f"revenue amd page {n} " * 50 for n in range(1, 4)])

    bundle = context.assemble_investigation_context(
        conn, [2, 1], "revenue", budget=100_000, mode="hybrid")
    page_sources = [s for s in bundle.sources if s.kind == "document_page"]
    assert len(page_sources) == 6
    assert {s.document_id for s in page_sources[:3]} == {2}  # caller's first company wins


def test_context_dedupes_identical_pages_across_years(conn):
    shared = "ITEM 8. FINANCIAL STATEMENTS " + "risk factors boilerplate " * 40
    _insert_document(conn, 1, 1, "10-K FY2015", 2015, [shared, "unique 2015 " * 40])
    _insert_document(conn, 2, 1, "10-K FY2016", 2016, [shared, "unique 2016 " * 40])

    bundle = context.assemble_investigation_context(
        conn, 1, "risk factors", budget=100_000, mode="exhaustive")
    page_sources = [s for s in bundle.sources if s.kind == "document_page"]
    assert len(page_sources) == 3  # four pages, the identical one supplied once
    canonical = [s for s in page_sources if "[alias: " in s.text]
    assert len(canonical) == 1
    assert canonical[0].fiscal_year == 2015 and canonical[0].page_number == 1
    assert "10-K FY2016 p.1" in canonical[0].text
    receipt = context.coverage_receipt(bundle, "exhaustive", 4)
    assert receipt["pages_supplied"] == 4

    naive = sum(savant.estimate_tokens(text) + 30
                for text in (shared, "unique 2015 " * 40, shared, "unique 2016 " * 40))
    digest_tokens = sum(savant.estimate_tokens(s.text)
                        for s in bundle.sources if s.kind != "document_page")
    assert bundle.estimated_tokens < naive + digest_tokens


def test_context_places_most_relevant_page_last(conn):
    _insert_document(conn, 1, 1, "10-K FY2024", 2024, [
        "general business description " * 10,
        "revenue revenue revenue " * 30,
        "revenue appears once",
    ])
    bundle = context.assemble_investigation_context(
        conn, 1, "revenue", budget=100_000, mode="exhaustive")
    assert bundle.sources[0].kind == "digest"
    page_sources = [s for s in bundle.sources if s.kind == "document_page"]
    assert [s.page_number for s in page_sources] == [1, 3, 2]


class _FakeResponse:
    def __init__(self, status_code, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload or {}
        self.text = text

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            request = httpx.Request("POST", "https://api.subq.ai/v1/responses")
            raise httpx.HTTPStatusError(
                f"HTTP {self.status_code}", request=request,
                response=httpx.Response(self.status_code, request=request, text=self.text))


class _RecordingClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.payloads: list[dict] = []

    def post(self, url, json=None, headers=None):
        self.payloads.append(dict(json) if json is not None else None)
        return self.responses.pop(0)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_call_sends_native_json_schema(monkeypatch):
    monkeypatch.setattr(config, "SUBQ_API_KEY", "test")
    client = _RecordingClient([_FakeResponse(200, {"output_text": '{"ok": true}'})])
    monkeypatch.setattr(savant.httpx, "Client", lambda timeout: client)

    assert savant.call("hello", response_schema={"type": "object"},
                       schema_name="plan") == {"output_text": '{"ok": true}'}
    assert client.payloads[0]["text"] == {
        "format": {"type": "json_schema", "name": "plan", "strict": True,
                   "schema": {"type": "object"}}
    }


def test_structured_call_falls_back_when_json_schema_rejected(monkeypatch):
    monkeypatch.setattr(config, "SUBQ_API_KEY", "test")
    client = _RecordingClient([
        _FakeResponse(400, text='Invalid request: unsupported field "text.format"'),
        _FakeResponse(200, {"output_text": '{"sub_questions": ["a", "b", "c"]}'}),
    ])
    monkeypatch.setattr(savant.httpx, "Client", lambda timeout: client)

    parsed, _raw, _text = savant.structured_call(
        "plan", response_schema={"type": "object"}, schema_name="plan")
    assert parsed == {"sub_questions": ["a", "b", "c"]}
    assert len(client.payloads) == 2
    assert "text" in client.payloads[0]
    assert "text" not in client.payloads[1]


def test_call_does_not_fall_back_for_unrelated_400(monkeypatch):
    monkeypatch.setattr(config, "SUBQ_API_KEY", "test")
    client = _RecordingClient([_FakeResponse(400, text="unknown model")])
    monkeypatch.setattr(savant.httpx, "Client", lambda timeout: client)

    with pytest.raises(savant.SavantError):
        savant.call("hello", response_schema={"type": "object"}, retries=0)
    assert len(client.payloads) == 1


def test_run_investigation_multi_pass_with_plan(conn, monkeypatch):
    investigation_id = investigations.create_investigation(conn, 1, "How did revenue evolve?")
    calls = []

    def fake_structured_call(prompt, **kwargs):
        calls.append({"prompt": prompt, **kwargs})
        if len(calls) == 1:
            plan = {"sub_questions": ["What changed?", "Why did it change?", "How large was it?"]}
            return plan, {"usage": {"input_tokens": 50, "output_tokens": 5}}, json.dumps(plan)
        report = {"executive_summary": "Revenue evolved.", "claims": []}
        return report, {"usage": {"input_tokens": 100, "output_tokens": 10}}, json.dumps(report)

    monkeypatch.setattr(savant, "structured_call", fake_structured_call)

    result = investigations.run_investigation(conn, investigation_id)
    assert result["status"] == "completed"
    assert len(calls) == 2
    assert calls[0]["max_output_tokens"] == 2000
    assert calls[0]["response_schema"]["properties"]["sub_questions"]["maxItems"] == 6
    assert "What changed?" in calls[1]["prompt"]

    steps = conn.execute(
        "SELECT status, payload, result FROM ingestion_jobs "
        "WHERE job_type = 'investigation_step' ORDER BY id").fetchall()
    assert [step["status"] for step in steps] == ["completed", "completed", "completed"]
    payloads = [json.loads(step["payload"]) for step in steps]
    assert [payload["pass"] for payload in payloads] == ["P0", "P1", "P2"]
    assert payloads[0]["route"] == "trend"
    assert payloads[0]["status"] == "completed"
    assert json.loads(steps[1]["result"])["output"]["sub_questions"][0] == "What changed?"

    context_run = conn.execute(
        "SELECT * FROM context_runs WHERE investigation_id = ?", (investigation_id,)).fetchone()
    meta = json.loads(context_run["sources_meta"])
    assert meta["coverage_receipt"]["mode"] == "hybrid"
    assert meta["coverage_receipt"]["pages_total"] == 0
    assert context_run["document_count"] == 0


def test_run_investigation_continues_when_plan_fails(conn, monkeypatch):
    investigation_id = investigations.create_investigation(conn, 1, "Compare margins")
    calls = []

    def fake_structured_call(prompt, **kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            raise savant.SavantError("plan pass exploded")
        report = {"executive_summary": "Report still written.", "claims": []}
        return report, {"usage": {"input_tokens": 1, "output_tokens": 1}}, json.dumps(report)

    monkeypatch.setattr(savant, "structured_call", fake_structured_call)

    result = investigations.run_investigation(conn, investigation_id)
    assert result["status"] == "completed"
    steps = conn.execute(
        "SELECT status, payload FROM ingestion_jobs "
        "WHERE job_type = 'investigation_step' ORDER BY id").fetchall()
    assert [step["status"] for step in steps] == ["completed", "failed", "completed"]
    plan_payload = json.loads(steps[1]["payload"])
    assert plan_payload["pass"] == "P1"
    assert plan_payload["status"] == "failed"
    assert json.loads(steps[0]["payload"])["route"] == "comparison"


def test_context_supplies_whole_sections_before_leftover_pages(conn):
    conn.execute(
        "INSERT INTO documents(company_id, title, document_type, fiscal_year, content_hash, extraction_status) "
        "VALUES (1, '10-K FY2024', '10-K', 2024, 'section-hash', 'parsed')")
    pages = [
        (1, "revenue " * 30, "ITEM 7. MANAGEMENT DISCUSSION"),   # best page, high section
        (2, "misc " * 60, "ITEM 7. MANAGEMENT DISCUSSION"),       # weak page, same section
        (3, "revenue " * 5, "ITEM 1. BUSINESS"),                  # medium pages
        (4, "revenue " * 5, "ITEM 1. BUSINESS"),
    ]
    for page_number, text, heading in pages:
        conn.execute(
            "INSERT INTO document_pages(document_id, page_number, extracted_text, section_heading) "
            "VALUES (1, ?, ?, ?)", (page_number, text, heading))
    conn.commit()

    # Focused ranking alone would pick page 1 then pages 3 and 4; whole-section
    # selection supplies Item 7 completely (pages 1 and 2) instead.
    bundle = context.assemble_investigation_context(conn, 1, "revenue", budget=300, mode="focused")
    supplied = sorted(s.page_number for s in bundle.sources if s.kind == "document_page")
    assert supplied == [1, 2]
    assert context.section_summary(bundle) == {
        "sections_supplied": 1, "sections_total": 2, "pages_supplied": 2}

    everything = context.assemble_investigation_context(
        conn, 1, "revenue", budget=100_000, mode="exhaustive")
    assert context.section_summary(everything) == {
        "sections_supplied": 2, "sections_total": 2, "pages_supplied": 4}


def test_reading_notes_are_cached_across_runs(conn, monkeypatch):
    conn.execute(
        "INSERT INTO financial_metrics(company_id, metric_name, value, unit, fiscal_year, "
        "fiscal_period, reporting_basis) VALUES (1, 'revenue', 1000, 'USD', 2024, 'FY', 'reported')")
    conn.execute(
        "INSERT INTO documents(company_id, title, document_type, fiscal_year, content_hash, extraction_status) "
        "VALUES (1, '10-K FY2024', '10-K', 2024, 'notes-hash', 'parsed')")
    conn.commit()
    note_calls = []

    def fake_structured_call(prompt, **kwargs):
        if prompt.startswith("READING NOTES for"):
            note_calls.append(prompt)
            return {"notes": "Revenue appeared in FY2024."}, {}, "{}"
        if kwargs.get("schema_name") == "investigation_plan":
            return {"sub_questions": ["What moved?", "Why?", "How large?"]}, {}, "{}"
        return ({"executive_summary": "Report.", "claims": []},
                {"usage": {"input_tokens": 1, "output_tokens": 1}}, "{}")

    monkeypatch.setattr(savant, "structured_call", fake_structured_call)
    first = investigations.create_investigation(conn, 1, "How did revenue evolve?")
    investigations.run_investigation(conn, first)
    assert len(note_calls) == 1

    second = investigations.create_investigation(conn, 1, "How did revenue evolve?")
    investigations.run_investigation(conn, second)
    assert len(note_calls) == 1  # cache hit: zero new reading-note calls
    cached = conn.execute(
        "SELECT COUNT(*) FROM ingestion_jobs WHERE job_type = 'reading_note'").fetchone()[0]
    assert cached == 1


def test_repair_pass_replaces_failed_claims(conn, monkeypatch):
    investigation_id = investigations.create_investigation(conn, 1, "Why did revenue change?")
    repair_prompts = []

    def fake_structured_call(prompt, **kwargs):
        schema_name = kwargs.get("schema_name")
        if schema_name == "investigation_plan":
            return {"sub_questions": ["What changed?", "Why?", "How large?"]}, {}, "{}"
        if schema_name == "claim_repair":
            repair_prompts.append(prompt)
            return {"claims": [{"claim_id": "C1",
                                "text": "NVIDIA Corporation is the subject.",
                                "claim_type": "FACT", "evidence_ids": ["S1"]}]}, {}, "{}"
        report = {"executive_summary": "Report.", "claims": [
            {"claim_id": "C1", "text": "Invented figure 123456789.",
             "claim_type": "FACT", "evidence_ids": ["S99"]}]}
        return report, {"usage": {"input_tokens": 10, "output_tokens": 5}}, json.dumps(report)

    monkeypatch.setattr(savant, "structured_call", fake_structured_call)
    result = investigations.run_investigation(conn, investigation_id)
    assert result["status"] == "completed"
    assert len(repair_prompts) == 1
    assert "Invented figure" in repair_prompts[0]

    stored = conn.execute(
        "SELECT structured_response FROM investigation_messages "
        "WHERE investigation_id = ? AND role = 'assistant'", (investigation_id,)).fetchone()
    claims = json.loads(stored["structured_response"])["claims"]
    assert claims[0]["text"] == "NVIDIA Corporation is the subject."

    refs = conn.execute(
        "SELECT validation_status FROM evidence_references "
        "WHERE investigation_id = ? AND claim_id = 'C1'", (investigation_id,)).fetchall()
    assert [row["validation_status"] for row in refs] == ["verified"]

    payloads = [json.loads(step["payload"]) for step in conn.execute(
        "SELECT payload FROM ingestion_jobs WHERE job_type = 'investigation_step' ORDER BY id")]
    assert any(payload.get("phase") == "repair" and payload.get("status") == "completed"
               for payload in payloads)


def test_coverage_limitations_list_uncovered_year_company_cells(conn):
    _insert_document(conn, 1, 1, "10-K FY2019", 2019, ["revenue 2019 " * 20])
    _insert_document(conn, 2, 1, "10-K FY2020", 2020, ["revenue 2020 " * 20])
    bundle = context.assemble_investigation_context(
        conn, 1, "revenue history 2018-2021", budget=100_000, mode="exhaustive")
    assert bundle.reporting_periods == [2019, 2020]

    plan = {"sub_questions": ["a", "b", "c"], "coverage": [
        {"sub_question": "a", "years": ["FY2018", "FY2019"]},
        {"sub_question": "b", "years": ["FY2020", "FY2021"]},
    ]}
    assert investigations.coverage_limitations(plan, bundle, ["NVDA"]) == [
        "Coverage: no evidence supplied for FY2018",
        "Coverage: no evidence supplied for FY2021",
    ]
    assert investigations.coverage_limitations(plan, bundle, ["NVDA", "AMD"]) == [
        "Coverage: no evidence supplied for FY2018 (NVDA)",
        "Coverage: no evidence supplied for FY2018 (AMD)",
        "Coverage: no evidence supplied for FY2021 (NVDA)",
        "Coverage: no evidence supplied for FY2021 (AMD)",
    ]


def test_plan_requires_and_parses_coverage_matrix(conn, monkeypatch):
    _insert_document(conn, 1, 1, "10-K FY2024", 2024, ["revenue " * 20])
    question = "Why did revenue change between 2013 and 2024?"
    bundle = context.assemble_investigation_context(
        conn, 1, question, budget=100_000, mode="hybrid")
    prompt = investigations.build_plan_prompt(bundle, question, "causal")
    assert "COVERAGE MATRIX REQUIRED" in prompt
    assert investigations._mentions_multiple_years(question) is True
    assert investigations._mentions_multiple_years("What was revenue in 2024?") is False

    investigation_id = investigations.create_investigation(conn, 1, question)

    def fake_structured_call(prompt, **kwargs):
        return ({"sub_questions": ["a", "b", "c"],
                 "coverage": [{"sub_question": "a", "years": ["FY2013-FY2014"]}]}, {}, "{}")

    monkeypatch.setattr(savant, "structured_call", fake_structured_call)
    plan = investigations.plan_investigation(
        conn, investigation_id, bundle, question, "causal")
    assert plan["coverage"] == [{"sub_question": "a", "years": [2013, 2014]}]


def _lookup_tool() -> dict:
    return {"type": "function", "function": {
        "name": "lookup_metric",
        "description": "look up a metric",
        "parameters": {"type": "object", "properties": {
            "company": {"type": "string"}, "metric": {"type": "string"},
            "fiscal_year": {"type": "integer"}},
            "required": ["company", "metric", "fiscal_year"]}}}


def test_call_runs_function_call_and_sends_output_back(monkeypatch):
    monkeypatch.setattr(config, "SUBQ_API_KEY", "test")
    first = {"id": "resp_1", "output": [
        {"type": "function_call", "name": "lookup_metric",
         "arguments": '{"company": "NVDA", "metric": "revenue", "fiscal_year": 2024}',
         "call_id": "call_1"}]}
    second = {"id": "resp_2", "output": [
        {"type": "message", "content": [
            {"type": "output_text", "text": "Revenue was 1000."}]}]}
    client = _RecordingClient([_FakeResponse(200, first), _FakeResponse(200, second)])
    monkeypatch.setattr(savant.httpx, "Client", lambda timeout: client)
    seen = {}

    def impl(company, metric, fiscal_year):
        seen.update(company=company, metric=metric, fiscal_year=fiscal_year)
        return {"value": 1000, "unit": "USD"}

    data = savant.call("prompt", tools=[_lookup_tool()],
                       tool_impls={"lookup_metric": impl})
    assert seen == {"company": "NVDA", "metric": "revenue", "fiscal_year": 2024}
    assert len(client.payloads) == 2
    sent = [item for item in client.payloads[1]["input"]
            if item.get("type") == "function_call_output"]
    assert sent == [{"type": "function_call_output", "call_id": "call_1",
                     "output": '{"value": 1000, "unit": "USD"}'}]
    assert savant.extract_text(data) == "Revenue was 1000."


def test_call_tool_errors_become_output_strings(monkeypatch):
    monkeypatch.setattr(config, "SUBQ_API_KEY", "test")
    first = {"output": [
        {"type": "function_call", "name": "missing_tool",
         "arguments": '{"x": 1}', "call_id": "call_9"},
        {"type": "function_call", "name": "known",
         "arguments": "not json", "call_id": "call_10"}]}
    second = {"output": [{"content": [{"type": "output_text", "text": "ok"}]}]}
    client = _RecordingClient([_FakeResponse(200, first), _FakeResponse(200, second)])
    monkeypatch.setattr(savant.httpx, "Client", lambda timeout: client)

    data = savant.call("prompt", tools=[_lookup_tool()],
                       tool_impls={"known": lambda **kwargs: 1})
    outputs = [item["output"] for item in client.payloads[1]["input"]
               if item.get("type") == "function_call_output"]
    assert outputs[0].startswith("Error: unknown tool")
    assert outputs[1].startswith("Error: invalid arguments")
    assert savant.extract_text(data) == "ok"


def test_call_includes_previous_response_id(monkeypatch):
    monkeypatch.setattr(config, "SUBQ_API_KEY", "test")
    client = _RecordingClient([_FakeResponse(200, {"output_text": "hi"})])
    monkeypatch.setattr(savant.httpx, "Client", lambda timeout: client)
    savant.call("hello", previous_response_id="resp_prev")
    assert client.payloads[0]["previous_response_id"] == "resp_prev"

    default_client = _RecordingClient([_FakeResponse(200, {"output_text": "hi"})])
    monkeypatch.setattr(savant.httpx, "Client", lambda timeout: default_client)
    savant.call("hello")
    assert "previous_response_id" not in default_client.payloads[0]


def test_investigation_tools_query_db_and_calculate(conn):
    conn.execute(
        "INSERT INTO financial_metrics(company_id, metric_name, value, unit, fiscal_year, "
        "fiscal_period, reporting_basis, source_page) "
        "VALUES (1, 'revenue', 1000, 'USD', 2024, 'FY', 'reported', 12)")
    conn.commit()
    impls = investigations.tool_implementations(conn)
    assert impls["lookup_metric"](company="NVDA", metric="revenue", fiscal_year=2024) == {
        "value": 1000, "unit": "USD", "source_page": 12, "document_id": None}
    assert "error" in impls["lookup_metric"](
        company="NOPE", metric="revenue", fiscal_year=2024)
    assert impls["calculate"](metric="margin", value_a=50, value_b=200)["value"] == 0.25
    assert impls["calculate"](metric="growth", value_a=120, value_b=100)["value"] == pytest.approx(0.2)
    assert impls["calculate"](metric="fcf", value_a=300, value_b=100)["value"] == 200
    assert "error" in impls["calculate"](metric="nope", value_a=1, value_b=2)


def test_report_pass_gets_tools_and_plan_response_id(conn, monkeypatch):
    investigation_id = investigations.create_investigation(conn, 1, "How did revenue evolve?")
    calls = []

    def fake_structured_call(prompt, **kwargs):
        calls.append(kwargs)
        if kwargs.get("schema_name") == "investigation_plan":
            return {"sub_questions": ["a", "b", "c"]}, {"id": "resp_plan"}, "{}"
        report = {"executive_summary": "Report.", "claims": []}
        return report, {}, "{}"

    monkeypatch.setattr(savant, "structured_call", fake_structured_call)
    investigations.run_investigation(conn, investigation_id)

    assert calls[0].get("previous_response_id") is None  # plan is not chained
    report_kwargs = calls[-1]
    assert [tool["function"]["name"] for tool in report_kwargs["tools"]] == [
        "lookup_metric", "calculate"]
    assert set(report_kwargs["tool_impls"]) == {"lookup_metric", "calculate"}
    assert report_kwargs["previous_response_id"] == "resp_plan"

