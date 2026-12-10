# FinSight Product Research

**Date:** 2026-12-10
**Scope:** product direction, long-context strategy, user value, prioritization
**Method:** read-only review of the FinSight codebase (`backend/app/services/*`), SubQ Savant API docs (docs.subq.ai), competitor product/pricing pages, and recent research on long-context QA, financial QA and 10-K disclosure.

---

## 0. Where the product stands

What actually exists, from the code rather than the pitch:

- **Provenance layer.** Page-level text from normalized PDF renditions, section headings, FTS5, content-hash dedupe, XBRL metrics attributed back to filing pages (`documents.py`, `extraction.py`).
- **Deterministic layer.** Margins/FCF/CAGR in pure Python (`calculations.py`), heuristic event detection with explicit relationships (`events.py`), management-statement extraction (`statements.py`).
- **Context assembly** (`context.py`). Four digest sources (profile, metrics, events, statements) plus pages ranked by keyword overlap and section priority, filled to one budget; excluded documents recorded.
- **Investigation** (`investigations.py`). Exactly **one** Savant call (900 s timeout), a prompt-only JSON schema, one JSON-repair retry, then claim validation.
- **API client** (`savant.py`). Plain `/responses` text calls. No `json_schema`, no file inputs, no conversations, no function calling, no streaming.
- **Evidence validation** (`evidence.py`). Regex-extracted numbers matched against cited page text and a flat list of calculation values; statuses `verified`, `unverifiable`, `unsupported`; `contradictory` is reserved but never produced.
- **Claim shape** (`schemas.py`). `text`, `claim_type`, `evidence_ids`, `confidence`. No entity, period, metric, value or unit.

The foundation is strong. The gap is not data breadth; it is **investigation depth** and **claim structure**. Everything below follows from that.

Competitive center of gravity:

| Product | Center of gravity | Gap FinSight can own |
| --- | --- | --- |
| Koyfin | Market analytics, charts, macro dashboards; filings are one feature | No deep cross-document reasoning over filings |
| FinChat / Fiscal.ai | Citation-backed AI assistant over licensed fundamentals | Chat answers over standardized data, not audited investigations over primary documents |
| AlphaSense (+ BamSEC) | Enterprise search across 500M+ documents, generative search, expert transcripts, Canalyst models | Passage citations, not per-claim numeric verification against XBRL; enterprise pricing |
| BamSEC | Fast filing reader, table export, filing comparison | Finds and organizes; does not synthesize or audit |
| Bloomberg | The terminal: everything, everywhere | Cost and complexity; not a focused evidence-checked research memo |

---

## 1. Uniqueness: what FinSight can do that these products cannot

The differentiator is not "long context" by itself (it is becoming a commodity) and not "AI over filings" (already crowded). It is the combination of three assets that compound:

1. **A very long context** (4M tokens) that can hold an entire multi-year corpus at once.
2. **A structured layer** (XBRL facts, deterministic calculations, events, statements) that gives the model ground truth to reason *against*, not just text to summarize.
3. **Evidence validation** that turns model output into auditable claims with a pass/fail status.

Long context alone produces plausible prose. Structured data alone produces dashboards. Validation alone is a feature. Together they enable products nobody else in this list ships.

### 1.1 Exhaustive investigations with a coverage receipt

**What it is.** An investigation mode that reads the *whole* corpus for the selected companies, and reports exactly what was read and what was excluded ("all 15 NVIDIA 10-Ks, 2,847 pages; 0 excluded" or "AMD FY2021-FY2023 excluded for budget"). Exhaustiveness is a first-class output, not a hope.

**Why FinSight.** Retrieval-based tools can only say "here are the top passages". A long-context system can say "I considered every page". FinanceBench shows the gap: long-context GPT-4-Turbo scored 79% on filing QA versus 50% with a single vector store, and 85% with oracle evidence pages. The binding constraint is *access to the right information*, and exhaustive context is the most direct way to remove retrieval misses. For diligence questions ("has this risk ever been disclosed?", "did they ever mention X?"), absence is as important as presence, and only exhaustive reading can support a negative claim.

**Who cares.** Analysts doing diligence, researchers testing a hypothesis, anyone who needs "no page was skipped" rather than "the top 8 chunks looked relevant".

