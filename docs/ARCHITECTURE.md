# FinSight Architecture

## Overview

FinSight is a single-user financial research workspace:

```
SEC EDGAR ──► acquisition (scripts/acquire_sec.py)
                 │  manifest.json + companyfacts.json
                 ▼
        document ingestion (app/services/documents.py)
                 │  normalized PDF rendition + page text + section headings
                 ▼
        structured extraction (extraction.py, segments.py, events.py, statements.py)
                 │  financial_metrics, financial_events, management_statements
                 ▼
        context assembly (context.py)  ──► SubQ Savant (savant.py)
                 │                         /responses, subq-savant-1.4
                 ▼
        schema validation + deterministic calculations (calculations.py)
                 │
                 ▼
        evidence validation (evidence.py) ──► structured report + PDF export (reports.py)
```

The backend is FastAPI with a SQLite (WAL) database. The frontend is React + TypeScript + Tailwind CSS + Apache ECharts, built with Vite.

## Design decisions

### Page-level provenance for HTML filings
SEC 10-K filings are HTML and have no page numbers. FinSight converts each filing into a normalized PDF rendition with the exact filing text and stable pagination, and stores every page's text and active section heading. Evidence page references therefore always resolve to a real page of a real local file. The original SEC URL is stored on the document and linked in the UI.

### Structured figures come from XBRL, not the LLM
Annual metrics are read from the SEC XBRL company facts (values NVIDIA itself filed). The LLM never invents base figures. Page attribution searches the local rendition for the reported value (in dollars, thousands or millions) and prefers pages containing the metric label; when no page matches, the metric is kept with `source_page = NULL` and a lower confidence, never a made-up page.

### Deterministic calculations
`calculations.py` is pure Python with explicit edge cases (zero denominators, negative values, missing inputs, period mismatches). Investigation-time results are stored in `calculation_records` with formula and inputs, and are supplied to the model as ground truth for arithmetic.

### Long context, honestly measured
Context assembly ranks pages by question-term overlap and section priority (MD&A, financial statements, risk factors), fills a configurable token budget, and records exactly which sources were supplied (`context_runs.sources_meta`). Excluded documents are listed in the report's limitations. Token counts come from the API's `usage` field when present; otherwise they are marked `estimated`.

### Evidence validation
Each claim must cite `[S#]` source ids that were actually supplied. FinSight extracts numbers from the claim and from the cited sources, matches them with tolerance (including unit scaling and percent forms), and classifies each claim as `verified`, `unverifiable`, `unsupported` or `contradictory`. Unsupported claims are flagged in the UI and the benchmark metrics.

## Database (15 tables)

- `companies`, `documents`, `document_pages` (+ FTS5 index)
- `financial_metrics`, `financial_events`, `event_relationships`, `management_statements`
- `investigations`, `investigation_messages`, `evidence_references`, `calculation_records`, `context_runs`
- `ingestion_jobs`, `benchmarks`

See `backend/app/schema.sql` for the full DDL.

## API

18 operations under `/api` (see `docs/API.md`, generated from the live OpenAPI schema).

## Testing

- `backend/tests`: 41 pytest tests - calculations edge cases, HTML/PDF ingestion, XBRL extraction and page attribution, context budgeting, evidence validation, API endpoints (upload dedupe, report export).
- `scripts/e2e_check.py`: Playwright smoke test of every page with console-error capture and screenshots.
- `scripts/run_benchmarks.py`: the five PRD benchmark scenarios with recorded metrics.
