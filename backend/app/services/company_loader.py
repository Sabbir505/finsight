"""Load a company's filings from SEC EDGAR end to end.

Used by the company-creation endpoint (background task) and callable from
scripts. The pipeline is the same one the CLI runs:

    submissions -> 10-K selection -> download -> ingest -> XBRL extraction
    -> events -> management statements

Every step records real counts; failures propagate so the caller can mark
the job failed instead of pretending it succeeded.
"""

from __future__ import annotations

import json
import sqlite3

from .. import config
from . import documents, edgar, events, extraction, statements


def load_company_filings(
    conn: sqlite3.Connection,
    company_id: int,
    max_years: int = 10,
    forms: tuple[str, ...] = ("10-K",),
) -> dict:
    company = conn.execute("SELECT * FROM companies WHERE id = ?", (company_id,)).fetchone()
    if company is None:
        raise ValueError(f"company {company_id} not found")
    ticker = company["ticker"].upper()

    cik = (company["cik"] or "").strip()
    if not cik:
        cik = edgar.ticker_to_cik(ticker)
        conn.execute("UPDATE companies SET cik = ? WHERE id = ?", (cik.zfill(10), company_id))
        conn.commit()
    cik = cik.zfill(10)

    submissions = edgar.fetch_submissions(cik)
    company_name = submissions.get("name") or company["name"]
    conn.execute("UPDATE companies SET name = ? WHERE id = ? AND (name IS NULL OR name = ticker)",
                 (company_name, company_id))
    refs = edgar.list_filings(submissions, forms=forms)
    selected = edgar.select_annual_filings(refs, max_years=max_years)

    filings_dir = config.FILINGS_DIR / ticker
    manifest = []
    for ref in selected:
        path = edgar.download_filing(ref, cik, filings_dir)
        manifest.append({
            "ticker": ticker,
            "company_name": company_name,
            "accession": ref.accession,
            "form": ref.form,
            "filing_date": ref.filing_date,
            "report_date": ref.report_date,
            "primary_document": ref.primary_document,
            "fiscal_year": ref.fiscal_year,
            "fiscal_period": ref.fiscal_period,
            "amendment": ref.is_amendment,
            "source_url": ref.url(cik),
            "local_path": str(path),
            "cik": cik,
        })
    manifest_path = filings_dir / "manifest.json"
    existing = []
    if manifest_path.exists():
        existing = json.loads(manifest_path.read_text(encoding="utf-8"))
        seen = {m["accession"] for m in manifest}
        manifest = [m for m in existing if m["accession"] not in seen] + manifest
    manifest.sort(key=lambda m: m.get("filing_date", ""))
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    stats: dict = {"ticker": ticker, "filings_found": len(refs), "downloaded": len(selected)}
    ingested = 0
    for entry in manifest:
        _doc_id, status = documents.ingest_manifest_entry(conn, company_id, entry)
        if status == "ingested":
            ingested += 1
    stats["ingested"] = ingested

    facts_dir = config.DATA_DIR / "companyfacts"
    facts_dir.mkdir(parents=True, exist_ok=True)
    facts_path = facts_dir / f"{ticker}.json"
    if not facts_path.exists() or facts_path.stat().st_size < 1000:
        facts_path.write_text(json.dumps(edgar.fetch_company_facts(cik)), encoding="utf-8")
    stats["metrics"] = extraction.extract_annual_metrics(conn, company_id, facts_path)
    stats["events"] = events.detect_deterministic_events(conn, company_id)
    stats["relationships"] = events.build_event_relationships(conn, company_id)
    stats["statements"] = statements.extract_management_statements(conn, company_id)
    return stats
