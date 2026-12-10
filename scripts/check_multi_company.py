import json
import urllib.request

BASE = "http://127.0.0.1:8000/api"


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=30) as response:
        return json.load(response)


companies = get("/companies")
print("companies:")
for c in companies:
    print(" ", c["id"], c["ticker"], c["name"], f"docs={c['document_count']}",
          f"metrics={c['metric_count']}", f"events={c['event_count']}",
          f"years={c['first_year']}-{c['last_year']}")

compare = get("/compare?company_ids=1,2")
print("\ncompare years:", compare["years"][0], "-", compare["years"][-1])
for s in compare["series"]:
    print(" ", s["ticker"], "revenue FYs:", sorted(s["revenue"])[-4:],
          "latest rev:", s["revenue"][str(s["last_year"])])

for cid in (1, 2):
    ov = get(f"/overview?company_id={cid}")
    print(f"\noverview company_id={cid}: {ov['company']['ticker']}",
          f"docs={ov['counts']['documents']} metrics={ov['counts']['metrics']}",
          f"events={ov['counts']['events']}")

for cid in (1, 2):
    docs = get(f"/documents?company_id={cid}")
    print(f"documents company_id={cid}: {len(docs)} docs, first={docs[0]['title'] if docs else None}")
