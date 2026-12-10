"""Investigation orchestration.

Pipeline (PRD section 4.6):
  question -> context assembly -> SubQ Savant -> deterministic calculations
  -> evidence validation -> structured report stored with claim-level evidence.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from datetime import datetime

from .. import config
from ..schemas import Claim, ContextBundle, ResearchResponse
from . import calculations, context, evidence, savant

SYSTEM_PROMPT = """You are SubQ Savant, the reasoning engine of FinSight, a financial research platform.
You investigate the companies supplied in the context using ONLY the supplied source documents
and the supplied deterministic calculations. When several companies are supplied you may
compare them, but never mix one company's figures into another's.

RULES (non-negotiable):
1. Never invent financial figures or source references.
2. Distinguish facts from calculations and inferences (claim_type FACT, CALCULATION, INFERENCE, CHECK).
3. Use the supplied reporting period and accounting basis; never mix quarterly and annual figures.
4. Identify contradictory disclosures when you see them.
5. Explain uncertainty when information is incomplete.
6. Distinguish correlation from causation - never claim one event caused another without
   evidence that establishes the mechanism.
7. Never present management expectations as realized results.
8. Support every important factual conclusion with evidence references.
9. Use the supplied deterministic calculations rather than guessing numerical results.
10. Do not silently ignore missing historical periods.
11. Do not claim to have reviewed documents that were not supplied.
12. Clearly distinguish reported and calculated metrics.

