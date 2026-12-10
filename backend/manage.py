"""FinSight management CLI.

Usage (from the repository root):
    python backend/manage.py init-db
    python backend/manage.py add-company --name "Advanced Micro Devices" --ticker AMD --cik 0000002488
    python backend/manage.py ingest
    python backend/manage.py extract
    python backend/manage.py quarterly
    python backend/manage.py events
    python backend/manage.py statements
    python backend/manage.py segments
    python backend/manage.py investigate --companies NVDA,AMD "Compare their revenue growth."
    python backend/manage.py serve
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app import config, db  # noqa: E402

COMPANY = dict(name="NVIDIA Corporation", ticker="NVDA", cik="0001045810",
               exchange="NASDAQ", industry="Semiconductors",
               description="Designer of GPUs, accelerated computing and AI platforms.")


def get_company(conn) -> int:
    return db.seed_company(conn, **COMPANY)


def cmd_init_db(_args) -> None:
    config.ensure_dirs()
    conn = db.init_db()
    count = conn.execute("SELECT COUNT(*) FROM companies").fetchone()[0]
    company_id = get_company(conn) if count == 0 else None
    conn.commit()
    print(f"database ready at {config.DB_PATH}" + (f" (company_id={company_id})" if company_id else ""))


def cmd_add_company(args) -> None:
    conn = db.init_db()
    company_id = db.seed_company(
        conn, name=args.name, ticker=args.ticker.upper(), cik=args.cik or "",
        exchange=args.exchange, industry=args.industry or "", description="")
    conn.commit()
    print(f"company {args.ticker.upper()} ready (id={company_id})")
    conn.close()


def _manifest_paths() -> list[Path]:
    paths = []
    legacy = config.FILINGS_DIR / "manifest.json"
    if legacy.exists():
        paths.append(legacy)
    paths.extend(sorted(config.FILINGS_DIR.glob("*/manifest.json")))
    return paths


def cmd_ingest(_args) -> None:
    from app.services import documents
    if not _manifest_paths():
        raise SystemExit("no manifest; run scripts/acquire_sec.py first")
    conn = db.connect()
    stats: dict[str, int] = {}
    entries: list[dict] = []
    for path in _manifest_paths():
        entries.extend(json.loads(path.read_text(encoding="utf-8")))
    for i, entry in enumerate(entries, 1):
        ticker = (entry.get("ticker") or "").upper()
        cik = entry.get("cik") or ""
        company = None
        if ticker:
            company = conn.execute("SELECT * FROM companies WHERE ticker = ?", (ticker,)).fetchone()
        if company is None and cik:
            company = conn.execute("SELECT * FROM companies WHERE cik = ?", (cik,)).fetchone()
        if company is None:
            name = entry.get("company_name") or ticker or f"Company {cik}"
            company_id = db.seed_company(conn, name=name, ticker=ticker or f"CIK{cik}",
                                         cik=cik, exchange="NASDAQ", industry="")
            conn.commit()
            company = conn.execute("SELECT * FROM companies WHERE id = ?", (company_id,)).fetchone()
        doc_id, status = documents.ingest_manifest_entry(conn, company["id"], entry)
        stats[status] = stats.get(status, 0) + 1
        print(f"[{i}/{len(entries)}] {company['ticker']} {entry.get('form')} FY{entry.get('fiscal_year')} "
              f"-> {status} (doc_id={doc_id})", flush=True)
    conn.close()
    print("ingestion summary:", stats)


def _facts_path(conn, company) -> Path | None:
    per_ticker = config.DATA_DIR / "companyfacts" / f"{company['ticker']}.json"
    if per_ticker.exists():
        return per_ticker
    legacy = config.DATA_DIR / "companyfacts.json"
    if legacy.exists() and (company["cik"] or "").lstrip("0") == "1045810":
        return legacy
    return None


def cmd_extract(_args) -> None:
    from app.services import extraction
    conn = db.connect()
    companies = conn.execute("SELECT * FROM companies ORDER BY id").fetchall()
    for company in companies:
        facts_path = _facts_path(conn, company)
        if facts_path is None:
            print(f"{company['ticker']}: no company facts file, skipped")
            continue
        result = extraction.extract_annual_metrics(conn, company["id"], facts_path)
        print(f"{company['ticker']}: " + json.dumps(result))
    conn.close()


def cmd_quarterly(_args) -> None:
    from app.services import extraction
    conn = db.connect()
    companies = conn.execute("SELECT * FROM companies ORDER BY id").fetchall()
    for company in companies:
        facts_path = _facts_path(conn, company)
        if facts_path is None:
            print(f"{company['ticker']}: no company facts file, skipped")
            continue
        result = extraction.extract_quarterly_metrics(conn, company["id"], facts_path)
        print(f"{company['ticker']}: " + json.dumps(result))
    conn.close()


def cmd_events(_args) -> None:
    from app.services import events
    conn = db.connect()
    for company in conn.execute("SELECT * FROM companies ORDER BY id").fetchall():
        print(f"{company['ticker']}: " + json.dumps(events.detect_deterministic_events(conn, company["id"])))
        print(f"{company['ticker']}: " + json.dumps(events.build_event_relationships(conn, company["id"])))
    conn.close()


def cmd_llm_events(args) -> None:
    from app.services import llm_events
    conn = db.connect()
    for company in conn.execute("SELECT * FROM companies ORDER BY id").fetchall():
        print(f"{company['ticker']}: " + json.dumps(
            llm_events.extract_llm_events(conn, company["id"], args.limit)))
    conn.close()


def cmd_statements(_args) -> None:
    from app.services import statements
    conn = db.connect()
    for company in conn.execute("SELECT * FROM companies ORDER BY id").fetchall():
        print(f"{company['ticker']}: " + json.dumps(statements.extract_management_statements(conn, company["id"])))
    conn.close()


def cmd_segments(_args) -> None:
    from app.services import segments
    conn = db.connect()
    for company in conn.execute("SELECT * FROM companies ORDER BY id").fetchall():
        print(f"{company['ticker']}: " + json.dumps(segments.extract_segment_revenue(conn, company["id"])))
    conn.close()


def cmd_investigate(args) -> None:
    from app.services import investigations
    conn = db.connect()
    question = " ".join(args.question)
    if args.companies:
        tickers = [t.strip().upper() for t in args.companies.split(",") if t.strip()]
        rows = [conn.execute("SELECT id FROM companies WHERE ticker = ?", (t,)).fetchone() for t in tickers]
        missing = [t for t, row in zip(tickers, rows) if row is None]
        if missing:
            raise SystemExit(f"unknown tickers: {missing}")
        company_ids = [row["id"] for row in rows]
    else:
        company_ids = [get_company(conn)]
    investigation_id = investigations.create_investigation(conn, company_ids, question, args.title)
    print(f"investigation {investigation_id} created; running ...", flush=True)
    result = investigations.run_investigation(conn, investigation_id, budget=args.budget)
    print(json.dumps(result, indent=2))
    conn.close()


def cmd_serve(args) -> None:
    import uvicorn
    uvicorn.run("app.main:app", host=args.host, port=args.port,
                app_dir=str(ROOT / "backend"), reload=False)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="FinSight management CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init-db", help="create schema and seed NVIDIA if empty").set_defaults(func=cmd_init_db)
    add = sub.add_parser("add-company", help="register a company")
    add.add_argument("--name", required=True)
    add.add_argument("--ticker", required=True)
    add.add_argument("--cik", default="")
    add.add_argument("--exchange", default="NASDAQ")
    add.add_argument("--industry", default="")
    add.set_defaults(func=cmd_add_company)
    sub.add_parser("ingest", help="ingest filings from all manifests").set_defaults(func=cmd_ingest)
    sub.add_parser("extract", help="extract annual financial metrics from XBRL").set_defaults(func=cmd_extract)
    sub.add_parser("quarterly", help="extract 10-Q YTD and discrete quarterly metrics").set_defaults(func=cmd_quarterly)
    sub.add_parser("events", help="detect financial events and relationships").set_defaults(func=cmd_events)
    llm_events = sub.add_parser("llm-events", help="extract qualitative events with SubQ (quote-validated)")
    llm_events.add_argument("--limit", type=int, default=3, help="number of 10-Ks to process")
    llm_events.set_defaults(func=cmd_llm_events)
    sub.add_parser("statements", help="extract management statements from MD&A").set_defaults(func=cmd_statements)
    sub.add_parser("segments", help="extract segment revenue from 10-K tables").set_defaults(func=cmd_segments)

    investigate = sub.add_parser("investigate", help="run a long-context investigation")
    investigate.add_argument("question", nargs="+")
    investigate.add_argument("--title", default=None)
    investigate.add_argument("--budget", type=int, default=None)
    investigate.add_argument("--companies", default=None, help="comma-separated tickers, e.g. NVDA,AMD")
    investigate.set_defaults(func=cmd_investigate)

    serve = sub.add_parser("serve", help="run the API server")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.set_defaults(func=cmd_serve)

    args = parser.parse_args(argv)
    args.func(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