### 1.2 The claim ledger: every number has a receipt

**What it is.** The primary artifact is not a chat transcript or a memo. It is a ledger of typed claims, each with entity, period, metric, value, unit, evidence ids, a supporting quote, and a validation status. The memo is a *view* over the ledger. Every figure in every report can be clicked back to the XBRL fact and the page, or flagged.

**Why FinSight.** AlphaSense and FinChat cite passages. None of them validate each figure deterministically against the company's own XBRL and against the cited page. FinanceBench and Fin-RATE both document that plausible-but-wrong numbers are the dominant failure mode; a citation does not catch a number that is wrong but *present* on the page. FinSight's deterministic layer can. This is a trust product, not a search product.

**Who cares.** Anyone who will put the output in front of a client, a committee or a grade. It is also the best demo: show a claim being flagged as unsupported in real time.

### 1.3 Management accountability over 15 years

**What it is.** Extract every forward-looking management statement from each 10-K ("we expect...", "we believe...", "we will..."), then check it against what later filings actually reported. Output: a promise-vs-outcome scorecard with both sides cited, classified as realized / partially / missed / not evaluable, plus a calibration profile over time.

**Why FinSight.** This requires all 15 years in one context *and* structured metrics *and* statement extraction. A retrieval tool cannot reliably join a 2016 promise to a 2020 outcome; a data terminal does not read prose. The academic literature supports the value: management forecasts are systematically optimistic and investors do not fully anticipate the bias. The product makes the bias legible per company and per topic (capex, margins, demand, competition).

**Who cares.** Investors (is this management credible?), researchers (calibration studies), students (how to read MD&A critically).

### 1.4 The contradiction and disclosure-change engine

**What it is.** A dedicated pass that finds where a company's story changed or contradicted itself: risk factors added or removed, a metric restated, a narrative claim that conflicts with the XBRL number, a policy change, a hedge that appeared, a claim that flipped between years or between sections. Output is a structured contradiction graph (claim A [S#] vs claim B [S#], type, severity), not a list of vibes.

**Why FinSight.** "Lazy Prices" (Cohen, Malloy & Nguyen) shows 10-K language changes, especially in risk factors, carry substantial return predictability; investors underreact. BamSEC has document comparison but no interpretation; AI chat tools summarize each document separately. A long-context model with deterministic candidate generation can adjudicate cross-year contradictions with page evidence. The hybrid matters: regex/diff proposes, the model disposes, the validator checks.

