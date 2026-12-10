import sqlite3

c = sqlite3.connect("data/finsight.db")
name = c.execute("SELECT name FROM companies WHERE ticker = 'AMD'").fetchone()[0]
n = c.execute(
    "UPDATE documents SET title = replace(title, 'NVIDIA Corporation', ?) WHERE company_id = 2",
    (name,),
).rowcount
c.commit()
print("updated", n, "AMD document titles:")
for row in c.execute("SELECT title FROM documents WHERE company_id = 2 ORDER BY id"):
    print(" ", row[0])
