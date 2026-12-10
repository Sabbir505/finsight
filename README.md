# FinSight

**Long-context financial intelligence over SEC filings, with an evidence ledger you can audit.**

FinSight ingests years of SEC filings (and your own PDFs) for any number of companies, extracts structured financial data with page-level provenance, and lets SubQ Savant investigate across the whole corpus at once - while every significant claim is checked against the sources that were actually supplied. Unsupported claims are flagged, never hidden.

Built for financial researchers, investors/analysts and students who need an answer they can put in front of someone else.

## Why it exists

A 10-K question rarely lives in one document. "Did management deliver on what they promised in 2018?" needs the 2018 statement *and* five later filings. "Where did margins compress and why?" needs statements, XBRL numbers and MD&A prose from a dozen years at once.

Retrieval tools can only say "here are the top passages". FinSight says "here is what was read, what was excluded, and here is the receipt for every number".

## Measured accuracy (honest numbers)

Same 30 XBRL-derived questions, open-book (raw filing pages only), model `subq-savant-1.4`:

```
open-book accuracy (30 questions)
20k   ██████████░░░░░░░░░░░░░░░░░░░░  33.3%  (95% CI 19-51%)
100k  ██████████████████░░░░░░░░░░░░  60.0%  (95% CI 42-75%)
400k  █████████████████████████░░░░░  83.3%  (95% CI 66-92%)
```

| Context budget | Within 1% | Exact match | Correct |
| --- | --- | --- | --- |
| 20k tokens | 33.3% | 26.7% | 10/30 |
| 100k tokens | 60.0% | 53.3% | 18/30 |
| 400k tokens | 83.3% | 70.0% | 25/30 |

More context measurably improves results - but nothing is 100%. An earlier ~98% figure came from an *oracle* setup that put the exact figures in the prompt; it is an upper bound, not real accuracy, and is documented as such in the evaluation page. Deterministic checks (contradiction recall 5/5, management-outcome agreement 4/4) validate the data layer, not the model.

For context (not a leaderboard - the benchmark sets differ): GPT-4-Turbo scores 79% on FinanceBench with full filings in context, 50% with RAG and 85% with oracle evidence pages; the best FinQA model scores ~61% against ~91% for human experts.

## Architecture

```mermaid
flowchart LR
    A[SEC EDGAR<br/>10-K / 10-Q] --> B[Acquisition<br/>any ticker, any CIK]
    U[Your PDFs] --> C
    B --> C[Document ingestion<br/>normalized PDF, page text, sections, FTS5]
    C --> D[Structured extraction<br/>XBRL metrics, segments, events, statements]
    D --> E[(SQLite<br/>19 tables, WAL)]
    E --> F[Context assembly<br/>exhaustive / hybrid / focused<br/>coverage receipt, cross-year dedupe]
    F --> G[SubQ Savant<br/>4M-token context window]
    G --> H[Schema-validated response<br/>typed claims]
    H --> I[Deterministic validation<br/>XBRL, calculations, entity + period]
    I --> J[Evidence ledger<br/>verified / unverifiable / unsupported / contradictory]
    J --> K[Research report + PDF export]
    E --> L[React workspace<br/>Overview · Compare · Accountability · Evaluation]
```

### Investigation pipeline

```mermaid
sequenceDiagram
    participant UI as Workspace
    participant API as FastAPI
    participant CTX as Context service
    participant SV as SubQ Savant
    participant VAL as Validator
    UI->>API: POST /investigations {question, company_ids, budget}
    API->>CTX: assemble sources within budget
    CTX-->>API: sources [S1..Sn] + coverage receipt
    API->>SV: P0 route + P1 plan (small schema)
    API->>SV: P2 report over sources
    SV-->>API: JSON report with typed claims
    API->>VAL: match figures against cited [S#] sources and calculation records
    VAL-->>API: verified / unverifiable / unsupported / contradictory
    API->>SV: P5 repair only failed claims (optional)
    API-->>UI: structured report + evidence ledger + context usage
```

## Features

