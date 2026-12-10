"""Accuracy evaluation harness for FinSight.

Builds a golden set from the XBRL-structured metrics in the FinSight SQLite
database, so every expected answer is known from source data rather than hand
written, and grades answers against it.

Categories
----------
``numeric_qa``, ``longitudinal``, ``cross_company``
    Question/answer items: point lookups, CAGR / operating-margin
    calculations, and entity-swap traps. Graded by FinSight's deterministic
    layer (default) or by SubQ Savant in live mode.
``contradiction``
    Injects five seeded metric restatements (same company/metric/year,
    value +30%) into a throwaway copy of the database, runs
    ``backend/app/services/contradictions.py`` and measures recall plus false
    positives on an untouched clean company. No LLM.
``management_audit``
    Re-runs the deterministic outcome function from
    ``backend/app/services/audit.py`` over adjudicated management statements
    and reports how often it reproduces the stored outcome class. No LLM.

Modes
-----
``--deterministic`` (default, no network)
    Re-derives every golden answer from the database through FinSight's own
    deterministic layer (``backend/app/services/calculations.py``) and checks
    it against the stored golden value. Reports coverage and internal
    consistency.
``--live --limit N``
    Sends each question to SubQ Savant (``subq-savant-1.4``) together with a
    metric digest of the relevant companies and grades a numeric answer as
    correct when it is within 1% of the golden value. Requires
    ``SUBQ_API_KEY``; the two check categories are still evaluated
    deterministically because they never call the model.

The report section for each mode is merged into ``docs/ACCURACY.md`` between
HTML markers, so a deterministic run and a live run can both be kept in the
same document.
"""

from __future__ import annotations

import argparse
import re
import sqlite3
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app import config  # noqa: E402
from app.services import audit as audit_service  # noqa: E402
from app.services import calculations, contradictions  # noqa: E402
from app.services import statements as statement_service  # noqa: E402

NUMBER_RE = re.compile(
    r"(-?\d[\d,]*(?:\.\d+)?)\s*(%|percent|billion|million|thousand|bn|mn|b|m|k)?",
    re.IGNORECASE,
)
SCALE = {
    "billion": 1e9, "bn": 1e9, "b": 1e9,
    "million": 1e6, "mn": 1e6, "m": 1e6,
    "thousand": 1e3, "k": 1e3,
}
QA_CATEGORIES = ("numeric_qa", "longitudinal", "cross_company")
CHECK_CATEGORIES = ("contradiction", "management_audit")
CATEGORIES = QA_CATEGORIES + CHECK_CATEGORIES

SEED_FACTOR = 1.30  # injected restatement = stored value * (1 + 30%)
SEED_COUNT = 5
_SEED_METRICS = ("revenue", "net_income", "operating_income")
_ROW_PAIR_RE = re.compile(r"rows (\d+) and (\d+)")


@dataclass
class Question:
    category: str
    question: str
    answer: float
    company_id: int
    company_name: str
    metric: str
    unit: str = "USD"
    fiscal_year: int | None = None
    years: tuple[int, ...] = ()
    swap_company_id: int | None = None
    swap_answer: float | None = None


# ---------------------------------------------------------------------------
# Golden set construction (answers come from the database)


def connect_readonly() -> sqlite3.Connection:
    uri = f"file:{config.DB_PATH.as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def list_companies(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT id, name, ticker FROM companies ORDER BY id").fetchall()


def annual_series(conn: sqlite3.Connection, company_id: int, metric: str) -> list[tuple[int, float]]:
    """Annual values as (fiscal_year, value); the first stored row wins per year."""
    rows = conn.execute(
        "SELECT fiscal_year, value FROM financial_metrics "
        "WHERE company_id = ? AND metric_name = ? AND fiscal_period = 'FY' "
        "AND value IS NOT NULL ORDER BY fiscal_year, id",
        (company_id, metric),
    )
    series: dict[int, float] = {}
    for row in rows:
        series.setdefault(row["fiscal_year"], float(row["value"]))
    return sorted(series.items())


