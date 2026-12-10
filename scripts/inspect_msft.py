import sqlite3

c = sqlite3.connect("data/finsight.db")
c.row_factory = sqlite3.Row
for r in c.execute(
    "SELECT d.id, d.title, d.document_type, d.fiscal_year, d.page_count, d.extraction_status, "
    "substr(d.content_hash, 1, 12) AS hash FROM documents d JOIN companies co ON co.id = d.company_id "
    "WHERE co.ticker = 'MSFT' ORDER BY d.id"
):
    print(dict(r))
print("manifest entries:")
import json
from pathlib import Path

manifest = Path("data/filings/MSFT/manifest.json")
if manifest.exists():
    for entry in json.loads(manifest.read_text()):
        print(" ", entry["form"], entry["fiscal_year"], entry["filing_date"], entry["primary_document"])
