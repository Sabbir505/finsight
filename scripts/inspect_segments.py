import re
import sqlite3
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

c = sqlite3.connect("data/finsight.db")
c.row_factory = sqlite3.Row
doc = c.execute("SELECT id FROM documents WHERE fiscal_year = 2016").fetchone()
rows = c.execute(
    "SELECT page_number, extracted_text FROM document_pages WHERE document_id = ? "
    "AND (extracted_text LIKE '%Tegra Processor%' OR extracted_text LIKE '%GPU Business%') "
    "ORDER BY page_number LIMIT 8", (doc["id"],)).fetchall()
for p in rows:
    print("--- page", p["page_number"])
    lines = [l for l in p["extracted_text"].splitlines()
             if re.search("Tegra|GPU Business|million", l, re.I)][:10]
    for line in lines:
        print(" ", line[:170])
