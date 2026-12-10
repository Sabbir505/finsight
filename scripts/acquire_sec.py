"""Acquire filings and XBRL company facts from SEC EDGAR for any company.

Usage:
    python scripts/acquire_sec.py --ticker NVDA --max-years 10
    python scripts/acquire_sec.py --ticker AMD --max-years 10 --forms 10-K

Writes:
    data/filings/<TICKER>/manifest.json   filing references (metadata)
    data/filings/<TICKER>/...             downloaded primary documents
    data/companyfacts/<TICKER>.json       SEC XBRL company facts
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app import config  # noqa: E402
from app.services import edgar  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ticker", default=config.NVIDIA_TICKER)
    parser.add_argument("--max-years", type=int, default=10)
    parser.add_argument("--forms", default="10-K")
    args = parser.parse_args()
    forms = tuple(f.strip() for f in args.forms.split(",") if f.strip())
    ticker = args.ticker.upper()

    config.ensure_dirs()
    cik = edgar.ticker_to_cik(ticker)
    submissions = edgar.fetch_submissions(cik)
    company_name = submissions.get("name", ticker)
    print(f"{ticker} ({company_name}) CIK: {cik}")

    refs = edgar.list_filings(submissions, forms=forms)
    print(f"{len(refs)} {forms} filings found")

    selected = edgar.select_annual_filings(refs, max_years=args.max_years)
    if forms != ("10-K",):
        # for quarterly runs keep the most recent N filings
        selected = refs[: args.max_years * 4]

    filings_dir = config.FILINGS_DIR / ticker
    manifest = []
    for i, ref in enumerate(selected, 1):
        print(f"[{i}/{len(selected)}] {ref.form} {ref.filing_date} (FY{ref.fiscal_year}) ...", flush=True)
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
    print(f"manifest: {manifest_path} ({len(manifest)} entries)")

    facts_dir = config.DATA_DIR / "companyfacts"
    facts_dir.mkdir(parents=True, exist_ok=True)
    facts_path = facts_dir / f"{ticker}.json"
    if not facts_path.exists() or facts_path.stat().st_size < 1000:
        print("downloading company facts ...", flush=True)
        facts = edgar.fetch_company_facts(cik)
        facts_path.write_text(json.dumps(facts), encoding="utf-8")
    print(f"company facts: {facts_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
