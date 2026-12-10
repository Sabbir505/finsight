import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app import db  # noqa: E402
from app.services import audit  # noqa: E402

conn = db.connect()
for company in conn.execute("SELECT id, ticker FROM companies ORDER BY id"):
    counts = audit.adjudicate(conn, company["id"], judge=None)
    print(company["ticker"], "adjudicated:", json.dumps(counts))
for company in conn.execute("SELECT id, ticker FROM companies ORDER BY id"):
    card = audit.scorecard(conn, company["id"])
    print(f"\n{company['ticker']} scorecard: total={card['total']} evaluable={card['evaluable']} "
          f"by_status={json.dumps(card['by_status'])}")
    for row in card.get("by_category") or []:
        if row.get("total"):
            print("  ", json.dumps(row))
conn.close()