- **Any company, any document** - load filings for any SEC ticker (the Add-company form does acquisition, ingestion and extraction automatically when a CIK is given), or upload your own PDFs into an existing or brand-new company.
- **Multi-company investigations** - one question can span several companies in a single long-context request, with per-company passes and entity-safe attribution.
- **Page-level provenance** - every metric, event and statement points back to a real page of a real filing.
- **Deterministic calculations** - margins, free cash flow, CAGR and ratios are computed in application code, never by the model.
- **Typed claim ledger** - each claim carries entity, period, metric, value, unit and supporting quote, and is validated against its cited sources.
- **Contradiction engine** - metric restatements and statement-vs-outcome conflicts surfaced with page evidence.
- **Management accountability** - forward-looking statements adjudicated against later results, with hit rate, optimism bias and yearly calibration.
- **Risk-change radar + "what changed since the last filing"** - Item 1A diffs and metric deltas between consecutive filings.
- **Quarterly filings** - 10-Q YTD figures transformed into discrete quarters with explicit `reported` / `calculated` basis labels.
- **Point-in-time replay** - slice the corpus at any date ("what could an investor have known on date D?").
- **Resumable multi-pass pipeline** - route, plan, report and repair passes checkpointed in SQLite; failures resume, never silently succeed.
- **Evidence-backed PDF export** - every investigation exports as a research report with claims, validation status, sources and methodology.

## Local workspace data

The demo workspace was populated from SEC EDGAR (`data/` is not committed):

| Company | Annual reports | Coverage | Other documents | Metrics | Events |
| --- | --- | --- | --- | --- | --- |
| NVDA | 15 | FY2012-FY2026 | - | 329 | 55 |
| AMD | 10 | FY2016-FY2025 | 12 10-Qs | 187 | 47 |
| INTC | 10 | FY2016-FY2025 | - | 182 | 30 |
| MSFT | 10 | FY2017-FY2026 | - | 190 | 23 |

## Quickstart

Requires Python 3.12+ and Node 20+.

```powershell
# backend
cd backend
pip install -r requirements.txt
$env:SUBQ_API_KEY = "..."        # required for investigations
python manage.py init-db
python manage.py serve          # http://127.0.0.1:8000

# frontend (dev mode)
cd frontend
npm install
npm run dev                    # http://localhost:5173 (proxies /api)

# frontend (production build served by FastAPI)
npm run build
```

Load a company's filings (or use the Add-company form in Settings):

```powershell
python scripts/acquire_sec.py --ticker NVDA --max-years 10
python backend/manage.py ingest
python backend/manage.py extract
python backend/manage.py events
python backend/manage.py statements
```

Run an investigation:

```powershell
python backend/manage.py investigate --companies NVDA,AMD --budget 60000 "Compare their revenue growth."
```

## SubQ Savant integration

- OpenAI-compatible `POST https://api.subq.ai/v1/responses`, model `subq-savant-1.4`.
- Documented limits applied: **4M shared context window**, practical split **3,872,000 input / 128,000 output** tokens.
- Native `json_schema` structured output with graceful fallback, function calling (`lookup_metric`, `calculate`) so arithmetic and lookups run in code, and `previous_response_id` reuse between passes.
- The API key lives only on the backend (`SUBQ_API_KEY`); it is never sent to the browser.
- The system prompt enforces: no invented figures or citations, facts vs calculations vs inferences, no causation from correlation, never present expectations as results, and never claim to have read documents that were not supplied.

## Configuration

| Variable | Purpose |
| --- | --- |
| `SUBQ_API_KEY` | SubQ API key (backend only) |
| `SUBQ_MODEL` | model id, default `subq-savant-1.4` |
| `SUBQ_BASE_URL` | API base URL |
| `FINSIGHT_CONTEXT_BUDGET` | default context budget in tokens (3,872,000) |
| `SUBQ_MAX_OUTPUT_TOKENS` | output cap per call (128,000) |
| `FINSIGHT_DB_PATH` | SQLite database location |
| `SEC_USER_AGENT` | contact string for SEC EDGAR requests |

## Testing

```powershell
cd backend
python -m pytest -q      # 93 tests
```

Covers deterministic calculations (zero divisors, negatives, missing data), HTML/PDF ingestion, XBRL extraction and page attribution, quarterly YTD transformation, context budgeting and coverage modes, evidence validation (typed claims, entity/period checks, contradiction status), management audit, risk diffs, contradiction candidates, API endpoints and report export. The frontend is checked with a Playwright smoke run across every page, and accuracy is measured with `scripts/evaluate_accuracy.py` (oracle and open-book modes, Wilson confidence intervals).

## Known limitations

- The SubQ API has been observed dropping very long requests (~1000 s); very large contexts are slow and may need retries.
- Segment tables are parsed only where the filing layout is machine-readable.
- For SEC HTML filings, page references point at FinSight's normalized PDF rendition (the original SEC document is linked as the source URL).
- Open-book accuracy is 33-83% depending on context budget - always verify important numbers against the cited page.
