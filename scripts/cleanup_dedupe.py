"""One-off cleanup after dedupe keys gained a company prefix.

Old rows use the legacy key format ("metric|year|..."), new rows start with
"<company_id>|". This keeps only the new rows, then rebuilds event
relationships from the surviving events.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app import db  # noqa: E402
from app.services import events  # noqa: E402

conn = db.connect()
for cid in (1, 2):
    metrics = conn.execute(
        "DELETE FROM financial_metrics WHERE company_id = ? AND dedupe_key NOT LIKE ?",
        (cid, f"{cid}|%"),
    ).rowcount
    ev = conn.execute(
        "DELETE FROM financial_events WHERE company_id = ? AND dedupe_key NOT LIKE ?",
        (cid, f"{cid}|%"),
    ).rowcount
    print(f"company {cid}: removed {metrics} legacy metrics, {ev} legacy events")
conn.execute("DELETE FROM event_relationships")
conn.commit()
for cid in (1, 2):
    print(f"company {cid}:", events.build_event_relationships(conn, cid))
for row in conn.execute(
    "SELECT c.ticker, (SELECT COUNT(*) FROM financial_metrics m WHERE m.company_id=c.id) metrics, "
    "(SELECT COUNT(*) FROM financial_events e WHERE e.company_id=c.id) events, "
    "(SELECT COUNT(*) FROM documents d WHERE d.company_id=c.id) docs FROM companies c"
):
    print(dict(row))
conn.close()
