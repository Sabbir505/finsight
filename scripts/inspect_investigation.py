import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app import config, db  # noqa: E402
from app.services import reports  # noqa: E402

conn = db.connect()
print("== investigations ==")
for row in conn.execute("SELECT id, status, context_tokens, output_tokens, substr(error,1,100) AS error FROM investigations"):
    print(dict(row))
print("== context runs ==")
for row in conn.execute("SELECT investigation_id, model_name, input_tokens, output_tokens, token_source, document_count, reporting_periods, assembly_ms, response_ms, status FROM context_runs"):
    print(dict(row))
row = conn.execute(
    "SELECT structured_response FROM investigation_messages WHERE investigation_id = 2 AND role = 'assistant'"
).fetchone()
if row:
    response = json.loads(row["structured_response"])
    print("== investigation 2 response ==")
    print("claims:", len(response["claims"]), "findings:", len(response["key_findings"]),
          "events:", len(response["historical_events"]))
    for claim in response["claims"][:6]:
        print(f"  {claim['claim_id']} [{claim['claim_type']}] {claim['text'][:110]} evidence={claim['evidence_ids']}")
print("== evidence validation ==")
for row in conn.execute(
    "SELECT claim_id, validation_status, COUNT(*) n FROM evidence_references "
    "WHERE investigation_id = 2 GROUP BY claim_id, validation_status"
):
    print(dict(row))
path = reports.generate_report_pdf(conn, 2)
print("report PDF:", path, path.stat().st_size, "bytes, magic:", path.read_bytes()[:4])
conn.close()
