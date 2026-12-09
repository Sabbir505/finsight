import json
import sys
import urllib.request
from pathlib import Path

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
out_dir = Path(__file__).resolve().parents[1] / "docs"
out_dir.mkdir(exist_ok=True)

spec = json.load(urllib.request.urlopen(f"{BASE}/openapi.json", timeout=30))
(out_dir / "openapi.json").write_text(json.dumps(spec, indent=2), encoding="utf-8")

lines = [f"# FinSight API ({spec['info']['title']} {spec['info']['version']})", ""]
for path, methods in sorted(spec["paths"].items()):
    for method, op in methods.items():
        summary = op.get("summary") or op.get("operationId", "")
        lines.append(f"- `{method.upper()} {path}` - {summary}")
(out_dir / "API.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
print(f"wrote {out_dir / 'openapi.json'} and {out_dir / 'API.md'} ({sum(len(m) for m in spec['paths'].values())} operations)")