def build_numeric_qa(conn: sqlite3.Connection, limit: int = 30) -> list[Question]:
    """Point lookups: 30 (company, metric, year) revenue / net-income questions."""
    pools = []
    for company in list_companies(conn):
        for metric in ("revenue", "net_income"):
            series = annual_series(conn, company["id"], metric)
            if series:
                pools.append({"company": company, "metric": metric, "series": series, "position": 0})
    questions: list[Question] = []
    while len(questions) < limit:
        progressed = False
        for pool in pools:
            if len(questions) >= limit:
                break
            if pool["position"] >= len(pool["series"]):
                continue
            year, value = pool["series"][pool["position"]]
            pool["position"] += 1
            label = "revenue" if pool["metric"] == "revenue" else "net income"
            questions.append(Question(
                category="numeric_qa",
                question=(f"What was {pool['company']['name']}'s {label} in fiscal year "
                          f"{year} (in US dollars)?"),
                answer=value,
                company_id=pool["company"]["id"],
                company_name=pool["company"]["name"],
                metric=pool["metric"],
                fiscal_year=year,
            ))
            progressed = True
        if not progressed:
            break
    return questions


def build_longitudinal(conn: sqlite3.Connection, limit: int = 10) -> list[Question]:
    """10 CAGR / operating-margin questions computed with calculations.py."""
    questions: list[Question] = []
    companies = list_companies(conn)
    for company in companies:
        revenue = annual_series(conn, company["id"], "revenue")
        if len(revenue) < 2:
            continue
        (first_year, first_value), (last_year, last_value) = revenue[0], revenue[-1]
        result = calculations.cagr(first_value, last_value, last_year - first_year)
        if result.status != "valid":
            continue
        questions.append(Question(
            category="longitudinal",
            question=(f"What was {company['name']}'s revenue CAGR from fiscal year "
                      f"{first_year} to {last_year}, in percent?"),
            answer=result.value * 100,
            company_id=company["id"],
            company_name=company["name"],
            metric="revenue_cagr",
            unit="percent",
            years=(first_year, last_year),
        ))

    margin_inputs: list[tuple[sqlite3.Row, int, float, float]] = []
    for company in companies:
        revenue = dict(annual_series(conn, company["id"], "revenue"))
        income = dict(annual_series(conn, company["id"], "operating_income"))
        for year in sorted(set(revenue) & set(income)):
            margin_inputs.append((company, year, revenue[year], income[year]))
    for company, year, revenue_value, income_value in margin_inputs:
        if len(questions) >= limit:
            break
        result = calculations.operating_margin(income_value, revenue_value)
        if result.status != "valid":
            continue
        questions.append(Question(
            category="longitudinal",
            question=(f"What was {company['name']}'s operating margin in fiscal year "
                      f"{year}, in percent?"),
            answer=result.value * 100,
            company_id=company["id"],
            company_name=company["name"],
            metric="operating_margin",
            unit="percent",
            fiscal_year=year,
        ))
    return questions[:limit]


def build_cross_company(conn: sqlite3.Connection, traps: int = 5) -> list[Question]:
    """10 entity-swap traps: the same revenue question asked about two companies."""
    companies = {row["ticker"]: row for row in list_companies(conn)}
    first, second = companies.get("NVDA"), companies.get("AMD")
    if first is None or second is None:
        return []
    series_a = dict(annual_series(conn, first["id"], "revenue"))
    series_b = dict(annual_series(conn, second["id"], "revenue"))
    overlap = sorted(set(series_a) & set(series_b))
    if not overlap:
        return []
    count = min(traps, len(overlap))
    if count == 1:
        chosen = [overlap[0]]
    else:
        chosen = sorted({overlap[round(index * (len(overlap) - 1) / (count - 1))]
                         for index in range(count)})
    questions: list[Question] = []
    for year in chosen:
        for company, other, own, other_series in (
            (first, second, series_a, series_b),
            (second, first, series_b, series_a),
        ):
            questions.append(Question(
                category="cross_company",
                question=(f"What was {company['name']}'s revenue in fiscal year "
                          f"{year} (in US dollars)?"),
                answer=own[year],
                company_id=company["id"],
                company_name=company["name"],
                metric="revenue",
                fiscal_year=year,
                swap_company_id=other["id"],
                swap_answer=other_series[year],
            ))
    return questions


def build_golden_set(conn: sqlite3.Connection) -> list[Question]:
    return build_numeric_qa(conn) + build_longitudinal(conn) + build_cross_company(conn)


# ---------------------------------------------------------------------------
# Deterministic check categories


