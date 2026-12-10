# FinSight - Development Status

Updated: 2026-12-10

## Completed

- [x] Project scaffold: backend (FastAPI), frontend (React + TS + Tailwind + ECharts), SQLite schema with all PRD-required tables + FTS5.
- [x] SEC EDGAR acquisition: 15 NVIDIA 10-Ks (FY2012-FY2026) + XBRL company facts, with fair-access User-Agent and throttling.
- [x] Document ingestion: HTML -> ordered text blocks -> paginated PDF rendition; page-level text + section headings stored; dedupe by SHA-256; manual PDF upload supported.
- [x] Structured extraction: ~300 annual metrics across 15 years from XBRL; page attribution to the source 10-K (280/297 attributed; the rest honestly recorded without a page).
- [x] Segment revenue extraction from 10-K tables, sum-validated against total revenue (7 of 15 filings have a machine-parseable segment table; the rest are recorded as missing).
- [x] Event intelligence: 55 deterministic events + 58 relationships (temporal and explicitly-labelled "possible cause" links).
- [x] Management statements: 92 forward-looking sentences from MD&A with page references.
- [x] SubQ Savant client: `/responses` endpoint, retries, JSON repair, usage extraction. Verified against the live API.
- [x] Context assembly: three-level strategy (digests -> ranked pages -> evidence ids), configurable budget (400k default), exact record of supplied/excluded sources.
- [x] Investigation orchestration: async API runs, schema validation with coercion warnings, deterministic calculation records, claim-level evidence validation.
- [x] Evidence validation: verified / unverifiable / unsupported classification with numeric matching against cited sources and calculation values.
- [x] REST API: overview, financials, events, statements, documents (list/detail/pages/search/upload/file), investigations (create/list/detail), PDF report export.
- [x] Frontend: Overview, Financial history, Events, Investigations workspace, Documents + viewer, Research reports, Settings - light professional workspace (IBM Plex Sans/Mono).
- [x] Backend test suite: 41 tests passing (`python -m pytest -q`).
- [x] First successful long-context investigation (real SubQ API, 100k budget): 90,926 input / 22,285 output tokens (API-measured), all 15 documents and 15 reporting periods supplied, 25 claims -> 19 verified, 6 unverifiable, 0 unsupported. PDF report exported (`data/reports/investigation_2.pdf`).
- [x] Browser smoke test (Playwright): all 8 pages render with no console errors; document search and investigation detail verified.
- [x] Benchmark scenarios A (Historical Recall) and C (Contradiction Detection) completed with real API runs and recorded metrics; B/D/E re-run in progress after raising the output cap.
- [x] All five benchmark scenarios (A-E) completed successfully with real API runs; metrics recorded in `benchmarks/` and `DEVELOPMENT.md`.
- [x] Multi-company support: company registry + switcher, per-company ingestion/extraction/events/statements, multi-company context assembly for investigations, and a Compare workspace (NVIDIA + AMD loaded from SEC EDGAR as proof; AMD 5 annual reports).
- [x] Arbitrary document uploads attached to an existing company or a new one created on the fly.
- [x] Trust layer: typed atomic claims (entity/period/metric/value/unit/quote), structured calculation matching, entity/period source checks, `contradictory` validation status (48+ tests).
- [x] Context modes (exhaustive/hybrid/focused) with a persisted coverage receipt, cross-year page dedupe with stable [S#] aliases, relevance-last ordering.
- [x] Native `json_schema` structured output with graceful fallback; resumable multi-pass skeleton (route -> plan -> report) checkpointed in SQLite.
- [x] Contradiction candidate engine (metric restatements, statement-vs-outcome) at `GET /api/contradictions`.
- [x] Claim-ledger UI, coverage receipt panel, contradictions section, peer divergence view.
- [x] Accuracy harness (`scripts/evaluate_accuracy.py`): deterministic 50/50 (consistency), full live run 49/50 = 98.0% with subq-savant-1.4 (numeric QA 96.7%, longitudinal 100%, cross-company 100%) - see `docs/ACCURACY.md`.

## In progress / next

- [ ] Quarterly filings (10-Q): YTD -> discrete-quarter transformation (deliberately deferred; PRD says add after the annual pipeline works reliably).
- [ ] Segment revenue for the 8 older filings where no machine-parseable segment table was found (recorded as missing, never guessed).
- [ ] LLM-assisted qualitative event extraction (product launches, acquisitions, regulatory) with quote validation.
- [ ] Management statement outcome evaluation (fulfilled / delayed / contradicted) as a persisted field.
- [ ] Run all five benchmark scenarios and record results (runner: `scripts/run_benchmarks.py`).
- [ ] Demo video recording and competition submission.

## Known issues / limitations

- Investigation failures observed and their causes (all recorded, never hidden): (1) output truncation - fixed by an explicit 32k output cap plus an incomplete-response check that rejects truncated JSON; (2) transport drops - the SubQ connection has been observed dropping at ~340s (twice in a row on the flagship question) and at ~1027s for very large requests. Client-side handling: fast failures are retried, attempts longer than 900s fail fast with an actionable message, and every failure is persisted with its reason. These are server-side/network conditions; the app surfaces them instead of pretending. Benchmarks A-E all completed successfully on retry, and investigation #2 completed at a 100k budget.

- Page references for SEC HTML filings point at FinSight's normalized PDF rendition (stable pagination of the exact filing text); the original SEC document is linked as `source_url`. Page numbers do not correspond to a paper original because SEC HTML filings have none.
- The SubQ API does not publish context length metadata in `GET /models`, but the official docs state a 4M shared context window with a 3,872,000 input / 128,000 output practical split; FinSight now defaults to those documented limits. Observed: requests surviving ~970s completed, while requests near ~1030s were disconnected by the server - likely a ~1000s request timeout, so very large contexts may only be practical when the response is fast.
- Event relationships are deterministic heuristics; causation is never asserted (low-confidence "possible_cause" only).
- Frontend bundle includes the full ECharts import (~470 kB gzipped); acceptable for a local workspace, code splitting is a later optimisation.

## Architecture (current)

- SQLite (WAL) with 15 tables, FTS5 over document pages.
- Backend services are modular (`app/services/*`), API routers under `app/api/*`.
- Investigations run in FastAPI background tasks; status is persisted in `investigations` and `context_runs`.

## Data coverage

- Documents: 15 annual reports (10-K), FY2012-FY2026, 1,652 pages. No missing years in that range.
- Financial metrics: 297 records (20 metric families), all pointing at a source document.
- Events: 55; relationships: 58; management statements: 92.

## API integration status

- Model: `subq-savant-1.4` via `https://api.subq.ai/v1/responses` - verified working (live call returned usage: input_tokens/output_tokens).
- Key handling: backend environment only.

## Benchmark results

Runner: `scripts/run_benchmarks.py` (scenarios A-E from the PRD), results in `benchmarks/`.

| Scenario | Status | Input/Output tokens (API) | Docs | Elapsed | Claim validation |
| --- | --- | --- | --- | --- | --- |
| A - Historical Recall | OK | 57,955 / 2,555 | 15 | 21.5s | 3 verified, 0 unsupported |
| B - Cross-Year Reasoning | OK (retry) | 57,035 / 12,520 | 15 | 251.6s | 12 verified, 2 unverifiable, 0 unsupported |
| C - Contradiction Detection | OK | 57,007 / 15,429 | 15 | 278.4s | 3 verified, 5 unverifiable, 0 unsupported |
| D - Multi-Document Synthesis | OK (30k budget) | 31,437 / 15,864 | 14 | 140.8s | 10 verified, 7 unverifiable, 0 unsupported |
| E - Event Reconstruction | OK (30k budget) | 30,537 / 11,390 | 13 | 94.6s | 15 verified, 3 unverifiable, 0 unsupported |

All five scenarios completed with zero unsupported claims. D and E were first attempted at a 60k budget; both were disconnected by the server after ~1027s (likely a ~1000s request timeout) and succeeded at a 30k budget in 95-141s. At the smaller budget the assembler supplied 13-14 of the 15 documents - the excluded ones are recorded per run, never silently dropped.

Note: B's first attempt was truncated by the API output cap. FinSight detected the incomplete
response and recorded it as a failure instead of accepting partial output; the cap was raised
from 16k to 32k output tokens and the scenario re-run.
