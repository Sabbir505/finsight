import pymupdf


def test_health_and_settings(client):
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    settings = client.get("/api/settings").json()
    assert "api_key" not in settings
    assert "api_key_configured" in settings


def test_overview_empty_database(client):
    data = client.get("/api/overview").json()
    assert data["company"]["ticker"] == "NVDA"
    assert data["counts"]["documents"] == 0
    assert data["coverage"]["document_count"] == 0


def test_upload_and_document_endpoints(client, tmp_path):
    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_text((72, 72), "ITEM 7. MD&A\nRevenue grew in fiscal 2024.")
    path = tmp_path / "upload.pdf"
    pdf.save(str(path))
    pdf.close()

    with path.open("rb") as handle:
        response = client.post("/api/documents/upload",
                               files={"file": ("upload.pdf", handle, "application/pdf")},
                               data={"title": "Test upload", "fiscal_year": "2024"})
    assert response.status_code == 200, response.text
    document_id = response.json()["document_id"]

    docs = client.get("/api/documents").json()
    assert docs[0]["id"] == document_id
    detail = client.get(f"/api/documents/{document_id}").json()
    assert detail["pages"][0]["page_number"] == 1
    page_text = client.get(f"/api/documents/{document_id}/pages/1").json()
    assert "Revenue grew" in page_text["extracted_text"]
    search = client.get("/api/documents/search", params={"q": "revenue"}).json()
    assert search and search[0]["document_id"] == document_id
    file_response = client.get(f"/api/documents/{document_id}/file")
    assert file_response.status_code == 200
    assert file_response.content[:4] == b"%PDF"

    # duplicate upload is detected, not ingested twice
    with path.open("rb") as handle:
        dup = client.post("/api/documents/upload",
                          files={"file": ("upload.pdf", handle, "application/pdf")},
                          data={"title": "again"})
    assert dup.json()["status"] == "duplicate"


def test_upload_rejects_non_pdf(client, tmp_path):
    path = tmp_path / "x.txt"
    path.write_text("hello")
    with path.open("rb") as handle:
        response = client.post("/api/documents/upload",
                               files={"file": ("x.txt", handle, "text/plain")})
    assert response.status_code == 400


def test_upload_rejects_corrupt_pdf(client, tmp_path):
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"this is not a pdf")
    with path.open("rb") as handle:
        response = client.post("/api/documents/upload",
                               files={"file": ("broken.pdf", handle, "application/pdf")})
    assert response.status_code == 422
    assert "invalid_pdf" in response.json()["detail"]


def test_upload_rejects_oversized_file(client, tmp_path, monkeypatch):
    from app.api import documents as documents_api

    monkeypatch.setattr(documents_api, "MAX_UPLOAD_BYTES", 10)
    path = tmp_path / "big.pdf"
    path.write_bytes(b"%PDF-1.4" + b"0" * 100)
    with path.open("rb") as handle:
        response = client.post("/api/documents/upload",
                               files={"file": ("big.pdf", handle, "application/pdf")})
    assert response.status_code == 413


def test_financials_and_events_endpoints(client, conn):
    conn.execute(
        "INSERT INTO documents(company_id, title, document_type, fiscal_year, content_hash, extraction_status) "
        "VALUES (1, '10-K', '10-K', 2024, 'h', 'extracted')")
    for metric, value in (("revenue", 100.0), ("gross_profit", 80.0), ("operating_income", 50.0),
                          ("net_income", 40.0), ("operating_cash_flow", 45.0), ("capex", 10.0)):
        conn.execute(
            "INSERT INTO financial_metrics(company_id, document_id, metric_name, value, fiscal_year, "
            "fiscal_period, reporting_basis, source_page, dedupe_key) VALUES (1,1,?,?,2024,'FY','reported',10,?)",
            (metric, value, metric))
    conn.execute(
        "INSERT INTO financial_events(company_id, event_title, event_category, fiscal_year, dedupe_key) "
        "VALUES (1, 'Revenue grew', 'revenue_growth', 2024, 'k')")
    conn.commit()

    financials = client.get("/api/financials").json()
    assert financials["derived"][0]["gross_margin"] == 0.8
    assert financials["derived"][0]["free_cash_flow"] == 35.0

    events = client.get("/api/events").json()
    assert events[0]["event_title"] == "Revenue grew"
    assert client.get("/api/events", params={"category": "nope"}).json() == []
    categories = client.get("/api/events/categories").json()
    assert categories[0]["event_category"] == "revenue_growth"


def test_investigation_report_flow(client, conn, monkeypatch):
    from app.services import investigations as inv_module

    def fake_run(connection, investigation_id, budget=None):
        response = {
            "research_question": "How did revenue evolve?",
            "executive_summary": "Revenue grew.",
            "claims": [{"claim_id": "C1", "text": "Revenue grew 20%.",
                        "claim_type": "CALCULATION", "evidence_ids": ["S1"]}],
        }
        connection.execute(
            "INSERT INTO investigation_messages(investigation_id, role, content, structured_response) "
            "VALUES (?, 'assistant', 'Revenue grew.', ?)", (investigation_id, __import__("json").dumps(response)))
        connection.execute("UPDATE investigations SET status = 'completed' WHERE id = ?", (investigation_id,))
        connection.commit()

    monkeypatch.setattr(inv_module, "run_investigation", fake_run)
    created = client.post("/api/investigations", json={"question": "How did revenue evolve?"})
    assert created.status_code == 200
    investigation_id = created.json()["investigation_id"]
    detail = client.get(f"/api/investigations/{investigation_id}").json()
    assert detail["investigation"]["status"] == "completed"
    assert detail["response"]["executive_summary"] == "Revenue grew."
    report = client.get(f"/api/investigations/{investigation_id}/report.pdf")
    assert report.status_code == 200
    assert report.content[:4] == b"%PDF"
