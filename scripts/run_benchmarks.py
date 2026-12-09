"""Run the five benchmark scenarios (PRD section 9.2) and record metrics.

Usage:
    python scripts/run_benchmarks.py                # all five
    python scripts/run_benchmarks.py --only A,C     # a subset
    python scripts/run_benchmarks.py --budget 200000

Results are stored in the benchmarks table and written to
benchmarks/results_<timestamp>.json plus a markdown summary.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app import config, db  # noqa: E402
from app.services import investigations  # noqa: E402

SCENARIOS = {
    "A": ("Historical Recall",
          "Ask about information located in different years and documents.",
          "Using the annual filings, recall NVIDIA's revenue in FY2016 and in FY2024, "
          "and the operating income in FY2019. Cite the source documents for each figure."),
    "B": ("Cross-Year Reasoning",
          "Connect a historical management statement to financial outcomes in later periods.",
          "Find a management statement from a 10-K filed around FY2017-FY2018 about the company's "
          "outlook or strategy, then trace whether the subsequent financial results supported, "
          "delayed, or contradicted that expectation. Show the evidence from both periods."),
    "C": ("Contradiction Detection",
          "Identify differences between expectations, disclosed risks, and actual results.",
          "Identify at least two cases where an earlier 10-K's risk disclosure or management "
          "expectation differs from what later filings report actually happened. Explain each "
          "difference with evidence from both documents."),
    "D": ("Multi-Document Synthesis",
          "Produce unified analysis from multiple filings.",
          "Synthesize how NVIDIA's revenue mix and gross margin evolved from FY2012 to the latest "
          "fiscal year, using multiple annual reports. Identify which segments or product areas the "
          "filings credit for the changes."),
    "E": ("Event Reconstruction",
          "Reconstruct a chronological sequence of events with evidence-supported relationships.",
          "Reconstruct the timeline of NVIDIA's AI/data-center business build-out: product launches, "
          "revenue inflections, capacity and supply-chain issues. Order the events chronologically "
          "and state which relationships are supported by evidence and which are only correlation."),
}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default=None, help="comma-separated scenario keys, e.g. A,C")
    parser.add_argument("--budget", type=int, default=None)
    parser.add_argument("--name", default=None, help="benchmark run label")
    args = parser.parse_args()

    keys = [k.strip().upper() for k in (args.only.split(",") if args.only else SCENARIOS.keys())]
    unknown = [k for k in keys if k not in SCENARIOS]
    if unknown:
        raise SystemExit(f"unknown scenarios: {unknown}")

    conn = db.connect()
    company = conn.execute("SELECT * FROM companies ORDER BY id LIMIT 1").fetchone()
    if company is None:
        raise SystemExit("no company in the database; run backend/manage.py init-db first")

    results = []
    started = datetime.now().strftime("%Y%m%d_%H%M%S")
    for key in keys:
        name, test, question = SCENARIOS[key]
        print(f"\n=== Benchmark {key} - {name} ===\n{question}\n", flush=True)
        investigation_id = investigations.create_investigation(
            conn, company["id"], question, title=f"Benchmark {key}: {name}")
        t0 = time.time()
        try:
            outcome = investigations.run_investigation(conn, investigation_id, args.budget)
            error = None
        except Exception as exc:  # noqa: BLE001 - collect and continue
            outcome = None
            error = str(exc)
        elapsed = round(time.time() - t0, 1)
        context_run = conn.execute(
            "SELECT * FROM context_runs WHERE investigation_id = ? ORDER BY id DESC LIMIT 1",
            (investigation_id,)).fetchone()
        metrics = {
            "scenario": key,
            "name": name,
            "test": test,
            "investigation_id": investigation_id,
            "error": error,
            "elapsed_s": elapsed,
            "input_tokens": context_run["input_tokens"] if context_run else None,
            "output_tokens": context_run["output_tokens"] if context_run else None,
            "token_source": context_run["token_source"] if context_run else None,
            "document_count": context_run["document_count"] if context_run else None,
            "context_budget": context_run["context_budget"] if context_run else None,
            "evidence_summary": None,
        }
        if context_run and context_run["sources_meta"]:
            meta = json.loads(context_run["sources_meta"])
            metrics["evidence_summary"] = meta.get("evidence_summary")
            metrics["reporting_periods"] = context_run["reporting_periods"]
        conn.execute(
            "INSERT INTO benchmarks(name, scenario, question, investigation_id, metrics, status) "
            "VALUES (?,?,?,?,?,?)",
            (f"{name} ({started})", key, question, investigation_id,
             json.dumps(metrics), "completed" if error is None else "failed"))
        conn.commit()
        results.append(metrics)
        status = "OK" if error is None else f"FAILED: {error[:120]}"
        print(f"--- {key}: {status} in {elapsed}s "
              f"({metrics['input_tokens']} in / {metrics['output_tokens']} out tokens)", flush=True)

    out_dir = ROOT / "benchmarks"
    out_dir.mkdir(exist_ok=True)
    (out_dir / f"results_{started}.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    lines = [f"# Benchmark results {started}", ""]
    for m in results:
        ev = m.get("evidence_summary") or {}
        lines += [
            f"## {m['scenario']} - {m['name']}",
            f"- investigation: #{m['investigation_id']}",
            f"- input/output tokens: {m['input_tokens']} / {m['output_tokens']} ({m['token_source']})",
            f"- documents supplied: {m['document_count']} (budget {m['context_budget']})",
            f"- elapsed: {m['elapsed_s']}s",
            f"- claims: {ev.get('claims')} verified: {ev.get('verified')} "
            f"unverifiable: {ev.get('unverifiable')} unsupported: {ev.get('unsupported')}",
            f"- error: {m['error'] or 'none'}",
            "",
        ]
    (out_dir / f"results_{started}.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"\nwrote benchmarks/results_{started}.json and .md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
