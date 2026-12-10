"""End-to-end check: adding a company with a CIK auto-loads its filings."""

import json
import time
import urllib.request

BASE = "http://127.0.0.1:8000/api"


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=60) as response:
        return json.load(response)


payload = json.dumps({
    "name": "Microsoft Corporation",
    "ticker": "MSFT",
    "cik": "0000789019",
    "exchange": "NASDAQ",
    "industry": "Software",
    "max_years": 2,
}).encode()
request = urllib.request.Request(BASE + "/companies", data=payload,
                                 headers={"Content-Type": "application/json"}, method="POST")
with urllib.request.urlopen(request, timeout=60) as response:
    created = json.load(response)
print("created:", created["id"], created["ticker"])

for attempt in range(80):  # up to ~6.5 minutes
    rows = get("/companies")
    row = next(r for r in rows if r["id"] == created["id"])
    print(f"  t+{attempt * 5:3d}s documents={row['document_count']} metrics={row['metric_count']} "
          f"events={row['event_count']} coverage={row['first_year']}-{row['last_year']}", flush=True)
    if row["document_count"] > 0 and row["metric_count"] > 0:
        print("AUTOLOAD COMPLETE")
        break
    time.sleep(5)
else:
    print("AUTOLOAD DID NOT FINISH IN TIME")