EVIDENCE FORMAT: the context contains [SOURCE S#] ... [/SOURCE S#] blocks.
Every claim's evidence_ids MUST use those exact S# identifiers.
A claim with no matching source will be flagged as unsupported by the validator.

Return ONE JSON object and nothing else.
"""

SCHEMA_SPEC = """{
  "research_question": "string",
  "executive_summary": "string",
  "key_findings": ["string"],
  "historical_events": [{"title": "string", "category": "string", "date": "YYYY-MM-DD or null", "description": "string", "evidence_ids": ["S#"]}],
  "financial_analysis": "string",
  "management_analysis": "string",
  "risks": ["string"],
  "contradictions": ["string"],
  "claims": [{"claim_id": "C1", "text": "string", "claim_type": "FACT|CALCULATION|INFERENCE|CHECK", "evidence_ids": ["S#"], "confidence": 0.0, "entity": "company ticker or name (optional)", "period": "e.g. FY2024 (optional)", "metric": "e.g. revenue (optional)", "value": 0.0, "unit": "USD|ratio|shares (optional)", "supporting_quote": "verbatim quote from the cited page (optional)"}],
  "limitations": ["string"],
  "conclusion": "string"
}"""

# P0 routing: a cheap heuristic decides what kind of investigation this is,
# which coverage mode it gets, and what the planning pass should emphasise.
ROUTE_TYPES = ("lookup", "trend", "comparison", "causal", "audit", "contradiction", "teaching")

COVERAGE_BY_ROUTE = {
    "lookup": "focused",
    "teaching": "focused",
    "trend": "hybrid",
    "comparison": "hybrid",
    "causal": "hybrid",
    "audit": "exhaustive",
    "contradiction": "exhaustive",
}

_ROUTE_PATTERNS = [
    ("contradiction", re.compile(r"contradict|inconsisten|restat|changed|change in|conflict|flip", re.I)),
    ("audit", re.compile(r"deliver|promis|guidance|expectation|walk the talk|follow through|held up", re.I)),
    ("comparison", re.compile(r"compare|comparison|versus|\bvs\.?\b|peer|relative to", re.I)),
    ("causal", re.compile(r"\bwhy\b|cause|caused|driver|drove|explain (the )?(decline|increase|drop|jump)", re.I)),
    ("trend", re.compile(r"trend|over time|path|evolution|evolve|historical|history|since|trajectory|growth|over the years", re.I)),
    ("lookup", re.compile(r"what (is|was|were)|how much|exact(ly)?|value of|number of", re.I)),
    ("teaching", re.compile(r"explain|teach|what does .* mean|help me understand", re.I)),
]

PLAN_SYSTEM_PROMPT = """You are SubQ Savant, the planning stage of a FinSight investigation.
Decompose the research question into 3-6 concrete sub-questions that the report pass must answer.
Use the supplied context to judge what is actually answerable and never invent figures.
Return ONE JSON object and nothing else: {"sub_questions": ["..."]}"""

PLAN_SCHEMA_SPEC = '{"sub_questions": ["string"]}'

PLAN_RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "sub_questions": {
            "type": "array",
            "items": {"type": "string"},
            "minItems": 3,
            "maxItems": 6,
        }
    },
    "required": ["sub_questions"],
    "additionalProperties": False,
}


def classify_question(question: str) -> str:
    """P0 route: heuristic question classification into ROUTE_TYPES."""
    for route, pattern in _ROUTE_PATTERNS:
        if pattern.search(question):
            return route
    return "trend"


def _step_start(conn: sqlite3.Connection, investigation_id: int, pass_name: str,
                extra: dict | None = None) -> tuple[int, dict]:
    """Checkpoint a pipeline pass as an ingestion_jobs row (no schema change)."""
    payload = {"investigation_id": investigation_id, "pass": pass_name, "status": "running"}
    if extra:
        payload.update(extra)
    cur = conn.execute(
        "INSERT INTO ingestion_jobs(job_type, status, payload) "
        "VALUES ('investigation_step', 'running', ?)",
        (json.dumps(payload),),
    )
    conn.commit()
    return int(cur.lastrowid), payload


def _step_finish(conn: sqlite3.Connection, step_id: int, payload: dict, status: str,
                 output: dict | None = None, error: str | None = None) -> None:
    finished = dict(payload)
    finished["status"] = status
    conn.execute(
        "UPDATE ingestion_jobs SET status = ?, payload = ?, result = ?, error = ?, "
        "updated_at = datetime('now') WHERE id = ?",
        (status, json.dumps(finished),
         json.dumps({"output": output}) if output is not None else None,
         error[:2000] if error else None, step_id),
    )
    conn.commit()


def build_plan_prompt(bundle: ContextBundle, question: str, route: str) -> str:
    return (
        f"RESEARCH QUESTION:\n{question}\n\n"
        f"ROUTED QUESTION TYPE: {route}\n\n"
        f"CONTEXT COVERAGE:\nReporting periods supplied: {bundle.reporting_periods}.\n"
        f"Documents supplied: {bundle.document_count}. "
        f"Sources supplied: {len(bundle.sources)}.\n\n"
        f"REQUIRED RESPONSE SCHEMA (JSON):\n{PLAN_SCHEMA_SPEC}\n\n"
        "CONTEXT:\n"
        f"{context.render_context(bundle)}\n"
        "END OF CONTEXT.\n\n"
        "Decompose the research question into 3-6 sub-questions. Return ONE JSON object."
    )


def plan_investigation(conn: sqlite3.Connection, investigation_id: int, bundle: ContextBundle,
                       question: str, route: str) -> dict | None:
    """P1 plan pass. Best effort: any failure returns None and never raises."""
    step_id, payload = _step_start(conn, investigation_id, "P1", {"route": route})
    try:
        parsed, _raw, _text = savant.structured_call(
            build_plan_prompt(bundle, question, route),
            instructions=PLAN_SYSTEM_PROMPT,
            timeout=600,
            max_output_tokens=2000,
            response_schema=PLAN_RESPONSE_SCHEMA,
            schema_name="investigation_plan",
        )
        sub_questions = [str(item).strip() for item in parsed.get("sub_questions") or []
                         if str(item).strip()][:6]
        if len(sub_questions) < 3:
            _step_finish(conn, step_id, payload, "completed",
                         {"sub_questions": sub_questions,
                          "skipped": "fewer than 3 usable sub-questions"})
            return None
        plan = {"sub_questions": sub_questions}
        _step_finish(conn, step_id, payload, "completed", plan)
        return plan
    except Exception as exc:  # noqa: BLE001 - the plan is optional by design
        _step_finish(conn, step_id, payload, "failed", error=str(exc))
        return None


def create_investigation(conn: sqlite3.Connection, company_id: int | list[int], question: str,
                         title: str | None = None) -> int:
    company_ids = [company_id] if isinstance(company_id, int) else list(company_id)
    if not company_ids:
        raise ValueError("at least one company is required")
    cur = conn.execute(
        "INSERT INTO investigations(company_id, company_ids, title, research_question, status) "
        "VALUES (?, ?, ?, ?, 'pending')",
        (company_ids[0], json.dumps(company_ids), title or question[:120], question),
    )
    investigation_id = int(cur.lastrowid)
    conn.execute(
        "INSERT INTO investigation_messages(investigation_id, role, content) VALUES (?, 'user', ?)",
        (investigation_id, question),
    )
    conn.commit()
    return investigation_id


def _metric(conn: sqlite3.Connection, company_id: int, name: str, year: int) -> float | None:
    row = conn.execute(
        "SELECT value FROM financial_metrics WHERE company_id = ? AND metric_name = ? "
        "AND fiscal_year = ? AND fiscal_period = 'FY'",
        (company_id, name, year),
    ).fetchone()
    return row["value"] if row else None


def _calculation_records(conn: sqlite3.Connection, investigation_id: int) -> list[dict]:
    """Structured calculation records for claim validation.

    Metric names are stored as "<TICKER>_<metric>_FY<year>"; the validator
    matches claims on the bare metric and the fiscal year.
    """
    records: list[dict] = []
    for row in conn.execute(
        "SELECT metric_name, calculated_value, unit FROM calculation_records "
        "WHERE investigation_id = ? AND calculated_value IS NOT NULL",
        (investigation_id,),
    ):
        match = re.match(r"^(?P<ticker>[A-Za-z0-9]+)_(?P<metric>.+)_FY(?P<year>\d{4})$", row["metric_name"])
        records.append({
            "metric_name": match.group("metric") if match else row["metric_name"],
            "fiscal_year": int(match.group("year")) if match else None,
            "value": row["calculated_value"],
            "unit": row["unit"],
        })
    return records


def record_standard_calculations(conn: sqlite3.Connection, company_id: int,
                                 investigation_id: int) -> list[float]:
    """Run the deterministic metric suite and store every result."""
    ticker_row = conn.execute("SELECT ticker FROM companies WHERE id = ?", (company_id,)).fetchone()
    ticker = ticker_row["ticker"] if ticker_row else f"C{company_id}"
    years = [row["fiscal_year"] for row in conn.execute(
        "SELECT DISTINCT fiscal_year FROM financial_metrics WHERE company_id = ? "
        "AND metric_name = 'revenue' AND fiscal_period = 'FY' ORDER BY fiscal_year",
        (company_id,),
    )]
    values: list[float] = []
    for year in years:
        revenue = _metric(conn, company_id, "revenue", year)
        results = [
            calculations.gross_margin(_metric(conn, company_id, "gross_profit", year), revenue),
            calculations.operating_margin(_metric(conn, company_id, "operating_income", year), revenue),
            calculations.net_margin(_metric(conn, company_id, "net_income", year), revenue),
        ]
        fcf = calculations.free_cash_flow(
            _metric(conn, company_id, "operating_cash_flow", year),
            calculations.normalize_capex(_metric(conn, company_id, "capex", year)),
        )
        results.append(fcf)
        results.append(calculations.fcf_margin(fcf.value, revenue))
        for result in results:
            if result.value is not None:
                values.append(result.value)
            conn.execute(
                "INSERT INTO calculation_records(investigation_id, metric_name, formula, "
                "input_values, calculated_value, unit, source_references, validation_status) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (investigation_id, f"{ticker}_{result.metric_name}_FY{year}", result.formula,
                 calculations.serialize_inputs(result.inputs), result.value, result.unit,
                 json.dumps({"fiscal_year": year}), result.status),
            )
    if years:
        first, last = years[0], years[-1]
        result = calculations.cagr(_metric(conn, company_id, "revenue", first),
                                   _metric(conn, company_id, "revenue", last), last - first)
        conn.execute(
            "INSERT INTO calculation_records(investigation_id, metric_name, formula, "
            "input_values, calculated_value, unit, source_references, validation_status) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (investigation_id, f"{ticker}_revenue_cagr_FY{first}_FY{last}", result.formula,
             calculations.serialize_inputs(result.inputs), result.value, result.unit,
             json.dumps({"fiscal_years": [first, last]}), result.status),
        )
        if result.value is not None:
            values.append(result.value)
    conn.commit()
    return values


def build_prompt(bundle: ContextBundle, question: str, supplied_periods: list[int],
                 missing_periods: list[int], plan: dict | None = None) -> str:
    coverage = f"Reporting periods supplied: {supplied_periods}."
    if missing_periods:
        coverage += f" MISSING periods (no document supplied): {missing_periods}."
    plan_block = ""
    if plan and plan.get("sub_questions"):
        plan_block = (
            "INVESTIGATION PLAN (answer each sub-question in the report):\n"
            + "\n".join(f"{i}. {item}" for i, item in enumerate(plan["sub_questions"], 1))
            + "\n\n"
        )
    return (
        f"RESEARCH QUESTION:\n{question}\n\n"
        f"CONTEXT COVERAGE:\n{coverage}\n"
        f"Documents supplied: {bundle.document_count}. "
        f"Sources supplied: {len(bundle.sources)}. "
        f"Estimated context tokens: {bundle.estimated_tokens} (budget {bundle.context_budget}).\n\n"
        f"REQUIRED RESPONSE SCHEMA (JSON):\n{SCHEMA_SPEC}\n\n"
        f"{plan_block}"
        "CONTEXT:\n"
        f"{context.render_context(bundle)}\n"
        "END OF CONTEXT.\n\n"
        "Answer the research question from the supplied context, following the schema and rules."
    )


def coerce_response(data: dict, question: str) -> tuple[ResearchResponse, list[str]]:
    """Best-effort validation: fill missing fields and record what was wrong."""
    warnings: list[str] = []
    normalized = {k: v for k, v in data.items() if k in ResearchResponse.model_fields}
    normalized.setdefault("research_question", question)
    for name in ("executive_summary", "financial_analysis", "management_analysis", "conclusion"):
        normalized.setdefault(name, "")
    for name in ("key_findings", "historical_events", "risks", "contradictions", "claims", "limitations"):
        value = normalized.get(name)
        if not isinstance(value, list):
            normalized[name] = []
            if value is not None:
                warnings.append(f"field '{name}' was not a list and was dropped")
    clean_claims = []
    for index, item in enumerate(normalized.get("claims", []), 1):
        if not isinstance(item, dict):
            warnings.append(f"claim #{index} was not an object")
            continue
        item = dict(item)
        item.setdefault("claim_id", f"C{index}")
        item.setdefault("claim_type", "CHECK")
        if item["claim_type"] not in ("FACT", "CALCULATION", "INFERENCE", "CHECK"):
            item["claim_type"] = "CHECK"
        item.setdefault("evidence_ids", [])
        if not isinstance(item.get("evidence_ids"), list):
            item["evidence_ids"] = []
        item.setdefault("text", "")
        clean_claims.append(item)
    normalized["claims"] = clean_claims
    try:
        return ResearchResponse.model_validate(normalized), warnings
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"schema validation incomplete: {exc}")
        minimal = {
            "research_question": question,
            "executive_summary": str(normalized.get("executive_summary") or ""),
            "claims": [],
        }
        return ResearchResponse.model_validate(minimal), warnings


def _candidate_pages_total(conn: sqlite3.Connection, company_ids: list[int]) -> int:
    """Every page the assembler could consider, for the coverage receipt."""
    placeholders = ",".join("?" for _ in company_ids)
    row = conn.execute(
        f"SELECT COUNT(*) FROM document_pages p JOIN documents d ON d.id = p.document_id "
        f"WHERE d.company_id IN ({placeholders}) AND d.document_type IN ('10-K', 'upload')",
        company_ids,
    ).fetchone()
    return int(row[0]) if row else 0


def run_investigation(conn: sqlite3.Connection, investigation_id: int,
                      budget: int | None = None) -> dict:
    """Execute the full pipeline for a pending investigation."""
    investigation = conn.execute(
        "SELECT * FROM investigations WHERE id = ?", (investigation_id,)
    ).fetchone()
    if investigation is None:
        raise ValueError(f"investigation {investigation_id} not found")
    question = investigation["research_question"]
    company_id = investigation["company_id"]
    company_ids = json.loads(investigation["company_ids"]) if investigation["company_ids"] else [company_id]
    conn.execute("UPDATE investigations SET status = 'running', updated_at = datetime('now') "
                 "WHERE id = ?", (investigation_id,))
    conn.commit()

    started = time.time()
    try:
        # P0 route: classify the question, pick a coverage mode, checkpoint it
        route = classify_question(question)
        mode = COVERAGE_BY_ROUTE.get(route, "hybrid")
        step_id, step_payload = _step_start(
            conn, investigation_id, "P0", {"route": route, "coverage_mode": mode})
        _step_finish(conn, step_id, step_payload, "completed",
                     {"route": route, "coverage_mode": mode})

        # 1. context assembly
        assembly_start = time.time()
        bundle = context.assemble_investigation_context(
            conn, company_ids, question, budget, mode=mode)
        assembly_ms = int((time.time() - assembly_start) * 1000)

        missing: list[str] = []
        for cid in company_ids:
            ticker_row = conn.execute("SELECT ticker FROM companies WHERE id = ?", (cid,)).fetchone()
            years = [row["fiscal_year"] for row in conn.execute(
                "SELECT DISTINCT fiscal_year FROM documents WHERE company_id = ? "
                "AND document_type = '10-K' ORDER BY fiscal_year", (cid,))]
            if years:
                gaps = sorted(set(range(min(years), max(years) + 1)) - set(years))
                missing.extend(f"{ticker_row['ticker']}: {y}" for y in gaps)

        # 2. deterministic calculations (per company)
        calc_values: list[float] = []
        for cid in company_ids:
            calc_values.extend(record_standard_calculations(conn, cid, investigation_id))

        # P1 plan (best effort: a failure here never blocks the report)
        plan = plan_investigation(conn, investigation_id, bundle, question, route)

        # P2 report: the big structured call, informed by the plan when there is one
        prompt = build_prompt(bundle, question, bundle.reporting_periods, missing, plan=plan)
        response_start = time.time()
        step_id, step_payload = _step_start(
            conn, investigation_id, "P2", {"route": route, "planned": bool(plan)})
        try:
            parsed, raw, text = savant.structured_call(
                prompt, instructions=SYSTEM_PROMPT, timeout=900,
                max_output_tokens=config.SAVANT_MAX_OUTPUT_TOKENS)
        except savant.SavantError as exc:
            _step_finish(conn, step_id, step_payload, "failed", error=str(exc))
            raw_text = getattr(exc, "raw_text", None)
            if raw_text:
                conn.execute(
                    "INSERT INTO investigation_messages(investigation_id, role, content) "
                    "VALUES (?, 'system', ?)",
                    (investigation_id, "Raw model response (invalid JSON):\n" + raw_text[:20000]))
            _finish_failed(conn, investigation_id, bundle, assembly_ms,
                           int((time.time() - response_start) * 1000), str(exc))
            raise
        response_ms = int((time.time() - response_start) * 1000)
        _step_finish(conn, step_id, step_payload, "completed",
                     {"research_question": parsed.get("research_question"),
                      "claims": len(parsed.get("claims") or [])})

        # 4. schema validation
        response, warnings = coerce_response(parsed, question)
        if bundle.excluded_documents:
            response.limitations.append(
                "Documents not supplied due to context budget: "
                + ", ".join(bundle.excluded_documents)
            )
        for warning in warnings:
            response.limitations.append(f"Response validation: {warning}")

        # 5. evidence validation
        source_map = {source.evidence_id: source for source in bundle.sources}
        claim_objs: list[Claim] = response.claims
        summary = evidence.validate_claims(
            conn, investigation_id, claim_objs, source_map, calc_values,
            calculation_records=_calculation_records(conn, investigation_id))

        # 6. persist
        usage = savant.extract_usage(raw) or {}
        input_tokens = usage.get("input_tokens")
        output_tokens = usage.get("output_tokens")
        token_source = "api" if input_tokens is not None else "estimated"
        if input_tokens is None:
            input_tokens = bundle.estimated_tokens + savant.estimate_tokens(prompt)
        if output_tokens is None:
            output_tokens = savant.estimate_tokens(text)
        sources_meta = {
            "sources": [
                {"evidence_id": s.evidence_id, "kind": s.kind, "document_id": s.document_id,
                 "document_title": s.document_title, "page_number": s.page_number,
                 "fiscal_year": s.fiscal_year, "estimated_tokens": savant.estimate_tokens(s.text)}
                for s in bundle.sources
            ],
            "excluded_documents": bundle.excluded_documents,
            "estimated_context_tokens": bundle.estimated_tokens,
            "context_utilization": round(bundle.estimated_tokens / bundle.context_budget, 4),
            "assembly_ms": assembly_ms,
            "response_ms": response_ms,
            "coverage_receipt": context.coverage_receipt(
                bundle, mode, _candidate_pages_total(conn, company_ids)),
            "evidence_summary": summary,
        }
        conn.execute(
            "INSERT INTO context_runs(investigation_id, model_name, input_tokens, output_tokens, "
            "token_source, context_budget, document_count, reporting_periods, duration_ms, "
            "assembly_ms, response_ms, sources_meta, status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (investigation_id, config.SUBQ_MODEL, input_tokens, output_tokens, token_source,
             bundle.context_budget, bundle.document_count, json.dumps(bundle.reporting_periods),
             assembly_ms + response_ms, assembly_ms, response_ms, json.dumps(sources_meta), "completed"),
        )
        conn.execute(
            "INSERT INTO investigation_messages(investigation_id, role, content, structured_response) "
            "VALUES (?, 'assistant', ?, ?)",
            (investigation_id, response.executive_summary,
             json.dumps(response.model_dump())),
        )
        conn.execute(
            "UPDATE investigations SET status = 'completed', context_tokens = ?, output_tokens = ?, "
            "updated_at = datetime('now') WHERE id = ?",
            (input_tokens, output_tokens, investigation_id),
        )
        conn.commit()
        return {
            "investigation_id": investigation_id,
            "status": "completed",
            "context": {
                "estimated_tokens": bundle.estimated_tokens,
                "budget": bundle.context_budget,
                "document_count": bundle.document_count,
                "reporting_periods": bundle.reporting_periods,
                "excluded_documents": bundle.excluded_documents,
            },
            "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens,
                      "token_source": token_source},
            "timing": {"assembly_ms": assembly_ms, "response_ms": response_ms},
            "evidence_summary": summary,
        }
    except Exception as exc:
        conn.execute(
            "UPDATE investigations SET status = 'failed', error = ?, updated_at = datetime('now') "
            "WHERE id = ?", (str(exc)[:2000], investigation_id))
        conn.commit()
        raise


def _finish_failed(conn: sqlite3.Connection, investigation_id: int, bundle: ContextBundle,
                   assembly_ms: int, response_ms: int, error: str) -> None:
    conn.execute(
        "INSERT INTO context_runs(investigation_id, model_name, context_budget, document_count, "
        "reporting_periods, duration_ms, assembly_ms, response_ms, status, error) "
        "VALUES (?,?,?,?,?,?,?,?, 'failed', ?)",
        (investigation_id, config.SUBQ_MODEL, bundle.context_budget, bundle.document_count,
         json.dumps(bundle.reporting_periods), assembly_ms + response_ms, assembly_ms,
         response_ms, error[:2000]),
    )
    conn.commit()
