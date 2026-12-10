"""Investigation orchestration.

Pipeline (PRD section 4.6):
  question -> context assembly -> SubQ Savant -> deterministic calculations
  -> evidence validation -> structured report stored with claim-level evidence.
"""

from __future__ import annotations

import hashlib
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
13. You may call the supplied tools (lookup_metric, calculate) for exact metric lookups and arithmetic instead of guessing.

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
For broad questions also map each sub-question to the fiscal years it needs, so no year is silently
skipped. Use the supplied context to judge what is actually answerable and never invent figures.
Return ONE JSON object and nothing else:
{"sub_questions": ["..."], "coverage": [{"sub_question": "...", "years": ["FY2013"]}]}"""

PLAN_SCHEMA_SPEC = (
    '{"sub_questions": ["string"], '
    '"coverage": [{"sub_question": "string", "years": ["FYxxxx"]}]}'
)

PLAN_RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "sub_questions": {
            "type": "array",
            "items": {"type": "string"},
            "minItems": 3,
            "maxItems": 6,
        },
        "coverage": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "sub_question": {"type": "string"},
                    "years": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["sub_question", "years"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["sub_questions"],
    "additionalProperties": False,
}

# Reading notes: a small per-company pass cached by (document, digest hash,
# prompt version) in ingestion_jobs so later investigations reuse it.
READING_NOTE_PROMPT_VERSION = "reading-note-v1"

READING_NOTE_SYSTEM_PROMPT = """You are SubQ Savant taking reading notes before a financial investigation.
Summarise the supplied per-company digest: what moved, in which years, what looks surprising,
and which periods or sections deserve a closer read. Never invent figures.
Return ONE JSON object and nothing else: {"notes": "..."}"""

# Repair pass: only failed claims plus the excerpts of the pages they cited.
REPAIR_SYSTEM_PROMPT = """You are SubQ Savant, the repair stage of a FinSight investigation.
You receive ONLY claims that failed validation and excerpts of the sources they cited.
Correct each claim so that it is supported by the supplied excerpts, or retract it by keeping
the claim_id and marking it CHECK with no evidence. Never invent figures or source ids.
Return ONE JSON object and nothing else: {"claims": [...]}"""

REPAIR_SCHEMA_SPEC = (
    '{"claims": [{"claim_id": "C1", "text": "string", '
    '"claim_type": "FACT|CALCULATION|INFERENCE|CHECK", "evidence_ids": ["S#"]}]}'
)

REPAIR_RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "claims": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "claim_id": {"type": "string"},
                    "text": {"type": "string"},
                    "claim_type": {
                        "type": "string",
                        "enum": ["FACT", "CALCULATION", "INFERENCE", "CHECK"],
                    },
                    "evidence_ids": {"type": "array", "items": {"type": "string"}},
                    "entity": {"type": "string"},
                    "period": {"type": "string"},
                    "metric": {"type": "string"},
                    "value": {"type": "number"},
                    "unit": {"type": "string"},
                    "supporting_quote": {"type": "string"},
                    "confidence": {"type": "number"},
                },
                "required": ["claim_id", "text", "claim_type", "evidence_ids"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["claims"],
    "additionalProperties": False,
}


def classify_question(question: str) -> str:
    """P0 route: heuristic question classification into ROUTE_TYPES."""
    for route, pattern in _ROUTE_PATTERNS:
        if pattern.search(question):
            return route
    return "trend"


def _mentions_multiple_years(question: str) -> bool:
    years = re.findall(r"(?:19|20)\d{2}", question)
    return len(set(years)) >= 2


def _needs_coverage(question: str, route: str) -> bool:
    """Broad questions must produce a sub-question x year coverage matrix."""
    return route == "causal" or _mentions_multiple_years(question)


def _coverage_years(values) -> list[int]:
    """Fiscal years from strings such as 'FY2013', '2013' or 'FY2013-FY2015'."""
    years: set[int] = set()
    if not isinstance(values, list):
        return []
    for value in values:
        text = str(value)
        found = [int(year) for year in re.findall(r"(?:19|20)\d{2}", text)]
        if len(found) >= 2 and re.search(r"[-\u2013]", text):
            years.update(range(min(found), max(found) + 1))
        else:
            years.update(found)
    return sorted(years)


def _parse_coverage(raw) -> list[dict]:
    coverage: list[dict] = []
    if not isinstance(raw, list):
        return coverage
    for item in raw:
        if not isinstance(item, dict):
            continue
        years = _coverage_years(item.get("years"))
        if not years:
            continue
        coverage.append({
            "sub_question": str(item.get("sub_question") or "").strip(),
            "years": years,
        })
    return coverage


def _matrix_years(plan: dict | None) -> list[int]:
    years: set[int] = set()
    if not plan:
        return []
    for item in plan.get("coverage") or []:
        if isinstance(item, dict):
            years.update(_coverage_years(item.get("years")))
    return sorted(years)


def coverage_limitations(plan: dict | None, bundle: ContextBundle,
                         company_labels: list[str]) -> list[str]:
    """Limitations for (year, company) cells the plan needs but context lacks."""
    supplied = set(bundle.reporting_periods)
    missing = [year for year in _matrix_years(plan) if year not in supplied]
    labels = [label for label in company_labels if label] or ["company"]
    entries: list[str] = []
    for year in missing:
        if len(labels) == 1:
            entries.append(f"Coverage: no evidence supplied for FY{year}")
        else:
            for label in labels:
                entries.append(f"Coverage: no evidence supplied for FY{year} ({label})")
    return entries


def _company_labels(conn: sqlite3.Connection, company_ids: list[int]) -> list[str]:
    labels: list[str] = []
    for company_id in company_ids:
        row = conn.execute("SELECT ticker FROM companies WHERE id = ?",
                           (company_id,)).fetchone()
        labels.append(row["ticker"] if row else f"C{company_id}")
    return labels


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


def build_plan_prompt(bundle: ContextBundle, question: str, route: str,
                      reading_notes: str | None = None) -> str:
    if _needs_coverage(question, route):
        coverage_instruction = (
            "COVERAGE MATRIX REQUIRED: for every sub-question also list the fiscal years it "
            "needs, so no year can be silently skipped.\n"
        )
    else:
        coverage_instruction = (
            "Coverage matrix: optional; include it only when the question spans several years.\n"
        )
    notes_block = f"READING NOTES:\n{reading_notes}\n\n" if reading_notes else ""
    return (
        f"RESEARCH QUESTION:\n{question}\n\n"
        f"ROUTED QUESTION TYPE: {route}\n\n"
        f"CONTEXT COVERAGE:\nReporting periods supplied: {bundle.reporting_periods}.\n"
        f"Documents supplied: {bundle.document_count}. "
        f"Sources supplied: {len(bundle.sources)}.\n\n"
        f"{notes_block}"
        f"REQUIRED RESPONSE SCHEMA (JSON):\n{PLAN_SCHEMA_SPEC}\n\n"
        f"{coverage_instruction}\n"
        "CONTEXT:\n"
        f"{context.render_context(bundle)}\n"
        "END OF CONTEXT.\n\n"
        "Decompose the research question into 3-6 sub-questions. Return ONE JSON object."
    )


def plan_investigation(conn: sqlite3.Connection, investigation_id: int, bundle: ContextBundle,
                       question: str, route: str,
                       reading_notes: str | None = None) -> dict | None:
    """P1 plan pass. Best effort: any failure returns None and never raises."""
    step_id, payload = _step_start(conn, investigation_id, "P1", {"route": route})
    try:
        parsed, raw, _text = savant.structured_call(
            build_plan_prompt(bundle, question, route, reading_notes),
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
        if _needs_coverage(question, route):
            plan["coverage"] = _parse_coverage(parsed.get("coverage"))
        response_id = raw.get("id") if isinstance(raw, dict) else None
        if response_id:
            plan["response_id"] = response_id  # lets the report pass chain onto the plan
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


# Tools offered to the report pass: real DB lookups and deterministic
# arithmetic, so the model never has to invent a figure or do mental maths.
INVESTIGATION_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "lookup_metric",
            "description": "Look up one reported annual financial metric for a company "
                           "ticker and fiscal year from the database.",
            "parameters": {
                "type": "object",
                "properties": {
                    "company": {"type": "string", "description": "Company ticker, e.g. NVDA"},
                    "metric": {"type": "string", "description": "Metric name, e.g. revenue"},
                    "fiscal_year": {"type": "integer", "description": "Fiscal year, e.g. 2024"},
                },
                "required": ["company", "metric", "fiscal_year"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "calculate",
            "description": "Run deterministic arithmetic: margin = value_a / value_b, "
                           "growth = (value_a - value_b) / |value_b|, fcf = value_a - value_b.",
            "parameters": {
                "type": "object",
                "properties": {
                    "metric": {"type": "string", "enum": ["margin", "growth", "fcf"]},
                    "value_a": {"type": "number"},
                    "value_b": {"type": "number"},
                },
                "required": ["metric", "value_a", "value_b"],
                "additionalProperties": False,
            },
        },
    },
]


def lookup_metric(conn: sqlite3.Connection, company: str, metric: str,
                  fiscal_year: int) -> dict:
    """Tool: one reported annual metric, with its page and document."""
    row = conn.execute(
        "SELECT id FROM companies WHERE UPPER(ticker) = UPPER(?)", (str(company),)
    ).fetchone()
    if row is None:
        return {"error": f"unknown company '{company}'"}
    metric_row = conn.execute(
        "SELECT value, unit, source_page, document_id FROM financial_metrics "
        "WHERE company_id = ? AND metric_name = ? AND fiscal_year = ? "
        "AND fiscal_period = 'FY' ORDER BY id LIMIT 1",
        (row["id"], str(metric), int(fiscal_year)),
    ).fetchone()
    if metric_row is None:
        return {"error": f"no {metric} metric for {company} FY{fiscal_year}"}
    return {"value": metric_row["value"], "unit": metric_row["unit"],
            "source_page": metric_row["source_page"],
            "document_id": metric_row["document_id"]}


def calculate(metric: str, value_a: float, value_b: float) -> dict:
    """Tool: deterministic arithmetic delegated to calculations.py."""
    formula = str(metric or "").lower()
    if formula == "margin":
        result = calculations.margin(value_a, value_b)
    elif formula == "growth":
        result = calculations.growth(value_a, value_b)
    elif formula == "fcf":
        result = calculations.free_cash_flow(value_a, value_b)
    else:
        return {"error": f"unsupported formula '{metric}' (supported: margin, growth, fcf)"}
    return {"metric": result.metric_name, "formula": result.formula,
            "value": result.value, "unit": result.unit,
            "status": result.status, "note": result.note}


def tool_implementations(conn: sqlite3.Connection) -> dict:
    """Tool name -> callable, bound to the open connection."""
    return {
        "lookup_metric": lambda company, metric, fiscal_year: lookup_metric(
            conn, company, metric, fiscal_year),
        "calculate": calculate,
    }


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


def _company_digest(conn: sqlite3.Connection, company_id: int) -> str | None:
    """Metric + event digest for one company, or None when there is nothing to read."""
    company = conn.execute("SELECT * FROM companies WHERE id = ?", (company_id,)).fetchone()
    if company is None:
        return None
    metric_count = conn.execute(
        "SELECT COUNT(*) FROM financial_metrics WHERE company_id = ?", (company_id,)
    ).fetchone()[0]
    event_count = conn.execute(
        "SELECT COUNT(*) FROM financial_events WHERE company_id = ?", (company_id,)
    ).fetchone()[0]
    if not metric_count and not event_count:
        return None
    return ("\n".join(context._metric_digest_one(conn, company)) + "\n"
            + context._event_digest(conn, [company]))


def _notes_cache_key(conn: sqlite3.Connection, company_id: int,
                     digest: str) -> tuple[int, str]:
    """(document anchor, content hash) for the reading-note cache."""
    row = conn.execute(
        "SELECT id FROM documents WHERE company_id = ? "
        "ORDER BY fiscal_year DESC, id DESC LIMIT 1", (company_id,)
    ).fetchone()
    document_id = int(row["id"]) if row else 0
    content_hash = hashlib.sha256(digest.encode("utf-8")).hexdigest()[:32]
    return document_id, content_hash


def _cached_notes(conn: sqlite3.Connection, document_id: int, content_hash: str,
                  prompt_version: str, notes: str | None = None) -> str | None:
    """Read (``notes=None``) or write a reading-note cache row.

    Rows live in the existing ingestion_jobs table with job_type='reading_note'
    and payload {document_id, content_hash, prompt_version}; the notes are the
    result JSON {notes}. No schema change.
    """
    wanted = {"document_id": document_id, "content_hash": content_hash,
              "prompt_version": prompt_version}
    match = None
    for row in conn.execute(
            "SELECT id, payload, result FROM ingestion_jobs "
            "WHERE job_type = 'reading_note' ORDER BY id DESC"):
        try:
            payload = json.loads(row["payload"] or "{}")
        except (TypeError, json.JSONDecodeError):
            continue
        if all(payload.get(key) == value for key, value in wanted.items()):
            match = row
            break
    if notes is None:
        if match is None or not match["result"]:
            return None
        try:
            return (json.loads(match["result"]) or {}).get("notes")
        except (TypeError, json.JSONDecodeError):
            return None
    result = json.dumps({"notes": notes})
    if match is not None:
        conn.execute(
            "UPDATE ingestion_jobs SET status = 'completed', result = ?, "
            "updated_at = datetime('now') WHERE id = ?", (result, match["id"]))
    else:
        conn.execute(
            "INSERT INTO ingestion_jobs(job_type, status, payload, result) "
            "VALUES ('reading_note', 'completed', ?, ?)",
            (json.dumps(wanted, sort_keys=True), result))
    conn.commit()
    return notes


def _reading_notes(conn: sqlite3.Connection, company_ids: list[int]) -> str:
    """Best-effort per-company reading notes, reused from the cache when present."""
    parts: list[str] = []
    for company_id in company_ids:
        try:
            digest = _company_digest(conn, company_id)
            if not digest:
                continue
            row = conn.execute("SELECT ticker FROM companies WHERE id = ?",
                               (company_id,)).fetchone()
            label = row["ticker"] if row else f"C{company_id}"
            document_id, content_hash = _notes_cache_key(conn, company_id, digest)
            notes = _cached_notes(conn, document_id, content_hash,
                                  READING_NOTE_PROMPT_VERSION)
            if not notes:
                parsed, _raw, _text = savant.structured_call(
                    f"READING NOTES for {label}. Take compact notes on this digest.\n\n"
                    f"{digest[:8000]}\n\n"
                    "Return ONE JSON object: {\"notes\": \"...\"}",
                    instructions=READING_NOTE_SYSTEM_PROMPT,
                    timeout=300,
                    max_output_tokens=1500,
                )
                notes = str(parsed.get("notes") or "").strip()
                if not notes:
                    continue
                _cached_notes(conn, document_id, content_hash,
                              READING_NOTE_PROMPT_VERSION, notes=notes)
            parts.append(f"[{label}] {notes}")
        except Exception:  # noqa: BLE001 - reading notes are optional by design
            continue
    return "\n".join(parts)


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


def _failed_claim_ids(conn: sqlite3.Connection, investigation_id: int,
                      claims: list[Claim]) -> list[str]:
    """Claim ids whose validation status is unverifiable/unsupported/contradictory."""
    claim_ids = [claim.claim_id for claim in claims]
    if not claim_ids:
        return []
    placeholders = ",".join("?" for _ in claim_ids)
    rows = conn.execute(
        f"SELECT DISTINCT claim_id FROM evidence_references WHERE investigation_id = ? "
        f"AND validation_status IN ('unverifiable', 'unsupported', 'contradictory') "
        f"AND claim_id IN ({placeholders})",
        (investigation_id, *claim_ids),
    ).fetchall()
    failed = {row["claim_id"] for row in rows}
    return [claim_id for claim_id in claim_ids if claim_id in failed]


def _repair_claims(claims: list[Claim], failed_ids: list[str],
                   source_map: dict) -> list[Claim]:
    """Ask Savant to correct only the failed claims, with their cited excerpts."""
    failed = [claim for claim in claims if claim.claim_id in failed_ids]
    if not failed:
        return []
    claim_lines = [json.dumps(claim.model_dump(), ensure_ascii=False) for claim in failed]
    excerpt_blocks: list[str] = []
    seen: set[str] = set()
    for claim in failed:
        for evidence_id in claim.evidence_ids:
            if evidence_id in seen:
                continue
            seen.add(evidence_id)
            source = source_map.get(evidence_id)
            if source is None:
                excerpt_blocks.append(f"[{evidence_id}] (source not supplied)")
                continue
            location = source.document_title or source.kind
            page = f" p.{source.page_number}" if source.page_number else ""
            excerpt_blocks.append(f"[{evidence_id}] {location}{page}\n{source.text[:1500]}")
    prompt = (
        "REPAIR ONLY THE CLAIMS BELOW. Each claim failed validation.\n"
        "Use only the cited source excerpts. If a claim cannot be supported, retract it "
        "(claim_type CHECK, evidence_ids []). Keep the claim_id unchanged.\n\n"
        "CLAIMS TO REPAIR (JSON):\n" + "\n".join(claim_lines) + "\n\n"
        "CITED SOURCE EXCERPTS (max 1500 chars each):\n" + "\n\n".join(excerpt_blocks) + "\n\n"
        f"REQUIRED RESPONSE SCHEMA (JSON):\n{REPAIR_SCHEMA_SPEC}\n\n"
        "Return ONE JSON object: {\"claims\": [...]}"
    )
    parsed, _raw, _text = savant.structured_call(
        prompt,
        instructions=REPAIR_SYSTEM_PROMPT,
        timeout=600,
        max_output_tokens=2000,
        response_schema=REPAIR_RESPONSE_SCHEMA,
        schema_name="claim_repair",
    )
    items = parsed.get("claims")
    if not isinstance(items, list):
        raise ValueError("repair response did not contain a claims list")
    repaired: list[Claim] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        data = dict(item)
        if data.get("claim_id") not in failed_ids:
            continue
        data.setdefault("text", "")
        data.setdefault("claim_type", "CHECK")
        if data["claim_type"] not in ("FACT", "CALCULATION", "INFERENCE", "CHECK"):
            data["claim_type"] = "CHECK"
        if not isinstance(data.get("evidence_ids"), list):
            data["evidence_ids"] = []
        try:
            repaired.append(Claim.model_validate(data))
        except Exception:  # noqa: BLE001 - skip malformed repaired claims
            continue
    return repaired


def _merge_repair_summary(summary: dict, old_statuses: dict[str, str],
                          repair_summary: dict, claim_count: int) -> dict:
    """Fold the re-validation of repaired claims into the original summary."""
    merged = dict(summary)
    merged["unsupported_claims"] = list(merged.get("unsupported_claims") or [])
    statuses = ("verified", "unverifiable", "unsupported", "contradictory")
    for claim_id, status in old_statuses.items():
        if status in statuses:
            merged[status] = max(0, merged.get(status, 0) - 1)
        if status == "unsupported" and claim_id in merged["unsupported_claims"]:
            merged["unsupported_claims"].remove(claim_id)
    for status in statuses:
        merged[status] = merged.get(status, 0) + repair_summary.get(status, 0)
    merged["unsupported_claims"].extend(repair_summary.get("unsupported_claims") or [])
    merged["claims"] = claim_count
    return merged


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

        # P1 plan (best effort: a failure here never blocks the report).
        # Reading notes are generated (or reused from cache) before planning.
        reading_notes = _reading_notes(conn, company_ids)
        plan = plan_investigation(conn, investigation_id, bundle, question, route,
                                  reading_notes=reading_notes)

        # P2 report: the big structured call, informed by the plan when there is one
        prompt = build_prompt(bundle, question, bundle.reporting_periods, missing, plan=plan)
        response_start = time.time()
        step_id, step_payload = _step_start(
            conn, investigation_id, "P2", {"route": route, "planned": bool(plan)})
        try:
            parsed, raw, text = savant.structured_call(
                prompt, instructions=SYSTEM_PROMPT, timeout=900,
                max_output_tokens=config.SAVANT_MAX_OUTPUT_TOKENS,
                tools=INVESTIGATION_TOOLS,
                tool_impls=tool_implementations(conn),
                previous_response_id=(plan or {}).get("response_id"))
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
        for limitation in coverage_limitations(
                plan, bundle, _company_labels(conn, company_ids)):
            response.limitations.append(limitation)

        # 5. evidence validation
        source_map = {source.evidence_id: source for source in bundle.sources}
        claim_objs: list[Claim] = response.claims
        summary = evidence.validate_claims(
            conn, investigation_id, claim_objs, source_map, calc_values,
            calculation_records=_calculation_records(conn, investigation_id))

        # 5b. repair pass: only the failed claims, small prompt, never blocks
        failed_ids = _failed_claim_ids(conn, investigation_id, claim_objs)
        if failed_ids:
            step_id, step_payload = _step_start(
                conn, investigation_id, "P5",
                {"phase": "repair", "candidates": len(failed_ids)})
            if len(failed_ids) > 12:
                response.limitations.append(
                    f"Repair skipped: {len(failed_ids)} failing claims exceed the 12-claim cap.")
                _step_finish(conn, step_id, step_payload, "completed",
                             {"repaired": 0, "skipped": "more than 12 failing claims"})
            else:
                original_claims = list(response.claims)
                try:
                    repaired = _repair_claims(
                        list(response.claims), failed_ids, source_map)
                    original_ids = {claim.claim_id for claim in original_claims}
                    repaired = [claim for claim in repaired
                                if claim.claim_id in original_ids]
                    if not repaired:
                        response.limitations.append(
                            "Repair pass returned no usable corrected claims; "
                            "original claims kept.")
                        _step_finish(conn, step_id, step_payload, "completed",
                                     {"repaired": 0})
                    else:
                        repaired_ids = [claim.claim_id for claim in repaired]
                        placeholders = ",".join("?" for _ in repaired_ids)
                        old_statuses = {
                            row["claim_id"]: row["validation_status"]
                            for row in conn.execute(
                                f"SELECT claim_id, validation_status FROM evidence_references "
                                f"WHERE investigation_id = ? AND claim_id IN ({placeholders})",
                                (investigation_id, *repaired_ids))
                        }
                        conn.execute(
                            f"DELETE FROM evidence_references WHERE investigation_id = ? "
                            f"AND claim_id IN ({placeholders})",
                            (investigation_id, *repaired_ids))
                        conn.commit()
                        by_id = {claim.claim_id: claim for claim in repaired}
                        response.claims = [by_id.get(claim.claim_id, claim)
                                           for claim in response.claims]
                        repair_summary = evidence.validate_claims(
                            conn, investigation_id, repaired, source_map, calc_values,
                            calculation_records=_calculation_records(conn, investigation_id))
                        summary = _merge_repair_summary(
                            summary, old_statuses, repair_summary, len(response.claims))
                        _step_finish(
                            conn, step_id, step_payload, "completed",
                            {"repaired": len(repaired),
                             "summary": {key: repair_summary[key] for key in (
                                 "verified", "unverifiable", "unsupported",
                                 "contradictory")}})
                except Exception as exc:  # noqa: BLE001 - repair never blocks the report
                    response.claims = original_claims
                    response.limitations.append(f"Repair pass failed: {exc}")
                    _step_finish(conn, step_id, step_payload, "failed", error=str(exc))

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
            "section_summary": context.section_summary(bundle),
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
