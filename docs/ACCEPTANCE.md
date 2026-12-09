# MVP Acceptance Matrix

Maps the PRD's acceptance criteria (section 12) to evidence in the repository.
Status as of 2026-12-10.

## Document intelligence

| Criterion | Status | Evidence |
| --- | --- | --- |
| At least 10 years of NVIDIA annual reports ingested | Done - 15 years (FY2012-FY2026) | `data/filings/manifest.json`, `documents` table (15 rows, 1,652 pages) |
| Documents correctly classified | Done | All `document_type = '10-K'`, fiscal years recorded |
| Reporting periods recorded | Done | `documents.fiscal_year` / `fiscal_period` |
| Source page references preserved | Done | Page-level text in `document_pages`; 280/297 metrics have `source_page` |
| Duplicate documents handled | Done | SHA-256 `content_hash` unique + `is_duplicate_of`; `tests/test_documents.py::test_ingest_pdf_preserves_pages_and_deduplicates` |
| Financial figures stored in structured form | Done | `financial_metrics` (297 rows, XBRL source tags) |

## Financial intelligence

| Criterion | Status | Evidence |
| --- | --- | --- |
| Revenue history can be displayed | Done | `/api/financials`, Overview + Financial History pages |
| Gross and operating margins can be calculated | Done | `calculations.py`, `tests/test_calculations.py`, `calculation_records` |
| Cash-flow metrics can be calculated | Done | Free cash flow + FCF margin |
| Historical financial events can be displayed | Done | 55 events, Events page |
| Event relationships can be explored | Done | 58 relationships with explicit "association, not causation" notes |

## AI reasoning

| Criterion | Status | Evidence |
| --- | --- | --- |
| SubQ Savant integrated successfully | Done | Live call verified: `subq-savant-1.4` at `https://api.subq.ai/v1/responses` |
| Answers questions spanning multiple reporting periods | Done | Investigation #2 supplied all 15 periods; 90,926 input tokens (API-measured) |
| Produces structured investigations | Done | `ResearchResponse` schema + coercion with recorded warnings |
| Context usage measured accurately | Done | API `usage` when present, otherwise marked `estimated` (`context_runs.token_source`) |
| Source evidence attached to important claims | Done | 25 claims with `[S#]` evidence ids -> `evidence_references` |
| Unsupported claims flagged | Done | 19 verified / 6 unverifiable / 0 unsupported in investigation #2 |

## User experience

| Criterion | Status | Evidence |
| --- | --- | --- |
| Dashboard functional | Done | Playwright smoke test, all pages OK |
| Financial charts use actual extracted data | Done | ECharts fed by `/api/financials` |
| Event timeline works | Done | Events page, filters + relationships |
| Investigation interface works | Done | Create -> async run -> workspace with report/evidence/calculations/context tabs |
| Evidence references open the relevant document | Done | `SourceLink` -> `/documents/:id?page=N` viewer |
| Research reports can be exported | Done | `GET /api/investigations/{id}/report.pdf` (investigation #2: 19 KB PDF) |

## Competition readiness

| Criterion | Status | Evidence |
| --- | --- | --- |
| Five benchmark scenarios available | Done | All five scenarios A-E completed via `scripts/run_benchmarks.py`; results in `benchmarks/` and `DEVELOPMENT.md` |
| At least one full long-context investigation demonstrated | Done | Investigation #2 (100k budget, 15 documents, all periods) |
| Demo video recorded | Not done | Requires the user's recording; outlined in README |
| GitHub repository contains setup instructions | Partially | Local git repo + README; no remote configured |
| README explains SubQ Savant integration | Done | README section "SubQ Savant integration" |
| Competition entry includes repository and demo links | Not done | Submission step outside the codebase |
