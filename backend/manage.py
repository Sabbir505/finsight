"""FinSight management CLI.

Usage (from the repository root):
    python backend/manage.py init-db
    python backend/manage.py ingest
    python backend/manage.py extract
    python backend/manage.py events
    python backend/manage.py statements
    python backend/manage.py investigate "your research question"
    python backend/manage.py benchmarks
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
    company_id = get_company(conn)
    conn.commit()
    print(f"database ready at {config.DB_PATH} (company_id={company_id})")


def cmd_ingest(_args) -> None:
    from app.services import documents
    manifest_path = config.FILINGS_DIR / "manifest.json"
    if not manifest_path.exists():
        raise SystemExit("no manifest; run scripts/acquire_sec.py first")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    conn = db.connect()
    company_id = get_company(conn)
    stats: dict[str, int] = {}
    for i, entry in enumerate(manifest, 1):
        doc_id, status = documents.ingest_manifest_entry(conn, company_id, entry)
        stats[status] = stats.get(status, 0) + 1
        print(f"[{i}/{len(manifest)}] {entry.get('form')} FY{entry.get('fiscal_year')} "
              f"-> {status} (doc_id={doc_id})", flush=True)
    conn.close()
    print("ingestion summary:", stats)


def cmd_extract(_args) -> None:
    from app.services import extraction
    conn = db.connect()
    company_id = get_company(conn)
    result = extraction.extract_annual_metrics(conn, company_id, config.DATA_DIR / "companyfacts.json")
    conn.close()
    print(json.dumps(result, indent=2))


def cmd_events(_args) -> None:
    from app.services import events
    conn = db.connect()
    company_id = get_company(conn)
    print(json.dumps(events.detect_deterministic_events(conn, company_id), indent=2))
    print(json.dumps(events.build_event_relationships(conn, company_id), indent=2))
    conn.close()


def cmd_llm_events(args) -> None:
    from app.services import llm_events
    conn = db.connect()
    company_id = get_company(conn)
    print(json.dumps(llm_events.extract_llm_events(conn, company_id, args.limit), indent=2))
    conn.close()


def cmd_statements(_args) -> None:
    from app.services import statements
    conn = db.connect()
    company_id = get_company(conn)
    print(json.dumps(statements.extract_management_statements(conn, company_id), indent=2))
    conn.close()


def cmd_segments(_args) -> None:
    from app.services import segments
    conn = db.connect()
    company_id = get_company(conn)
    print(json.dumps(segments.extract_segment_revenue(conn, company_id), indent=2))
    conn.close()


def cmd_investigate(args) -> None:
    from app.services import investigations
    conn = db.connect()
    company_id = get_company(conn)
    question = " ".join(args.question)
    investigation_id = investigations.create_investigation(conn, company_id, question, args.title)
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

    sub.add_parser("init-db", help="create schema and seed the company").set_defaults(func=cmd_init_db)
    sub.add_parser("ingest", help="ingest filings from the manifest").set_defaults(func=cmd_ingest)
    sub.add_parser("extract", help="extract annual financial metrics from XBRL").set_defaults(func=cmd_extract)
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
