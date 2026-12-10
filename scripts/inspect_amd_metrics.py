import sqlite3

c = sqlite3.connect("data/finsight.db")
c.row_factory = sqlite3.Row
print("companies:")
for r in c.execute("SELECT id, ticker, name FROM companies"):
    print(" ", dict(r))
print("AMD metrics:")
for r in c.execute(
    "SELECT metric_name, fiscal_year, value, source_page FROM financial_metrics "
    "WHERE company_id = (SELECT id FROM companies WHERE ticker = 'AMD') "
    "ORDER BY metric_name, fiscal_year"
):
    print(" ", dict(r))
