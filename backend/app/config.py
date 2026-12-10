"""Central configuration for FinSight.

Every path and external endpoint is configurable through environment
variables so the app can run from any checkout.
"""

from __future__ import annotations

import os
from pathlib import Path

# backend/app/config.py -> backend/app -> backend -> FinSight/
BASE_DIR = Path(__file__).resolve().parents[2]

DATA_DIR = Path(os.environ.get("FINSIGHT_DATA_DIR", BASE_DIR / "data"))
DB_PATH = Path(os.environ.get("FINSIGHT_DB_PATH", DATA_DIR / "finsight.db"))
FILINGS_DIR = Path(os.environ.get("FINSIGHT_FILINGS_DIR", DATA_DIR / "filings"))
REPORTS_DIR = Path(os.environ.get("FINSIGHT_REPORTS_DIR", DATA_DIR / "reports"))

# SubQ Savant (OpenAI-compatible API)
SUBQ_BASE_URL = os.environ.get("SUBQ_BASE_URL", "https://api.subq.ai/v1")
SUBQ_MODEL = os.environ.get("SUBQ_MODEL", "subq-savant-1.4")
SUBQ_API_KEY = os.environ.get("SUBQ_API_KEY", "")

# Long-context budget (tokens) used by the context assembly service.
# SubQ Savant: 4M shared context window (input + output). The documented
# practical split is 3,872,000 input / 128,000 output
# (docs.subq.ai - Chat Completions API / BYOK configuration).
SAVANT_CONTEXT_WINDOW = 4_000_000
SAVANT_MAX_INPUT_TOKENS = 3_872_000
SAVANT_MAX_OUTPUT_TOKENS = int(os.environ.get("SUBQ_MAX_OUTPUT_TOKENS", "128000"))
CONTEXT_BUDGET_TOKENS = int(
    os.environ.get("FINSIGHT_CONTEXT_BUDGET", str(SAVANT_MAX_INPUT_TOKENS))
)
# How many tokens of context one page of PDF text roughly costs is estimated
# at assembly time; the API-reported usage is always preferred when present.

# SEC requires a descriptive User-Agent with contact information.
SEC_USER_AGENT = os.environ.get(
    "SEC_USER_AGENT", "FinSight research app contact@example.com"
)
SEC_COMPANY_FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
SEC_SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
SEC_ARCHIVES_BASE = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession_nodash}/{filename}"

NVIDIA_CIK = os.environ.get("FINSIGHT_COMPANY_CIK", "1045810")  # cheerful default: NVIDIA
NVIDIA_TICKER = os.environ.get("FINSIGHT_COMPANY_TICKER", "NVDA")

BACKEND_DIR = BASE_DIR / "backend"
FRONTEND_DIR = BASE_DIR / "frontend"


def ensure_dirs() -> None:
    for path in (DATA_DIR, FILINGS_DIR, REPORTS_DIR):
        path.mkdir(parents=True, exist_ok=True)