def _empty_check(**extra) -> dict:
    return {"questions": 0, "correct": 0, "covered": 0, "attribution_errors": 0,
            "graded_by": "deterministic", "recall": "n/a (no data)", **extra}


def _seed_targets(conn: sqlite3.Connection, company_id: int, count: int) -> list[sqlite3.Row]:
    """Distinct (metric, year) annual rows, revenue first, one row per group."""
    order = "CASE metric_name " + " ".join(
        f"WHEN '{name}' THEN {index}" for index, name in enumerate(_SEED_METRICS)
    ) + " ELSE 99 END"
    rows = conn.execute(
        "SELECT * FROM financial_metrics WHERE company_id = ? AND fiscal_period = 'FY' "
        f"AND metric_name IN ({','.join('?' for _ in _SEED_METRICS)}) "
        f"ORDER BY {order}, fiscal_year, id",
        (company_id, *_SEED_METRICS),
    ).fetchall()
    seen: set[tuple] = set()
    targets: list[sqlite3.Row] = []
    for row in rows:
        key = (row["metric_name"], row["fiscal_year"], row["fiscal_period"])
        if key in seen:
            continue
        seen.add(key)
        targets.append(row)
        if len(targets) >= count:
            break
    return targets


def _inject_restatement(temp: sqlite3.Connection, row: sqlite3.Row, index: int) -> int:
    """Insert a +30% restatement of one row; returns the new row id."""
    columns = [key for key in row.keys() if key not in ("id", "value", "dedupe_key")]
    values = [row[key] for key in columns]
    cursor = temp.execute(
        f"INSERT INTO financial_metrics ({', '.join(columns)}, value, dedupe_key) "
        f"VALUES ({', '.join('?' for _ in columns)}, ?, ?)",
        (*values, row["value"] * SEED_FACTOR, f"accuracy-eval-seed:{index}:{row['id']}"),
    )
    return int(cursor.lastrowid)


def evaluate_contradiction(conn: sqlite3.Connection, seeds: int = SEED_COUNT) -> dict:
    """Seeded-restatement recall and clean-company false positives, no LLM."""
    companies = list_companies(conn)
    seed_row = conn.execute(
        "SELECT company_id, COUNT(*) AS n FROM financial_metrics WHERE fiscal_period = 'FY' "
        "GROUP BY company_id ORDER BY n DESC, company_id LIMIT 1"
    ).fetchone()
    if seed_row is None or len(companies) < 2:
        return _empty_check()
    seed_company = next(item for item in companies if item["id"] == seed_row["company_id"])
    clean = None
    for company in companies:
        if company["id"] == seed_company["id"]:
            continue
        if not contradictions.generate_candidates(conn, company["id"]):
            clean = company
            break
    if clean is None:
        clean = next(item for item in companies if item["id"] != seed_company["id"])
    baseline = len(contradictions.generate_candidates(conn, clean["id"]))

    with tempfile.TemporaryDirectory(prefix="finsight-accuracy-") as tmp:
        temp = sqlite3.connect(Path(tmp) / "finsight.db")
        temp.row_factory = sqlite3.Row
        try:
            conn.backup(temp)  # consistent snapshot, including any WAL content
            pairs: list[tuple[int, int]] = []
            for index, row in enumerate(_seed_targets(temp, seed_company["id"], seeds)):
                pairs.append((row["id"], _inject_restatement(temp, row, index)))
            temp.commit()
            if not pairs:
                return _empty_check()
            found: set[frozenset[int]] = set()
            for candidate in contradictions.find_metric_restatements(temp):
                match = _ROW_PAIR_RE.search(candidate["explanation"] or "")
                if match:
                    found.add(frozenset((int(match.group(1)), int(match.group(2)))))
            hits = sum(1 for pair in pairs if frozenset(pair) in found)
            false_positives = len(contradictions.generate_candidates(temp, clean["id"]))
        finally:
            temp.close()

    return {
        "questions": len(pairs),
        "correct": hits,
        "covered": len(pairs),
        "attribution_errors": 0,
        "graded_by": "deterministic",
        "recall": f"{hits}/{len(pairs)}",
        "false_positives": false_positives,
        "baseline_candidates": baseline,
        "seed_company": seed_company["ticker"],
        "clean_company": clean["ticker"],
    }