**Who cares.** Investors (change is signal), researchers (disclosure studies), students (see how a company's story evolves).

### 1.5 Entity-safe peer divergence in one context

**What it is.** Compare NVIDIA and AMD over overlapping periods in a single investigation, with every comparative claim required to name both entities and periods and cite both evidence sets. A validator checks that each number actually belongs to the named company (XBRL attribution) and the named period (document year).

**Why FinSight.** Fin-RATE documents exactly this failure: accuracy drops 18.6% on longitudinal tasks and 14.35% on cross-entity tasks, driven by comparison hallucinations and temporal/entity mismatches. Most tools avoid the problem by doing one company at a time and leaving synthesis to the human. FinSight can do per-company passes first, then a comparison pass over verified findings, and *mechanically* check attribution. Same context, two companies, no cross-contamination.

**Who cares.** Analysts writing comps and peer notes, researchers, students learning comparative analysis.

### 1.6 What not to be

- Not a chat wrapper ("ask anything about filings") - crowded, undifferentiated, and the weakest use of a 4M context.
- Not a dashboard or market-data terminal - Koyfin and Bloomberg win that, and FinSight has no price data.
- Not a generic document summarizer - summaries are the commodity layer.
- Not a search box - BamSEC and EDGAR full-text already exist.
- Not a transcript/expert-network product - different business.

The wedge is: **the auditable longitudinal investigation**. Exhaustive reading, structured ground truth, and claim-level receipts, aimed at questions that span years and companies.

---

## 2. Maximizing a 4M-token SubQ Savant

### 2.1 API capabilities FinSight is not using yet

The SubQ Responses API documents four things that map directly onto weaknesses in the current client:

| Capability | Current use | Recommended use |
| --- | --- | --- |
| `text.format: {type: "json_schema", name, strict, schema}` | Prompt-only JSON + one repair retry | Native structured output per pass; small flat schemas; enums; `additionalProperties: false` |
| Files API (`file_id`) | None | Upload normalized PDFs once per document; reuse across investigations (experiment: confirm page provenance survives) |
| Conversations / `previous_response_id` | None | Multi-pass and follow-ups without resending the corpus each time (not available to zero-data-retention orgs) |
| Function calling | None | Let the model call deterministic tools: `lookup_metric`, `calculate`, `fetch_page` - so arithmetic and lookups are always executed in code |

Also available: `max_output_tokens` tuning, streaming (check the Responses endpoint), and the Decisions API for cheap classification (e.g., routing a question type) when a full generation is overkill.

Caveat: server-stored conversations trade privacy for efficiency. For a local-first product, keep conversations opt-in and prefer `previous_response_id` within one investigation rather than persistent storage.

### 2.2 Context assembly

**Add coverage modes instead of one budget.**

- **Exhaustive** - every page of every selected document. Default for one company; it usually fits.
- **Hybrid** - all pages of the primary company, ranked pages of peers. Default for multi-company when exhaustive exceeds the safe budget.
- **Delta** - the latest filing in full, earlier filings only where they differ from the prior year (see below). Best for longitudinal "what changed" questions.
- **Focused** - current behavior. Best for narrow questions and interactive latency.

Store the mode and a coverage receipt with each run; show it in the UI. Exhaustiveness should be a visible property, not an internal detail.

**Deduplicate across years.** 10-K boilerplate repeats heavily. If a page is byte-identical (or near-identical) to an earlier year's page, include it once with aliases: `[S12] NVIDIA FY2019 10-K p.34 (identical in FY2020-FY2022, S12a-c)`. This cuts tokens dramatically while preserving the "every page accounted for" guarantee. Ingestion already hashes content; extend the idea across filings and pages.

**Assemble by section, not just page.** Pages are the provenance unit; Items are the semantic unit. Group pages into sections (Item 1, 1A, 7, 8...) and let the ranking operate on sections with page ranges. Delta mode then becomes "changed sentences within Item 1A", which is exactly the Lazy Prices signal.

**Order for the middle.** Models attend unevenly across very long inputs ("lost in the middle" is well documented). Put the question and schema at the top *and* repeat the critical instructions at the bottom; place digests first and the most relevant raw pages near the end; group documents by company and chronologically within company; give every source a header with company, fiscal year, section and page so entity/time attribution is always visible.

**Budget honestly.** 3,872,000 is the input *ceiling*, not a target. Leave output headroom (16k-32k per pass), and cap input by measured latency: a 4M-token prefill may take several minutes; at ~1000 s the connection drops. Calibrate tokens/second once per deployment and set `safe_input_budget = tokens_per_second * 600`. Prefer several 300-800k passes over one 3.9M pass for anything that must finish reliably.

**Keep evidence ids stable.** `[S#]` ids must mean the same source across every pass of an investigation, so a claim from pass 2 can be verified in pass 4. If dedupe creates aliases, keep one canonical id with aliases.

### 2.3 Multi-pass investigation blueprint

Replace the single call with a resumable pipeline. Each pass has its own small schema, its own context budget, and a checkpoint in SQLite.

```
P0  Route        classify question (lookup | trend | comparison | causal | audit | teaching)
                 -> pick recipe, companies, coverage mode, budget
P1  Plan         decompose into 3-8 sub-questions; for each: evidence needed,
                 years, sections, expected source types
P2  Read         per company (parallel): whole corpus -> structured reading notes
                 (per section: what it says, page refs, tables, surprises)
P3  Extract      per sub-question: atomic typed claims with [S#] + supporting quote
P4  Verify       adversarial pass: try to falsify each claim against the corpus;
                 plus deterministic checks (entity, period, unit, XBRL, calculation id)
P5  Repair       only failed claims + their cited pages: correct or retract
P6  Synthesize   memo written from verified claims only; unsupported kept in a
                 separate "flagged" section, never silently dropped
P7  Follow-up    optional drill-down in the same conversation (previous_response_id)
```

Why this shape:

- **It fits the timeout.** Each pass is far below 4M tokens, so a failure costs one pass, not the whole investigation.
- **It gives the model a job per pass.** "Read and take notes" is a different task from "write the memo"; mixing them in one prompt is why single-shot reports are shallow across some years and deep in others.
- **It creates checkpoints for validation.** Deterministic gates between handoffs outperform a single end-of-pipeline check: the "hallucination snowball" study found hallucination survival dropped from 60.7% (no verification) to 16.2% with boundary gates, while an end-only check barely moved the needle (58.4%).
- **It makes the work visible.** The UI can show the plan, the reading notes, the claims under verification, and the repair diff - which is exactly what a competition demo needs.

The same pattern appears in recent research from different angles: ParSer separates parallel reading from lead-agent reasoning; SPD-RAG assigns a sub-agent per document; SLIDERS extracts into a reconciled relational state; DocChecker builds a cross-document property graph for contradiction detection. FinSight does not need their architectures, but the lesson is consistent: **decouple reading, extraction, verification and synthesis.**

### 2.4 Cross-company synthesis

- **Isolate first, compare second.** Run P2/P3 per company. Never ask one pass to "analyze NVDA and AMD" from raw pages.
- **Compare verified findings, not raw text.** P6 receives a comparison table of verified claims plus a small set of targeted pages for anything comparative.
- **Force a comparative claim template:** `{metric, company_a, value_a, period_a, evidence_a, company_b, value_b, period_b, evidence_b, direction, magnitude}`. Free-form "NVDA is more profitable" is not a claim; the template is.
- **Validate attribution mechanically.** Check the company in the claim against (a) the cited source's company, (b) the XBRL owner of the value, and (c) the period against the document year. Fin-RATE's cross-entity errors are exactly what this catches.
- **Normalize periods.** NVIDIA's fiscal year ends in January; AMD's in December. State the basis in every comparison and refuse to compare mismatched periods without a label.

### 2.5 Contradiction hunting

Do it as a hybrid: deterministic candidate generation, model adjudication, validator confirmation.

Candidate generators (cheap, no LLM):

1. **Metric restatements** - same metric/year with different values across filings or XBRL tags.
2. **Narrative vs number** - a claim of "record revenue"/"margin expansion"/"strong demand" next to the XBRL series that says otherwise.
3. **Risk-factor diff** - added/removed/modified sentences in Item 1A between years.
4. **Statement vs outcome** - a promise followed by a miss (see 2.6).
5. **Policy changes** - "we now recognize...", "we changed our definition of...".
6. **Cross-company inconsistency** - same accounting treatment described differently by peers.

Then the model adjudicates with full context: for each candidate, return `{type, severity, claim_a: {text, S#}, claim_b: {text, S#}, explanation, could_be_legitimate}`. The validator confirms both ids exist and both quotes appear on their cited pages. This turns "contradictions" from a string list into an auditable graph - and the "could be legitimate" field keeps it from crying wolf on restatements or genuine policy changes.

A "red team" variant - *assume management is hiding something; find where the story is too convenient* - is a good demo and a good research tool, as long as every output remains a claim with evidence.

### 2.6 Management-vs-outcome auditing

- **Taxonomy first.** Classify statements by type (revenue/demand, margin, capex, competition, liquidity, strategy, risk) and horizon (next year, 3-5 years, open-ended).
- **Link deterministically where possible.** A capex statement for FY2019 links to the FY2019 and FY2020 XBRL capex; a demand statement may need a page-level outcome quote.
- **Adjudicate with both sides present.** The pass receives the statement page and the later outcome page/metric, and must cite both. Outcome classes: `realized`, `partially`, `missed`, `reversed`, `not_evaluable`.
- **Score calibration, not vibes.** Per company and per category: hit rate, optimism bias (promised vs delivered), and whether misses were acknowledged later.
- **Refuse ambiguity.** "We believe AI is a large opportunity" is not a forecast. Mark it not evaluable rather than scoring it.

### 2.7 Question routing and decomposition

Not every question deserves a 4M-token investigation. Add a router:

| Type | Example | Route |
| --- | --- | --- |
| Lookup | "FY2024 revenue?" | XBRL + calculation, no LLM |
| Trend | "gross margin path 2012-2026" | XBRL series + one small LLM pass for explanation |
| Comparison | "NVDA vs AMD capex intensity" | Per-company structured pass + comparison template |
| Causal | "why did margins compress in FY2023?" | Full multi-pass investigation |
| Audit | "did management deliver on 2019 promises?" | Management-audit recipe |
| Contradiction | "where has the story changed?" | Contradiction recipe |
| Teaching | "explain this risk factor" | Small-context explainer with page evidence |

For broad prompts ("analyze NVIDIA's evolution"), P1 must produce a coverage matrix: sub-question x year range, so the investigation cannot quietly skip 2013 and 2014. The report's limitations section should list uncovered cells.

### 2.8 Output structuring

- **Native `json_schema`** instead of prompt-only JSON. Small, flat schemas per pass. Enums for claim types, statuses and outcome classes. No deep nesting.
- **Atomic typed claims.** One fact per claim: `{claim_id, text, claim_type, entity, period, metric, value, unit, evidence_ids, supporting_quote, confidence}`. This is the single biggest upgrade to validation: the validator can check the *value* against XBRL, the *entity* against the source, and the *period* against the document year, instead of regex-matching prose.
- **Stable ids across passes.** Claim ids and evidence ids must survive P3 -> P4 -> P5 so a repair maps to the original.
- **Allow abstention.** An explicit `no_answer` / `insufficient_evidence` field is better than forcing a claim.
- **No free numbers in prose.** If a number appears in the executive summary, it must reference a claim id. The report renderer can then annotate every figure with its status.

### 2.9 Validation loops

The current validator is a good start but has three structural limits worth fixing:

1. **A flat list of calculation values is too permissive.** Any number matching *any* calculation passes. Pass structured calculation records (`id, metric, year, value, unit`) and require claims to cite a specific one, then compare exactly.
2. **`contradictory` is never assigned.** Implement it: if the cited source contains the same metric label with a different value, or XBRL disagrees with the claim, mark contradictory rather than unverifiable. Contradiction is more informative than "not found".
3. **Source appropriateness is unchecked.** A claim about FY2020 citing a FY2015 page currently passes if the number happens to appear there. Add checks for entity, period and section.

Then close the loop:

- **Repair pass** on failures only (small context, fast): "these claims were unsupported; correct them using the cited pages or retract them".
- **Cross-claim consistency**: the same metric must not have two values in one report without an explicit reconciliation.
- **Final gate**: the memo may only cite verified claims; everything else goes to a visible "flagged" section. The current product already refuses to hide unsupported claims - keep that as a hard rule.

### 2.10 Budget, caching, batching, timeouts

- **Reading-note cache.** Store per-document structured notes keyed by `(document content hash, prompt version)`. Future investigations reuse them instead of re-reading raw pages. This is the single best cost/latency optimization for a single-user workspace.
- **Conversation reuse.** Within one investigation, pass `previous_response_id` so later passes inherit earlier context. Across investigations, start fresh (notes are the cross-investigation cache).
- **Parallelize per company.** Independent companies can run concurrently; SQLite writes should be serialized or each worker gets its own connection.
- **Batch extraction, not generation.** Since long context is the strength, read all years in one call per company rather than one call per year. Reserve small calls for repair and classification.
- **Checkpoint every pass.** Persist plan, notes, claims and statuses. A dropped connection should resume at the next pass, not restart.
- **Cap by measured latency.** Keep each call under ~500-700 s; set `max_output_tokens` to 16k-32k for analytical passes; stream if the API supports it to keep the connection alive and show progress.
- **Reuse files.** Upload each normalized PDF once via the Files API and reference it by id where the input format allows; avoid re-sending unchanged bytes.

### 2.11 Evaluation

Extend the existing A-E benchmarks with a golden set built from XBRL (answers are known):

- **Numeric QA** - 30 lookups with exact answers; target 100% (deterministic route).
- **Longitudinal** - CAGR, margin path, first year a metric crossed a threshold; target >90%.
- **Cross-company** - 20 comparative questions with entity-swap traps; measure entity-attribution errors (target 0).
- **Contradiction** - seeded contradictions (edited pages) plus real restatements; measure precision/recall.
- **Management audit** - 10 statements with known outcomes; measure classification accuracy.
- **Coverage** - questions whose answer is on an excluded page; measure how often the coverage receipt predicted the miss.

Track per run: verified claim rate, unsupported rate, contradiction recall, input tokens, latency, and cost per investigation. Put the numbers in the report's methodology section - a competition judge will trust a product that measures itself.

---

## 3. User value by persona

### 3.1 Researcher (academic, analyst, due-diligence)

| Idea | Rationale |
| --- | --- |
| Exhaustive mode + coverage receipt | "No page skipped" is the precondition for negative findings and reproducible research. |
| Contradiction/change ledger with page-level diffs | Turns 15 filings into a traceable history of what the company changed and when. |
| Point-in-time replay (slice the corpus at a date) | Answers "what could an investor have known on date D?" - the foundation of any event study. |
| Reproducible methodology export (calculation records + evidence map) | A research memo that can be audited is worth more than one that reads well. |
| Mixed corpus: filings + my own PDFs | Bring a data room, a paper or a broker note into the same investigation as the 10-Ks. |
| Batch mode across companies | Run one question across a sector and get a comparable table, not N chats. |

### 3.2 Investor / analyst

| Idea | Rationale |
| --- | --- |
| Management promise-vs-delivery scorecard | Credibility is the most reusable output of a 10-K stack, and nobody ships it. |
| Risk-factor change radar (added/removed/rewritten, severity-ranked) | Research shows 10-K language changes, especially in risk factors, are predictive and underreacted to. |
| "What changed since the last filing" brief | The highest-frequency real workflow in filings research. |
| Peer divergence view (margins, capex intensity, R&D, working capital) | Comparisons are where the analysis happens; entity-safe synthesis is the hard part. |
| Claim-level trust UI (verified / unsupported / contradictory badges) | The reason to use AI in an investment memo is speed; the reason not to is errors. This resolves the tension. |
| Quarterly filings + 8-Ks | A serious product cannot stay annual-only; 10-Qs are where the recent story lives. |

### 3.3 Student

| Idea | Rationale |
| --- | --- |
| Page-grounded explainer ("explain this section like I'm new, cite the page") | Learn from the primary source, not from a summary of it. |
| Guided case study (compare two companies with prompts and checkpoints) | Turns reading into an active exercise. |
| Quiz/flashcards generated from filings with page evidence | Retrieval practice, and every answer is checkable. |
| Timeline storytelling (company history reconstructed from its own filings) | Makes 15 years of documents feel like a narrative. |
| Glossary extracted from filings ("what does *backlog* mean here?") | Domain vocabulary is the usual blocker for students. |
| Socratic mode (ask before telling) | The difference between a tutor and an answer machine. |

---

## 4. Prioritization: top 10 by impact vs effort

Impact = product/competition value; effort = engineering + validation. Scores 1-5.

| # | Idea | Impact | Effort | Build next? |
| --- | --- | --- | --- | --- |
| 1 | Native `json_schema` structured outputs per pass | 4 | 1 | **Yes** |
| 2 | Claim repair loop (validate -> targeted re-ask -> re-validate) | 4 | 1 | **Yes** |
| 3 | Exhaustive coverage mode + coverage receipt in the UI | 4 | 1.5 | **Yes** |
| 4 | Typed atomic claims (entity, period, metric, value, unit) + attribution checks | 5 | 2 | **Yes** |
| 5 | Multi-pass investigation orchestrator (plan/read/verify/synthesize) with checkpoints | 5 | 3 | **Yes** |
| 6 | Contradiction and disclosure-change ledger | 5 | 3 | **Yes** |
| 7 | Management promise-vs-outcome scorecard | 5 | 3 | **Yes** (after 4-5) |
| 8 | Entity-safe peer comparison pipeline | 4 | 2.5 | **Yes** (after 5) |
| 9 | Cross-year page dedupe + delta context mode | 3 | 2 | Later |
| 10 | Reading-note cache + follow-up conversations | 3 | 2 | Later |

**Notes on the ranking**

1. **Structured outputs** - the API supports it today; it removes the repair-retry failure mode and makes every downstream parser simpler. Lowest effort, immediate reliability win.
2. **Repair loop** - validation already produces the failure list; feeding it back is a small change with a large visible quality jump.
3. **Exhaustive mode** - mostly a policy change (include all pages, record exclusions) plus UI. The full 3.872M budget is already configured; the missing piece is making coverage an explicit, visible output.
4. **Typed claims** - the highest-leverage change to trust. It also unlocks contradiction detection (`contradictory` can finally be assigned) and entity/period validation.
5. **Multi-pass orchestrator** - the backbone for 6-8. Do it after 1 and 4 so each pass has a schema and a claim shape. Start with 3 passes (plan, read, synthesize) and add verify/repair when the first three are stable.
6. **Contradiction ledger** - the most distinctive demo after the claim ledger. Deterministic candidate generation can ship first; model adjudication second.
7. **Promise-vs-outcome** - the most "only FinSight" feature, and it reuses statements + metrics + validation. Needs careful taxonomy to avoid nonsense scores.
8. **Peer comparison** - high value, but depends on per-company passes and typed claims; schedule after 5.
9. **Dedupe/delta** - a real cost saver for exhaustive runs, but not visible in a demo. Do it when latency or budget hurts.
10. **Reading-note cache + follow-ups** - infrastructure. Valuable for repeat use; skip for a one-shot competition demo.

**High-impact, not next:** table/segment extraction (effort 5), quarterly 10-Q ingestion (effort 4), point-in-time replay (effort 2, could sneak in), student mode (effort 2, good for a persona demo later).

### Suggested MVP sequence

1. Structured outputs + typed claims + repair loop (weeks 1-2). The trust layer.
2. Exhaustive mode + coverage receipt (week 2). The long-context proof.
3. Multi-pass with plan/read/synthesize (weeks 3-4). The depth.
4. Verify pass + contradiction ledger (weeks 4-5). The differentiator.
5. Promise-vs-outcome scorecard (week 5-6). The "nobody else has this" demo.

### What the 5-minute demo should show

1. Ask a hard longitudinal question ("How did NVIDIA's stated strategy and its actual margins evolve, and where did management's promises miss?").
2. Show the plan and the coverage receipt - *all 15 filings, 0 pages excluded*.
3. Show two passes running, then the claim ledger: green verified claims, one red unsupported claim with the exact page that failed to match.
4. Show the repair pass correcting it.
5. Open the contradiction graph: a 2019 promise vs a 2021 outcome, both cited.
6. Click one number: XBRL fact -> page -> calculation record -> the claim that used it.
7. End on the exported memo with the methodology section (tokens, coverage, validation counts).

That demo is impossible to copy with a chat wrapper, and it is exactly what the three assets enable.

### Anti-goals for the MVP

- Market prices, estimates, valuation multiples - different data business.
- Multi-tenant auth, billing, team permissions - not the competition.
- A general-purpose chat tab - dilutes the wedge.
- Fine-tuning - no need; context is the advantage.
- A dashboard clone - Koyfin already won.

---

## Appendix: evidence anchors

- FinanceBench (Islam et al., 2023): long-context GPT-4-Turbo 79% correct vs 50% with a single vector store; oracle evidence pages 85%; hallucinations persist across configurations. https://arxiv.org/abs/2311.11944
- Lazy Prices (Cohen, Malloy & Nguyen, NBER w25084): 10-K language changes, especially risk factors, predict returns; up to 188 bps monthly alpha for changers vs non-changers. https://www.nber.org/papers/w25084
- Fin-RATE (2026): accuracy drops 18.60% on longitudinal and 14.35% on cross-entity SEC-filing tasks; comparison hallucinations and temporal/entity mismatches. https://dl.acm.org/doi/pdf/10.1145/3770855.3817528
- Hallucination Snowball (2026): deterministic gates at every handoff cut hallucination survival from 60.7% to 16.2%; an end-only check barely helped (58.4%). https://arxiv.org/html/2608.14588
- Management earnings forecast literature: forecasts are systematically optimistic; investors do not fully anticipate the bias (Hribar & Yang 2016; review in JAR 2022). https://doi.org/10.1111/1911-3838.12294
- Long-context techniques: ParSer (parallel reading + lead reasoning, 2026), SLIDERS (structured state + reconciliation, 2026), SPD-RAG (sub-agent per document, 2026), DocChecker (cross-document contradiction graph, 2026), ETRACER (polarity-aware evidence grounding, 2026).
- SubQ API docs: structured outputs (`text.format`), file inputs (`file_id`), conversations (`previous_response_id`), function calling. https://docs.subq.ai
