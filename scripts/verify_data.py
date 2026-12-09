"""Data quality check for the FinSight database.

Prints coverage, page-attribution rates and a few figures so extraction can
be verified against the filings. Read-only.
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app import config  # noqa: E402


def main() -> int:
    conn = sqlite3.connect(str(config.DB_PATH))
    conn.row_factory = sqlite3.Row

    def q(sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        return conn.execute(sql, params).fetchall()

    docs = q("SELECT COUNT(*) n, MIN(fiscal_year) lo, MAX(fiscal_year) hi, SUM(page_count) pages FROM documents")
    print("documents:", dict(docs[0]))
    metrics = q("SELECT COUNT(*) n, SUM(source_page IS NOT NULL) with_page FROM financial_metrics")
    print("metrics:", dict(metrics[0]))
    revenue = q(
        "SELECT fiscal_year, value, source_page FROM financial_metrics "
        "WHERE metric_name = 'revenue' ORDER BY fiscal_year"
    )
    print("\nrevenue by fiscal year (USD):")
    for row in revenue:
        print(f"  FY{row['fiscal_year']}: {row['value']:,.0f}  (10-K page {row['source_page']})")
    print("\npage attribution by metric:")
    for row in q(
        "SELECT metric_name, COUNT(*) n, SUM(source_page IS NOT NULL) with_page "
        "FROM financial_metrics GROUP BY metric_name ORDER BY metric_name"
    ):
        print(f"  {row['metric_name']:<28} {row['with_page']}/{row['n']}")
    missing = q(
        "SELECT d.fiscal_year FROM documents d LEFT JOIN financial_metrics m "
        "ON m.document_id = d.id AND m.metric_name = 'revenue' WHERE m.id IS NULL"
    )
    print("\n10-Ks without revenue metrics:", [r["fiscal_year"] for r in missing])
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
