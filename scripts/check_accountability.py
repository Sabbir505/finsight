import json
import urllib.request

BASE = "http://127.0.0.1:8000/api"


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=60) as response:
        return json.load(response)


scorecard = get("/management-scorecard?company_id=1")
print("scorecard NVDA:", json.dumps({
    "total": scorecard.get("total"),
    "evaluable": scorecard.get("evaluable"),
    "by_status": scorecard.get("by_status"),
}, indent=2))
for row in (scorecard.get("by_category") or [])[:4]:
    print("  category:", row)

risk = get("/risk-changes?company_id=1")
print(f"\nrisk changes NVDA: {len(risk)} year pairs")
if risk:
    pair = max(risk, key=lambda r: (r.get("counts") or {}).get("added", 0))
    print("  biggest pair:", pair.get("from_year"), "->", pair.get("to_year"), pair.get("counts"))
    for sentence in (pair.get("added") or [])[:2]:
        print("   +", sentence[:140])

changed = get("/what-changed?company_id=1")
print("\nwhat-changed NVDA:", json.dumps({
    "latest": (changed.get("latest_document") or {}).get("title") if isinstance(changed.get("latest_document"), dict) else changed.get("latest_document"),
    "previous": (changed.get("previous_document") or {}).get("title") if isinstance(changed.get("previous_document"), dict) else changed.get("previous_document"),
    "risk_added": len((changed.get("risk") or {}).get("added") or []),
    "risk_removed": len((changed.get("risk") or {}).get("removed") or []),
    "metric_deltas": len(changed.get("metrics") or []),
}, indent=2))
for m in (changed.get("metrics") or [])[:4]:
    print("  metric:", m)

docs = get("/documents?company_id=1&before=2018-01-01")
print(f"\ndocuments before 2018-01-01 (point-in-time): {len(docs)}")
for d in docs[:3]:
    print("  ", d["fiscal_year"], d["publication_date"], d["title"])
