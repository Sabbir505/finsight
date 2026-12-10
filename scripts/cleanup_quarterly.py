import sqlite3

c = sqlite3.connect("data/finsight.db")
n = c.execute(
    "DELETE FROM financial_metrics WHERE fiscal_period LIKE 'Q%' AND document_id IS NULL"
).rowcount
c.commit()
print("removed", n, "sourceless quarterly rows")
for row in c.execute(
    "SELECT c.ticker, COUNT(*) FROM financial_metrics m JOIN companies c ON c.id = m.company_id "
    "WHERE m.fiscal_period LIKE 'Q%' GROUP BY c.ticker"
):
    print(row)