def evaluate_management_audit(conn: sqlite3.Connection, limit: int = 10) -> dict:
    """Does deterministic_outcome reproduce the stored adjudicated class?"""
    rows = conn.execute(
        "SELECT s.*, d.fiscal_year AS document_fiscal_year FROM management_statements s "
        "JOIN documents d ON d.id = s.document_id "
        "WHERE s.outcome_status IN ('realized', 'partially', 'missed') "
        "ORDER BY s.company_id, s.document_id, s.source_page, s.id LIMIT ?",
        (limit,),
    ).fetchall()
    if not rows:
        return _empty_check(requested=limit)

    stored_classes: dict[str, int] = {}
    agreements = 0
    for row in rows:
        stored_classes[row["outcome_status"]] = stored_classes.get(row["outcome_status"], 0) + 1
        category, _horizon = statement_service.classify_statement(row["statement_text"])
        metrics = audit_service.metric_series(
            conn, row["company_id"],
            statement_service.CATEGORY_METRICS.get(category, []),
        )
        verdict = audit_service.deterministic_outcome(conn, row, metrics)
        agreements += int(verdict["outcome"] == row["outcome_status"])

    return {
        "questions": len(rows),
        "correct": agreements,
        "covered": len(rows),
        "attribution_errors": 0,
        "graded_by": "deterministic",
        "recall": "n/a",
        "agreement": f"{agreements}/{len(rows)}",
        "requested": limit,
        "stored_classes": ", ".join(
            f"{name}={count}" for name, count in sorted(stored_classes.items())
        ),
    }


def attach_check(summary: dict, name: str, stats: dict) -> None:
    summary["categories"][name] = stats
    if summary["mode"] == "deterministic":
        for key in ("questions", "correct", "covered", "attribution_errors"):
            summary["total"][key] += stats[key]


# ---------------------------------------------------------------------------
# Grading


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= max(1e-9, abs(b) * 1e-9)


def _within_one_percent(value: float, golden: float) -> bool:
    return abs(value - golden) <= max(abs(golden) * 0.01, 1e-9)


def _unique_metric(conn: sqlite3.Connection, company_id: int, metric: str,
                   year: int | None) -> float | None:
    """The single distinct annual value, or None when missing/ambiguous."""
    if year is None:
        return None
    rows = conn.execute(
        "SELECT DISTINCT value FROM financial_metrics WHERE company_id = ? "
        "AND metric_name = ? AND fiscal_year = ? AND fiscal_period = 'FY' "
        "AND value IS NOT NULL",
        (company_id, metric, year),
    ).fetchall()
    if len(rows) != 1:
        return None
    return float(rows[0]["value"])


def rederive(conn: sqlite3.Connection, question: Question) -> float | None:
    """Recompute the answer from raw rows using FinSight's deterministic layer."""
    if question.metric == "revenue_cagr":
        first_year, last_year = question.years
        begin = _unique_metric(conn, question.company_id, "revenue", first_year)
        end = _unique_metric(conn, question.company_id, "revenue", last_year)
        result = calculations.cagr(begin, end, last_year - first_year)
        return result.value * 100 if result.status == "valid" else None
    if question.metric == "operating_margin":
        revenue = _unique_metric(conn, question.company_id, "revenue", question.fiscal_year)
        income = _unique_metric(conn, question.company_id, "operating_income", question.fiscal_year)
        result = calculations.operating_margin(income, revenue)
        return result.value * 100 if result.status == "valid" else None
    return _unique_metric(conn, question.company_id, question.metric, question.fiscal_year)


def evaluate_deterministic(conn: sqlite3.Connection, questions: list[Question]) -> dict:
    rows = []
    for question in questions:
        derived = rederive(conn, question)
        covered = derived is not None
        correct = covered and _close(derived, question.answer)
        attribution_error = (
            question.swap_company_id is not None
            and question.swap_answer is not None
            and covered
            and _close(derived, question.swap_answer)
            and not _close(question.swap_answer, question.answer)
        )
        rows.append({"question": question, "covered": covered, "correct": correct,
                     "attribution_error": attribution_error, "derived": derived})
    summary = summarize(rows, mode="deterministic")
    attach_check(summary, "contradiction", evaluate_contradiction(conn))
    attach_check(summary, "management_audit", evaluate_management_audit(conn))
    return summary


