import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.services import extraction  # noqa: E402

facts = json.loads((ROOT / "data" / "companyfacts" / "AMD.json").read_text(encoding="utf-8"))
tags = ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues",
        "GrossProfit", "OperatingIncomeLoss", "NetIncomeLoss",
        "NetCashProvidedByUsedInOperatingActivities", "Assets"]
for tag in tags:
    node = facts["facts"]["us-gaap"].get(tag)
    if not node:
        print(tag, "MISSING")
        continue
    unit = list(node["units"].keys())[0]
    entries = node["units"][unit]
    annual = extraction.annual_entries(facts, tag)
    tenk = [e for e in entries if e.get("form") == "10-K"]
    print(f"\n{tag}: {len(entries)} total entries, {len(tenk)} 10-K entries, annual_entries -> {sorted(annual)[-6:]}")
    for e in tenk[-4:]:
        days = extraction._duration_days(e.get("start"), e["end"])
        print(f"   end={e['end']} start={e.get('start')} days={days} val={e.get('val')}")
