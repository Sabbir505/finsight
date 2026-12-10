# FinSight

Financial Intelligence Engine - long-context financial research over SEC filings, for any company, powered by SubQ Savant.

FinSight is not a chatbot wrapped around PDFs. It ingests years of SEC filings, extracts structured financial data with page-level provenance, detects financial events, runs deterministic calculations in application code, and lets SubQ Savant reason across the whole assembled history - with every significant claim validated against the sources that were actually supplied. Any number of companies can be loaded side by side and compared.

## What it does

- **Document intelligence** - 15 NVIDIA 10-K filings (FY2012-FY2026) from SEC EDGAR, stored with page-level text, section headings, deduplication by content hash, and original source URLs. Manual PDF uploads are supported too.
- **Structured financial extraction** - ~300 annual metrics from SEC XBRL company facts (revenue, margins, cash flow, capex, balance sheet...), each attributed back to the 10-K page where the number appears.
- **Event intelligence** - deterministic detection of revenue inflections, margin expansion/compression, capex and R&D surges, working-capital anomalies, debt changes, with explicit relationships that never assert causation.
- **Long-context investigations** - questions spanning all years are answered by SubQ Savant over context assembled from every document, with a configurable token budget, accurate token accounting, and `[S#]` evidence ids.
- **Evidence validation** - every claim's figures are matched against its cited sources; unsupported claims are flagged, not hidden.
- **Deterministic calculations** - margins, free cash flow, CAGR etc. are computed by application code and stored in `calculation_records`; the model is never the authority for arithmetic.
- **Research report export** - completed investigations export as PDF reports with findings, timeline, claim validation, evidence and methodology.

## Architecture

```
backend/            Python + FastAPI
  app/
    services/
      edgar.py           SEC EDGAR acquisition (submissions, company facts, filings)
      documents.py       HTML -> paginated PDF rendition, page storage, FTS search, uploads
      extraction.py      XBRL -> structured metrics + page attribution
      events.py          deterministic event detection + relationships
      statements.py      management statement extraction from MD&A
      context.py         long-context assembly (digests + ranked document pages, budgeted)
      savant.py          SubQ API client (responses endpoint, retries, usage)
      calculations.py    deterministic financial math (edge cases explicit)
      evidence.py        claim/evidence validation
      investigations.py  orchestration pipeline
      reports.py         PDF report export
    api/                 FastAPI routers (company, documents, financials, investigations)
frontend/           React + TypeScript + Tailwind CSS + Apache ECharts (Vite)
data/               SQLite database, filings, reports (not committed)
benchmarks/         benchmark results
scripts/            acquisition, data verification, benchmark runner
```

Data flow (the core pipeline):

```
NVIDIA 10-Ks -> page-level ingestion -> XBRL structured metrics
   -> events & management statements -> budgeted context assembly
   -> SubQ Savant -> schema validation -> deterministic calculations
   -> evidence validation -> structured report + evidence references
```

## SubQ Savant integration

- API: OpenAI-compatible `POST {SUBQ_BASE_URL}/responses` (`https://api.subq.ai/v1` by default), model `subq-savant-1.4`.
- The key is read from `SUBQ_API_KEY` on the backend only; it is never sent to the browser.
- The system prompt enforces the PRD's twelve rules (no invented figures, facts vs calculations vs inferences, no causation from correlation, never present expectations as results, ...).
- Responses must be one JSON object matching the `ResearchResponse` schema; malformed responses are repaired once, then coerced with recorded warnings.
- Token usage is taken from the API response (`usage.input_tokens` / `output_tokens`). If the API ever omits usage, the value is clearly marked `estimated`.
- Context is assembled within a configurable budget (`FINSIGHT_CONTEXT_BUDGET`, default 400,000 tokens). What fits and what was excluded is stored per run and shown in the UI.

## Setup

Requirements: Python 3.12+, Node 20+.

```powershell
# backend
cd backend
pip install -r requirements.txt
$env:SUBQ_API_KEY = "..."        # required for investigations
python manage.py init-db
python manage.py ingest         # needs data/filings/manifest.json
python manage.py extract
python manage.py events
python manage.py statements
python manage.py serve          # http://127.0.0.1:8000

# frontend (dev)
cd frontend
npm install
npm run dev                     # http://localhost:5173 (proxies /api)

# frontend (production build served by FastAPI)
npm run build
```

To acquire the filings from scratch:

```powershell
# any ticker, any number of companies
python scripts/acquire_sec.py --ticker NVDA --max-years 10
python scripts/acquire_sec.py --ticker AMD --max-years 10

# register companies that are not discovered from a manifest
python backend/manage.py add-company --name "Advanced Micro Devices" --ticker AMD --cik 0000002488

python backend/manage.py ingest
python backend/manage.py extract
python scripts/verify_data.py
```

The UI also accepts arbitrary PDF documents (Documents -> Upload) attached to an existing or brand-new company, so companies without SEC filings can be researched from their own documents.

## Investigations

CLI:

```powershell
python backend/manage.py investigate "Analyze NVIDIA's financial evolution across the 15-year period..."
```

Or from the UI: Investigations -> ask a question -> the backend runs it asynchronously and the workspace shows status, context usage, evidence and calculations.

Benchmarks (scenarios A-E from the PRD):

```powershell
python scripts/run_benchmarks.py --only A,B
```

## Testing

```powershell
cd backend
python -m pytest -q
```

Covers deterministic calculations (zero divisors, negative values, missing data), HTML ingestion, PDF pagination, XBRL extraction (annual-only filtering, page attribution), context budgeting, evidence validation (unsupported/unverifiable classification), and API endpoints including upload deduplication and report export.

## Configuration

| Variable | Purpose |
| --- | --- |
| `SUBQ_API_KEY` | SubQ API key (backend only) |
| `SUBQ_MODEL` | model id, default `subq-savant-1.4` |
| `SUBQ_BASE_URL` | API base URL |
| `FINSIGHT_CONTEXT_BUDGET` | default context budget in tokens |
| `FINSIGHT_DB_PATH` | SQLite location |
| `FINSIGHT_DATA_DIR` | data directory |
| `SEC_USER_AGENT` | contact string for SEC EDGAR |

## Known limitations

See `DEVELOPMENT.md` for the living status. Highlights: annual filings only (quarterly YTD transformation not implemented), segment revenue extraction is not automated yet, event relationships are deterministic heuristics, and the normalized PDF rendition is what page references point at for SEC HTML filings (the original SEC document is linked as the source URL).

Context limits (from docs.subq.ai): SubQ Savant has a **4M-token shared context window** for input plus output; the documented practical split is **3,872,000 input / 128,000 output** tokens, and the docs recommend keeping `max_tokens` above 16,000. FinSight defaults to that full input budget (`FINSIGHT_CONTEXT_BUDGET=3872000`) and a 128,000 output cap (`SUBQ_MAX_OUTPUT_TOKENS`). Practical note: very long requests are slow and the API has been observed dropping connections on requests near ~1000 seconds, so smaller budgets (e.g. 60k-100k) are more reliable for interactive use; both are configurable per investigation.