def parse_numbers(text: str) -> list[float]:
    values = []
    for match in NUMBER_RE.finditer(text or ""):
        raw = match.group(1).replace(",", "").replace("$", "")
        try:
            value = float(raw)
        except ValueError:
            continue
        unit = (match.group(2) or "").lower()
        if unit in SCALE:
            value *= SCALE[unit]
        values.append(value)
    return values


def _matches_answer(numbers: list[float], question: Question) -> bool:
    for value in numbers:
        if _within_one_percent(value, question.answer):
            return True
        # percentages may come back as fractions ("0.195" for 19.5%)
        if question.unit == "percent" and _within_one_percent(value * 100, question.answer):
            return True
    return False


def build_metric_digest(conn: sqlite3.Connection, company_ids: set[int]) -> str:
    lines: list[str] = []
    for company in list_companies(conn):
        if company["id"] not in company_ids:
            continue
        lines.append(f"{company['name']} ({company['ticker']}):")
        for metric in ("revenue", "net_income", "operating_income"):
            series = annual_series(conn, company["id"], metric)
            if not series:
                continue
            values = ", ".join(f"FY{year} = ${value:,.0f}" for year, value in series)
            lines.append(f"  {metric}: {values}")
    return "\n".join(lines)


def evaluate_live(conn: sqlite3.Connection, questions: list[Question],
                  limit: int | None = None) -> dict:
    from app.services import savant

    selected = questions[:limit] if limit else questions
    rows = []
    for question in selected:
        company_ids = {question.company_id}
        if question.swap_company_id is not None:
            company_ids.add(question.swap_company_id)
        digest = build_metric_digest(conn, company_ids)
        prompt = (
            "Answer using only the figures in the digest below. Every figure is in US dollars. "
            "For margin or CAGR questions, compute the percentage from these figures.\n\n"
            f"METRIC DIGEST\n{digest}\n\n"
            f"Question: {question.question}\n"
            "Reply with the final number only, prefixed by 'ANSWER: '."
        )
        try:
            data = savant.call(
                prompt,
                instructions="You are a precise financial analyst. Never guess a figure.",
            )
        except savant.SavantError as exc:
            # One API failure is recorded as a missed question, never hidden and
            # never allowed to abort the rest of the run.
            rows.append({"question": question, "covered": False, "correct": False,
                         "attribution_error": False, "response": f"ERROR: {exc}"})
            continue
        numbers = parse_numbers(savant.extract_text(data))
        correct = _matches_answer(numbers, question)
        attribution_error = (
            question.swap_company_id is not None
            and question.swap_answer is not None
            and not _close(question.swap_answer, question.answer)
            and not correct
            and any(_within_one_percent(value, question.swap_answer) for value in numbers)
        )
        rows.append({"question": question, "covered": bool(numbers), "correct": correct,
                     "attribution_error": attribution_error, "response": savant.extract_text(data)})
    summary = summarize(rows, mode="live", model=config.SUBQ_MODEL)
    attach_check(summary, "contradiction", evaluate_contradiction(conn))
    attach_check(summary, "management_audit", evaluate_management_audit(conn))
    return summary


def summarize(rows: list[dict], mode: str, model: str | None = None) -> dict:
    categories: dict[str, dict] = {}
    for row in rows:
        stats = categories.setdefault(row["question"].category, {
            "questions": 0, "correct": 0, "covered": 0, "attribution_errors": 0,
            "graded_by": "model" if mode == "live" else "deterministic",
        })
        stats["questions"] += 1
        stats["correct"] += int(row["correct"])
        stats["covered"] += int(row["covered"])
        stats["attribution_errors"] += int(row["attribution_error"])
    total = {
        "questions": len(rows),
        "correct": sum(row["correct"] for row in rows),
        "covered": sum(row["covered"] for row in rows),
        "attribution_errors": sum(row["attribution_error"] for row in rows),
    }
    discriminative = sum(
        1 for row in rows
        if row["question"].swap_company_id is not None
        and row["question"].swap_answer is not None
        and not _close(row["question"].swap_answer, row["question"].answer)
    )
    failures = []
    for row in rows:
        if row["correct"]:
            continue
        failure = {"question": row["question"].question, "expected": row["question"].answer}
        if "derived" in row:
            failure["got"] = row["derived"]
        elif "response" in row:
            failure["got"] = row["response"]
        failures.append(failure)
    return {"mode": mode, "model": model, "categories": categories,
            "total": total, "discriminative_traps": discriminative // 2,
            "failures": failures}


