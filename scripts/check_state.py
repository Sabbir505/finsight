import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app import config

c = sqlite3.connect(str(config.DB_PATH))
c.row_factory = sqlite3.Row
print("DB:", config.DB_PATH)
print("investigations:")
for r in c.execute("SELECT id, status, context_tokens, output_tokens FROM investigations"):
    print(" ", dict(r))
print("messages:")
for r in c.execute("SELECT id, investigation_id, role, LENGTH(structured_response) AS structured_len, created_at FROM investigation_messages ORDER BY id"):
    print(" ", dict(r))
print("context_runs:")
for r in c.execute("SELECT id, investigation_id, status, input_tokens, output_tokens, token_source FROM context_runs"):
    print(" ", dict(r))
c.close()