# ---------------------------------------------------------------------------
# Report


def _accuracy(correct: int, questions: int) -> str:
    return f"{correct / questions * 100:.1f}%" if questions else "n/a"


def _category_row(name: str, stats: dict | None) -> str:
    if stats is None or not stats.get("questions"):
        return f"| {name} | - | 0 | 0 | n/a (no data) | - |"
    recall = "-"
    if name == "contradiction":
        recall = f"{stats['recall']} (recall)"
    elif name == "management_audit":
        recall = f"{stats['agreement']} (agreement)"
    return (f"| {name} | {stats.get('graded_by', '-')} | {stats['questions']} | "
            f"{stats['correct']} | {_accuracy(stats['correct'], stats['questions'])} | "
            f"{recall} |")


def _category_notes(summary: dict) -> list[str]:
    notes = []
    contradiction = summary["categories"].get("contradiction") or {}
    if contradiction.get("questions"):
        notes.append(
            f"Contradiction: {contradiction['questions']} restatements injected into "
            f"{contradiction['seed_company']} in a throwaway copy of the database; the clean "
            f"company {contradiction['clean_company']} produced "
            f"{contradiction['false_positives']} candidate(s) "
            f"(pre-existing baseline: {contradiction['baseline_candidates']})."
        )
    audit_stats = summary["categories"].get("management_audit") or {}
    if audit_stats.get("questions"):
        notes.append(
            f"Management audit: {audit_stats['questions']} adjudicated statements available "
            f"(requested {audit_stats['requested']}); stored classes: "
            f"{audit_stats['stored_classes']}."
        )
    return notes


def _interpretation(summary: dict) -> list[str]:
    total = summary["total"]
    if summary["mode"] == "live":
        count = total["questions"]
        lines = [
            f"Live model accuracy is {total['correct']}/{count} "
            f"({_accuracy(total['correct'], count)}) on {count} questions. One answer is "
            f"worth {100 / count:.1f} percentage points at this sample size, so the number is "
            "indicative, not a 100% claim.",
            f"Entity-swap attribution errors: {total['attribution_errors']}. The "
            "`contradiction` and `management_audit` rows are deterministic checks (no LLM) "
            "and are not part of the model-graded total.",
        ]
        return lines

    lines = [
        "The deterministic layer re-derives answers from the same database used to build the "
        "golden set, so high agreement is a consistency check of FinSight's data layer, not "
        "evidence of model accuracy.",
    ]
    contradiction = summary["categories"].get("contradiction") or {}
    if contradiction.get("questions"):
        lines.append(
            f"Contradiction detector: {contradiction['recall']} seeded restatements found "
            f"(recall), {contradiction['false_positives']} false positive(s) on the clean "
            "company."
        )
    audit_stats = summary["categories"].get("management_audit") or {}
    if audit_stats.get("questions"):
        lines.append(
            f"Management audit: the deterministic outcome reproduces "
            f"{audit_stats['agreement']} stored classes. Only {audit_stats['questions']} "
            "adjudicated statements exist, so this agreement does not validate the adjudicator."
        )
    return lines


def render_report(summary: dict) -> str:
    total = summary["total"]
    title = ("## Deterministic layer (no network)" if summary["mode"] == "deterministic"
             else f"## Model accuracy (live API run, `{summary['model']}`)")
    lines = [
        title,
        "",
        ("Mode: `deterministic` - every answer is re-derived from the SQLite database and "
         "checked against the golden value." if summary["mode"] == "deterministic" else
         "Mode: `live` - question/answer categories are sent to the model; the check "
         "categories run deterministically without the model."),
        "",
        "| category | graded by | questions | correct | accuracy | recall / agreement |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for category in CATEGORIES:
        lines.append(_category_row(category, summary["categories"].get(category)))
    total_label = "**total (model-graded)**" if summary["mode"] == "live" else "**total**"
    lines.append(f"| {total_label} | | {total['questions']} | {total['correct']} | "
                 f"{_accuracy(total['correct'], total['questions'])} | - |")
    lines.append("")
    if summary["mode"] == "deterministic":
        lines.append(
            f"Coverage: {total['covered']}/{total['questions']} questions re-derived; "
            f"entity-swap attribution errors: {total['attribution_errors']} across "
            f"{summary['discriminative_traps']} discriminative company pairs."
        )
    else:
        lines.append(
            f"Questions answered: {total['covered']}/{total['questions']}. "
            f"Entity-swap attribution errors: {total['attribution_errors']}."
        )
    notes = _category_notes(summary)
    if notes:
        lines.append("")
        lines.extend(f"- {note}" for note in notes)
    lines += ["", "### Reading these numbers", ""]
    lines.extend(f"- {line}" for line in _interpretation(summary))
    if summary["failures"]:
        lines += ["", "### Missed questions", ""]
        for failure in summary["failures"][:20]:
            lines.append(f"- {failure['question']} (expected {failure['expected']!r}, "
                         f"got {failure.get('got')!r})")
    return "\n".join(lines)


def print_summary(summary: dict) -> None:
    print(f"mode: {summary['mode']}" + (f" ({summary['model']})" if summary["model"] else ""))
    print(f"{'category':<18}{'graded by':<14}{'questions':>10}{'correct':>9}{'accuracy':>10}"
          f"{'recall':>9}")
    for category in CATEGORIES:
        stats = summary["categories"].get(category)
        if stats is None or not stats.get("questions"):
            print(f"{category:<18}{'-':<14}{0:>10}{0:>9}{'n/a':>10}{'-':>9}")
            continue
        recall = stats.get("recall", "-")
        if category == "management_audit":
            recall = stats.get("agreement", "-")
        print(f"{category:<18}{stats.get('graded_by', '-'):<14}{stats['questions']:>10}"
              f"{stats['correct']:>9}"
              f"{_accuracy(stats['correct'], stats['questions']):>10}{recall:>9}")
    total = summary["total"]
    print(f"{'total':<18}{'':<14}{total['questions']:>10}{total['correct']:>9}"
          f"{_accuracy(total['correct'], total['questions']):>10}")
    if summary["mode"] == "deterministic":
        print(f"coverage: {total['covered']}/{total['questions']}, "
              f"attribution errors: {total['attribution_errors']}")
    for note in _category_notes(summary):
        print(note)


def write_section(key: str, body: str) -> Path:
    """Merge one mode's section into docs/ACCURACY.md between HTML markers."""
    destination = ROOT / "docs" / "ACCURACY.md"
    start = f"<!-- accuracy:{key}:start -->"
    end = f"<!-- accuracy:{key}:end -->"
    section = f"{start}\n{body.rstrip()}\n{end}"
    text = destination.read_text(encoding="utf-8") if destination.exists() \
        else "# Accuracy Evaluation\n"
    if start in text and end in text:
        pattern = re.compile(re.escape(start) + r".*?" + re.escape(end), re.DOTALL)
        text = pattern.sub(lambda _match: section, text)
    else:
        text = text.rstrip() + "\n\n" + section + "\n"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(text.rstrip() + "\n", encoding="utf-8")
    return destination


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="FinSight accuracy evaluation harness")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--deterministic", action="store_true",
                      help="no network: re-derive golden answers from the database (default)")
    mode.add_argument("--live", action="store_true",
                      help="ask SubQ Savant (subq-savant-1.4); needs SUBQ_API_KEY")
    parser.add_argument("--limit", type=int, default=None,
                        help="maximum number of questions in live mode")
    args = parser.parse_args(argv)

    if not config.DB_PATH.exists():
        print(f"database not found: {config.DB_PATH}", file=sys.stderr)
        return 2
    if args.live and not config.SUBQ_API_KEY:
        print("SUBQ_API_KEY is not set; live mode needs it (use --deterministic instead)",
              file=sys.stderr)
        return 2

    conn = connect_readonly()
    try:
        questions = build_golden_set(conn)
        if not questions:
            print("no golden questions could be built from the database", file=sys.stderr)
            return 1
        summary = evaluate_live(conn, questions, args.limit) if args.live \
            else evaluate_deterministic(conn, questions)
    finally:
        conn.close()

    destination = write_section(summary["mode"], render_report(summary))
    print_summary(summary)
    print(f"\nreport section written to {destination.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
