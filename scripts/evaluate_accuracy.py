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
``scale_trap``
    Point lookups whose figure is presented in the filing in millions while
    the question asks for US dollars. Only built when the matching 10-K
    actually contains both the value in millions and an "in millions" table
    header; otherwise the category reports ``n/a (no data)``.
``period_trap``
    Point lookups asked for a fiscal year whose label differs from the
    calendar year it mostly covers (e.g. NVIDIA's fiscal year 2024 ended in
    January 2024). Only built when the 10-K itself states the fiscal year end
    date and that date's year equals the stored fiscal year label.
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
``--live --mode digest``
    ORACLE UPPER BOUND. Sends each question to SubQ Savant together with a
    clean metric digest of the relevant companies. The digest contains the
    golden figures, so this measures copying and arithmetic over a supplied
    table, not filing research. It is kept only as an upper bound.
``--live --mode open-book`` (default live mode)
    The honest mode. Assembles raw document pages with
    ``backend/app/services/context.py`` (budget 20,000 tokens), drops every
    non-page source (metric / event / statement digests), and sends only the
    pages plus the question. The prompt is checked in code to contain no
    digest content.

Every live question is graded by a numeric normalizer that handles ``$``,
thousands separators, parentheses negatives, ``million``/``billion``/
``thousand`` multipliers and ``%``. Each answer is graded ``exact``
(relative 1e-6), ``within_1pct`` or ``wrong``; both exact and within-1%
accuracy are reported, each with a Wilson 95% confidence interval and the
sample size.

The report section for each mode is merged into ``docs/ACCURACY.md`` between
HTML markers, so a deterministic run and both live modes can be kept in the
same document.
"""

from __future__ import annotations

import argparse
import math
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
from app.services import context as context_service  # noqa: E402
from app.services import statements as statement_service  # noqa: E402

# ---------------------------------------------------------------------------
# Numeric parsing / grading
#
# Filings and models mix formats: "$1,234", "(33)" for a negative, "1.2
# billion", "19.5%". A single regex captures the sign (leading minus or
# parentheses), the optional dollar sign, the digits and the unit suffix; the
# grader then compares the normalized value to the golden answer.

NUMBER_RE = re.compile(
    r"(?P<sign>[-\u2212])?\s*"
    r"(?P<open>\()?\s*"
    r"(?P<dollar>\$)?\s*"
    r"(?P<inner_sign>[-\u2212])?\s*"
    r"(?P<number>\d[\d,]*(?:\.\d+)?)"
    r"(?P<close>\))?"
    r"\s*(?P<unit>%|percent|billion|million|thousand|bn|mn|[bmk](?![a-zA-Z]))?",
    re.IGNORECASE,
)
SCALE = {
    "billion": 1e9, "bn": 1e9, "b": 1e9,
    "million": 1e6, "mn": 1e6, "m": 1e6,
    "thousand": 1e3, "k": 1e3,
}
PERCENT_UNITS = ("%", "percent")
EXACT_TOLERANCE = 1e-6
WITHIN_TOLERANCE = 0.01
GRADE_RANK = {"wrong": 0, "within_1pct": 1, "exact": 2}
GRADE_LABEL = {"wrong": "wrong", "within_1pct": "within 1%", "exact": "exact"}

QA_CATEGORIES = ("numeric_qa", "longitudinal", "cross_company", "scale_trap", "period_trap")
CHECK_CATEGORIES = ("contradiction", "management_audit")
CATEGORIES = QA_CATEGORIES + CHECK_CATEGORIES
LIVE_MODES = ("digest", "open-book")
OPEN_BOOK_BUDGET = 20_000

SEED_FACTOR = 1.30  # injected restatement = stored value * (1 + 30%)
SEED_COUNT = 5
_SEED_METRICS = ("revenue", "net_income", "operating_income")
_ROW_PAIR_RE = re.compile(r"rows (\d+) and (\d+)")

MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11,
    "december": 12,
}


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


@dataclass
class ParsedNumber:
    value: float
    is_percent: bool = False


def parse_numbers(text: str) -> list[ParsedNumber]:
    """Every number in ``text``, normalized to a plain value."""
    numbers: list[ParsedNumber] = []
    for match in NUMBER_RE.finditer(text or ""):
        raw = match.group("number").replace(",", "")
        try:
            value = float(raw)
        except ValueError:
            continue
        negative = bool(match.group("sign") or match.group("inner_sign") or match.group("open"))
        if negative:
            value = -value
        unit = (match.group("unit") or "").lower()
        if unit in SCALE:
            value *= SCALE[unit]
        numbers.append(ParsedNumber(value, is_percent=unit in PERCENT_UNITS))
    return numbers


def _relative_match(value: float, golden: float, tolerance: float) -> bool:
    return abs(value - golden) <= max(abs(golden) * tolerance, 1e-9)


def grade_value(value: float | None, question: Question) -> str:
    if value is None:
        return "wrong"
    if _relative_match(value, question.answer, EXACT_TOLERANCE):
        return "exact"
    if _relative_match(value, question.answer, WITHIN_TOLERANCE):
        return "within_1pct"
    return "wrong"


def grade_answer(text: str, question: Question) -> str:
    """Best grade over every number in a free-text model answer."""
    best = "wrong"
    for number in parse_numbers(text):
        candidates = [number.value]
        if question.unit == "percent" and not number.is_percent:
            # percentages may come back as fractions ("0.195" for 19.5%)
            candidates.append(number.value * 100)
        for value in candidates:
            grade = grade_value(value, question)
            if GRADE_RANK[grade] > GRADE_RANK[best]:
                best = grade
            if best == "exact":
                return best
    return best


# ---------------------------------------------------------------------------
# Statistics


def wilson_interval(successes: int, n: int, z: float = 1.959963984540054) -> tuple[float, float] | None:
    """Wilson score 95% interval; None when there is no sample."""
    if n <= 0:
        return None
    p = successes / n
    denominator = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denominator
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
    return max(0.0, centre - half), min(1.0, centre + half)


def _accuracy(correct: int, questions: int) -> str:
    return f"{correct / questions * 100:.1f}%" if questions else "n/a"


def _accuracy_with_ci(correct: int, questions: int) -> str:
    interval = wilson_interval(correct, questions)
    if interval is None:
        return "n/a"
    low, high = interval
    return f"{correct / questions * 100:.1f}% ({low * 100:.1f}-{high * 100:.1f})"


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


def _question_key(question: Question) -> tuple[int, str, int | None]:
    return (question.company_id, question.metric, question.fiscal_year)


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


def _document_for_year(conn: sqlite3.Connection, company_id: int,
                       fiscal_year: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT id FROM documents WHERE company_id = ? AND fiscal_year = ? "
        "AND document_type = '10-K' ORDER BY id LIMIT 1",
        (company_id, fiscal_year),
    ).fetchone()


def _presented_in_millions(conn: sqlite3.Connection, company_id: int,
                          fiscal_year: int, value: float) -> bool:
    """True when the matching 10-K shows this exact figure in a millions table."""
    if value <= 0 or value % 1e6 != 0:
        return False
    document = _document_for_year(conn, company_id, fiscal_year)
    if document is None:
        return False
    millions = f"{value / 1e6:,.0f}"
    shown = conn.execute(
        "SELECT 1 FROM document_pages WHERE document_id = ? AND extracted_text LIKE ? LIMIT 1",
        (document["id"], f"%{millions}%"),
    ).fetchone()
    if shown is None:
        return False
    scaled_table = conn.execute(
        "SELECT 1 FROM document_pages WHERE document_id = ? "
        "AND lower(extracted_text) LIKE '%in millions%' LIMIT 1",
        (document["id"],),
    ).fetchone()
    return scaled_table is not None


def build_scale_traps(conn: sqlite3.Connection, used: set[tuple],
                      limit: int = 5) -> list[Question]:
    """Values the filing presents in millions, asked for in dollars."""
    pools = []
    for company in list_companies(conn):
        for metric in ("revenue", "operating_income", "net_income"):
            series = annual_series(conn, company["id"], metric)
            if series:
                pools.append({"company": company, "metric": metric,
                              "series": list(reversed(series)), "position": 0})
    questions: list[Question] = []
    while len(questions) < limit:
        progressed = False
        for pool in pools:
            if len(questions) >= limit:
                break
            while pool["position"] < len(pool["series"]):
                year, value = pool["series"][pool["position"]]
                pool["position"] += 1
                key = (pool["company"]["id"], pool["metric"], year)
                if key in used:
                    continue
                if not _presented_in_millions(conn, pool["company"]["id"], year, value):
                    continue
                label = pool["metric"].replace("_", " ")
                questions.append(Question(
                    category="scale_trap",
                    question=(f"What was {pool['company']['name']}'s {label} in fiscal "
                              f"year {year} (in US dollars)?"),
                    answer=value,
                    company_id=pool["company"]["id"],
                    company_name=pool["company"]["name"],
                    metric=pool["metric"],
                    fiscal_year=year,
                ))
                used.add(key)
                progressed = True
                break
        if not progressed:
            break
    return questions


def _fiscal_year_end(conn: sqlite3.Connection,
                     document_id: int) -> tuple[str, int, int] | None:
    """(month name, end year, month number) stated by the filing itself."""
    rows = conn.execute(
        "SELECT extracted_text FROM document_pages WHERE document_id = ? "
        "AND extracted_text LIKE '%fiscal year ended%'",
        (document_id,),
    )
    for row in rows:
        match = re.search(
            r"[Ff]iscal (?:year )?ended\s+([A-Z][a-z]+)\s+(\d{1,2}),?\s+(\d{4})",
            row["extracted_text"],
        )
        if match and match.group(1).lower() in MONTHS:
            return match.group(1), int(match.group(3)), MONTHS[match.group(1).lower()]
    return None


def build_period_traps(conn: sqlite3.Connection, limit: int = 5) -> list[Question]:
    """Revenue questions for fiscal years that do not match the calendar year."""
    candidates: list[tuple[sqlite3.Row, int, str, float, int]] = []
    for company in list_companies(conn):
        series = dict(annual_series(conn, company["id"], "revenue"))
        documents = conn.execute(
            "SELECT id, fiscal_year FROM documents WHERE company_id = ? "
            "AND document_type = '10-K' ORDER BY fiscal_year",
            (company["id"],),
        ).fetchall()
        for document in documents:
            year = document["fiscal_year"]
            if year not in series:
                continue
            end = _fiscal_year_end(conn, document["id"])
            if end is None:
                continue
            month_name, end_year, month_number = end
            # Only a fiscal year that ends outside December and whose stated
            # end year equals the stored label is a clean period trap: the
            # label and the calendar year then disagree.
            if month_number == 12 or end_year != year:
                continue
            candidates.append((company, year, month_name, series[year], month_number))
    candidates.sort(key=lambda item: (item[0]["id"], item[1]))
    if not candidates:
        return []
    count = min(limit, len(candidates))
    if count == 1:
        chosen = [candidates[-1]]
    else:
        chosen = [candidates[round(index * (len(candidates) - 1) / (count - 1))]
                  for index in range(count)]
    seen: set[tuple[int, int]] = set()
    questions: list[Question] = []
    for company, year, month_name, value, _month in reversed(chosen):
        if (company["id"], year) in seen:
            continue
        seen.add((company["id"], year))
        questions.append(Question(
            category="period_trap",
            question=(f"{company['name']}'s fiscal year {year} ended in {month_name} "
                      f"{year}. What was its revenue in fiscal year {year}, in US dollars?"),
            answer=value,
            company_id=company["id"],
            company_name=company["name"],
            metric="revenue",
            fiscal_year=year,
        ))
    return questions[:limit]


def build_golden_set(conn: sqlite3.Connection) -> list[Question]:
    questions = build_numeric_qa(conn) + build_longitudinal(conn) + build_cross_company(conn)
    used = {_question_key(question) for question in questions}
    questions += build_scale_traps(conn, used)
    questions += build_period_traps(conn)
    return questions


# ---------------------------------------------------------------------------
# Deterministic check categories


def _empty_check(**extra) -> dict:
    return {"questions": 0, "correct": 0, "exact": 0, "covered": 0,
            "attribution_errors": 0, "graded_by": "deterministic",
            "recall": "n/a (no data)", **extra}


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
        "exact": hits,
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
        "exact": agreements,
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
        for key in ("questions", "correct", "exact", "covered", "attribution_errors"):
            summary["total"][key] += stats[key]


# ---------------------------------------------------------------------------
# Deterministic evaluation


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


def evaluate_deterministic(conn: sqlite3.Connection, questions: list[Question],
                           categories: set[str] | None = None) -> dict:
    rows = []
    for question in questions:
        derived = rederive(conn, question)
        covered = derived is not None
        grade = grade_value(derived, question)
        attribution_error = (
            question.swap_company_id is not None
            and question.swap_answer is not None
            and covered
            and _relative_match(derived, question.swap_answer, EXACT_TOLERANCE)
            and not _relative_match(question.swap_answer, question.answer, EXACT_TOLERANCE)
        )
        rows.append({"question": question, "covered": covered, "grade": grade,
                     "attribution_error": attribution_error, "derived": derived})
    summary = summarize(rows, mode="deterministic")
    if categories is None or "contradiction" in categories:
        attach_check(summary, "contradiction", evaluate_contradiction(conn))
    if categories is None or "management_audit" in categories:
        attach_check(summary, "management_audit", evaluate_management_audit(conn))
    return summary


# ---------------------------------------------------------------------------
# Live evaluation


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


def _digest_prompt(conn: sqlite3.Connection, question: Question) -> str:
    company_ids = {question.company_id}
    if question.swap_company_id is not None:
        company_ids.add(question.swap_company_id)
    digest = build_metric_digest(conn, company_ids)
    return (
        "Answer using only the figures in the digest below. Every figure is in US dollars. "
        "For margin or CAGR questions, compute the percentage from these figures.\n\n"
        f"METRIC DIGEST (ORACLE - contains the exact figures)\n{digest}\n\n"
        f"Question: {question.question}\n"
        "Reply with the final number only, prefixed by 'ANSWER: '."
    )


def render_open_book_pages(bundle) -> str:
    """Only document pages, never a digest source.

    ``assemble_investigation_context`` prepends a company profile, a metric
    digest, an event digest and a statement digest. They are deliberately
    dropped here; the assertions below fail loudly if the metric digest ever
    reaches the rendered prompt.
    """
    pages = [source for source in bundle.sources if source.kind == "document_page"]
    if not pages:
        raise RuntimeError("open-book context contains no document pages")
    all_kinds = {source.kind for source in bundle.sources}
    page_kinds = {source.kind for source in pages}
    # The assembler does build a metric digest; open-book must exclude it.
    assert "metric_digest" in all_kinds, (
        "expected assemble_investigation_context to supply a metric digest to exclude"
    )
    assert "metric_digest" not in page_kinds
    assert page_kinds == {"document_page"}
    parts = []
    for source in pages:
        location = f" | {source.document_title} | page {source.page_number}"
        if source.section_heading:
            location += f" | section: {source.section_heading[:120]}"
        parts.append(
            f"[SOURCE {source.evidence_id}]{location}\n{source.text}\n[/SOURCE {source.evidence_id}]"
        )
    rendered = "\n\n".join(parts)
    # Belt and braces: none of the digest headers may survive in the prompt.
    for marker in ("ANNUAL FINANCIAL METRICS", "FINANCIAL EVENT TIMELINE",
                   "MANAGEMENT STATEMENTS", "COMPANY:"):
        if marker in rendered:
            raise RuntimeError(f"open-book prompt leaked digest content: {marker!r}")
    return rendered


def _open_book_prompt(conn: sqlite3.Connection, question: Question) -> tuple[str, int, int]:
    """(prompt, page count, estimated page tokens) with no metric digest."""
    bundle = context_service.assemble_investigation_context(
        conn,
        [question.company_id],
        question.question,
        budget=OPEN_BOOK_BUDGET,
        mode="hybrid",
    )
    rendered = render_open_book_pages(bundle)
    from app.services import savant

    tokens = savant.estimate_tokens(rendered)
    prompt = (
        "The document pages below are excerpts from SEC filings. Answer the question using "
        "only these pages.\n\n"
        f"DOCUMENT PAGES\n{rendered}\n\n"
        f"Question: {question.question}\n"
        "Reply with the final number only, prefixed by 'ANSWER: '."
    )
    return prompt, len([s for s in bundle.sources if s.kind == "document_page"]), tokens


def evaluate_live(conn: sqlite3.Connection, questions: list[Question],
                  limit: int | None = None, mode: str = "open-book",
                  categories: set[str] | None = None) -> dict:
    from app.services import savant

    selected = questions[:limit] if limit else questions
    rows = []
    for question in selected:
        if mode == "digest":
            prompt = _digest_prompt(conn, question)
            instructions = "You are a precise financial analyst. Never guess a figure."
            pages = 0
            context_tokens = 0
        else:
            try:
                prompt, pages, context_tokens = _open_book_prompt(conn, question)
            except (ValueError, RuntimeError) as exc:
                rows.append({"question": question, "covered": False, "grade": "wrong",
                             "attribution_error": False, "pages": 0, "context_tokens": 0,
                             "response": f"CONTEXT ERROR: {exc}"})
                continue
            instructions = ("You are a precise financial analyst reading SEC filings. "
                            "Use only the supplied pages and never guess a figure.")
        try:
            data = savant.call(prompt, instructions=instructions)
        except savant.SavantError as exc:
            # One API failure is recorded as a missed question, never hidden and
            # never allowed to abort the rest of the run.
            rows.append({"question": question, "covered": False, "grade": "wrong",
                         "attribution_error": False, "pages": pages,
                         "context_tokens": context_tokens, "response": f"ERROR: {exc}"})
            continue
        text = savant.extract_text(data)
        grade = grade_answer(text, question)
        attribution_error = (
            question.swap_company_id is not None
            and question.swap_answer is not None
            and not _relative_match(question.swap_answer, question.answer, EXACT_TOLERANCE)
            and grade == "wrong"
            and any(_relative_match(number.value, question.swap_answer, WITHIN_TOLERANCE)
                    for number in parse_numbers(text))
        )
        rows.append({"question": question, "covered": bool(parse_numbers(text)),
                     "grade": grade, "attribution_error": attribution_error,
                     "pages": pages, "context_tokens": context_tokens, "response": text})
    summary = summarize(rows, mode="live", model=config.SUBQ_MODEL, live_mode=mode)
    if categories is None or "contradiction" in categories:
        attach_check(summary, "contradiction", evaluate_contradiction(conn))
    if categories is None or "management_audit" in categories:
        attach_check(summary, "management_audit", evaluate_management_audit(conn))
    return summary


# ---------------------------------------------------------------------------
# Summaries


def summarize(rows: list[dict], mode: str, model: str | None = None,
              live_mode: str | None = None) -> dict:
    categories: dict[str, dict] = {}
    for row in rows:
        stats = categories.setdefault(row["question"].category, {
            "questions": 0, "correct": 0, "exact": 0, "covered": 0,
            "attribution_errors": 0, "pages": 0, "context_tokens": 0,
            "graded_by": "model" if mode == "live" else "deterministic",
        })
        grade = row.get("grade", "wrong")
        stats["questions"] += 1
        stats["correct"] += int(grade in ("exact", "within_1pct"))
        stats["exact"] += int(grade == "exact")
        stats["covered"] += int(row["covered"])
        stats["attribution_errors"] += int(row["attribution_error"])
        stats["pages"] += row.get("pages", 0)
        stats["context_tokens"] += row.get("context_tokens", 0)
    total = {
        "questions": len(rows),
        "correct": sum(row.get("grade") in ("exact", "within_1pct") for row in rows),
        "exact": sum(row.get("grade") == "exact" for row in rows),
        "covered": sum(row["covered"] for row in rows),
        "attribution_errors": sum(row["attribution_error"] for row in rows),
        "pages": sum(row.get("pages", 0) for row in rows),
        "context_tokens": sum(row.get("context_tokens", 0) for row in rows),
    }
    discriminative = sum(
        1 for row in rows
        if row["question"].swap_company_id is not None
        and row["question"].swap_answer is not None
        and not _relative_match(row["question"].swap_answer, row["question"].answer,
                                EXACT_TOLERANCE)
    )
    failures = []
    for row in rows:
        if row.get("grade") == "exact":
            continue
        failure = {"question": row["question"].question, "expected": row["question"].answer,
                   "grade": row.get("grade", "wrong")}
        if "derived" in row:
            failure["got"] = row["derived"]
        elif "response" in row:
            failure["got"] = row["response"]
        failures.append(failure)
    return {"mode": mode, "live_mode": live_mode, "model": model,
            "categories": categories, "total": total,
            "discriminative_traps": discriminative // 2, "failures": failures}


def section_key(summary: dict) -> str:
    if summary["mode"] == "deterministic":
        return "deterministic"
    return "live-oracle" if summary["live_mode"] == "digest" else "live-open-book"


# ---------------------------------------------------------------------------
# Report


def _category_row(name: str, stats: dict | None) -> str:
    if stats is None or not stats.get("questions"):
        return f"| {name} | - | 0 | 0 | n/a (no data) | 0 | n/a (no data) | - |"
    count = stats["questions"]
    exact = stats.get("exact", stats["correct"])
    within = stats["correct"]
    recall = "-"
    if name == "contradiction":
        recall = f"{stats['recall']} (recall)"
    elif name == "management_audit":
        recall = f"{stats['agreement']} (agreement)"
    return (f"| {name} | {stats.get('graded_by', '-')} | {count} | "
            f"{exact}/{count} | {_accuracy_with_ci(exact, count)} | "
            f"{within}/{count} | {_accuracy_with_ci(within, count)} | {recall} |")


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
    for name, description in (
        ("scale_trap", "filings present the figure in millions and the answer is requested in dollars"),
        ("period_trap", "fiscal year label differs from the calendar year it mostly covers"),
    ):
        stats = summary["categories"].get(name)
        if stats is None:
            continue
        if stats.get("questions"):
            notes.append(f"{name}: {stats['questions']} trap question(s) built - {description}.")
        else:
            notes.append(f"{name}: n/a (no data) - {description}.")
    return notes


def _interpretation(summary: dict) -> list[str]:
    total = summary["total"]
    count = total["questions"]
    if summary["mode"] == "live":
        exact_ci = _accuracy_with_ci(total["exact"], count)
        within_ci = _accuracy_with_ci(total["correct"], count)
        if summary["live_mode"] == "digest":
            lines = [
                f"**ORACLE upper bound, not an open-book score.** Exact: {total['exact']}/{count} "
                f"({exact_ci}); within 1%: {total['correct']}/{count} ({within_ci}).",
                "Every prompt contained a clean metric digest with the golden figures, so this "
                "measures copying and arithmetic over a supplied table, not document research. "
                "The golden answers come from the same database as the digest, which makes the "
                "measurement circular. Compare with `--mode open-book`.",
            ]
        else:
            lines = [
                f"Open-book accuracy: exact {total['exact']}/{count} ({exact_ci}); "
                f"within 1% {total['correct']}/{count} ({within_ci}).",
                ("Every prompt contained raw filing pages only (budget "
                 f"{OPEN_BOOK_BUDGET:,} tokens; no metric digest, asserted in code). "
                 "Retrieval and context-assembly limits are part of this number, which is "
                 "what makes it the honest document-QA measure."),
            ]
        lines.append(
            f"Entity-swap attribution errors: {total['attribution_errors']}. The "
            "`contradiction` and `management_audit` rows are deterministic checks (no LLM) "
            "and are not part of the model-graded total. Intervals are Wilson 95% CIs - at "
            f"n={count} one answer is worth {100 / count:.1f} percentage points."
        )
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
    if summary["mode"] == "deterministic":
        title = "## Deterministic layer (no network)"
        description = ("Mode: `deterministic` - every answer is re-derived from the SQLite "
                       "database and checked against the golden value.")
    elif summary["live_mode"] == "digest":
        title = (f"## ORACLE upper bound - metric digest in prompt (live API run, "
                 f"`{summary['model']}`)")
        description = (
            "Mode: `live --mode digest` - **ORACLE**: the prompt contains a clean metric "
            "digest of the relevant companies, i.e. the exact figures needed. This is an "
            "upper bound that measures copying/arithmetic, not filing research."
        )
    else:
        title = (f"## Open-book accuracy - raw filing pages only (live API run, "
                 f"`{summary['model']}`)")
        description = (
            "Mode: `live --mode open-book` - the prompt contains only raw document pages "
            f"assembled from the filings (budget {OPEN_BOOK_BUDGET:,} tokens). No metric, "
            "event or statement digest is included (checked in code)."
        )
    lines = [
        title,
        "",
        description,
        "",
        "| category | graded by | n | exact | exact acc % (Wilson 95% CI) | within 1% | "
        "within-1% acc % (Wilson 95% CI) | recall / agreement |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for category in CATEGORIES:
        lines.append(_category_row(category, summary["categories"].get(category)))
    total_label = "**total (model-graded)**" if summary["mode"] == "live" else "**total**"
    lines.append(
        f"| {total_label} | | {total['questions']} | {total['exact']}/{total['questions']} | "
        f"{_accuracy_with_ci(total['exact'], total['questions'])} | "
        f"{total['correct']}/{total['questions']} | "
        f"{_accuracy_with_ci(total['correct'], total['questions'])} | - |"
    )
    lines.append("")
    if summary["mode"] == "deterministic":
        lines.append(
            f"Coverage: {total['covered']}/{total['questions']} questions re-derived; "
            f"entity-swap attribution errors: {total['attribution_errors']} across "
            f"{summary['discriminative_traps']} discriminative company pairs."
        )
    else:
        lines.append(
            f"Responses containing a number: {total['covered']}/{total['questions']}. "
            f"Entity-swap attribution errors: {total['attribution_errors']}."
        )
        if summary["live_mode"] == "open-book" and total["questions"]:
            lines.append(
                f"Pages supplied: {total['pages']} total "
                f"(avg {total['pages'] / total['questions']:.1f} per question); "
                f"estimated page tokens: {total['context_tokens']} "
                f"(avg {total['context_tokens'] // total['questions']})."
            )
    notes = _category_notes(summary)
    if notes:
        lines.append("")
        lines.extend(f"- {note}" for note in notes)
    lines += ["", "### Reading these numbers", ""]
    lines.extend(f"- {line}" for line in _interpretation(summary))
    if summary["failures"]:
        lines += ["", "### Missed or imprecise questions", ""]
        for failure in summary["failures"][:20]:
            lines.append(f"- [{GRADE_LABEL[failure['grade']]}] {failure['question']} "
                         f"(expected {failure['expected']!r}, got {failure.get('got')!r})")
    return "\n".join(lines)


def print_summary(summary: dict) -> None:
    label = summary["mode"]
    if summary["mode"] == "live":
        label = f"live/{summary['live_mode']}"
    print(f"mode: {label}" + (f" ({summary['model']})" if summary["model"] else ""))
    print(f"{'category':<18}{'graded by':<14}{'n':>5}{'exact':>9}{'exact acc':>11}"
          f"{'within':>8}{'within acc':>12}{'recall':>9}")
    for category in CATEGORIES:
        stats = summary["categories"].get(category)
        if stats is None or not stats.get("questions"):
            print(f"{category:<18}{'-':<14}{0:>5}{0:>9}{'n/a':>11}{0:>8}{'n/a':>12}{'-':>9}")
            continue
        recall = stats.get("recall", "-")
        if category == "management_audit":
            recall = stats.get("agreement", "-")
        count = stats["questions"]
        print(f"{category:<18}{stats.get('graded_by', '-'):<14}{count:>5}"
              f"{stats.get('exact', stats['correct']):>9}"
              f"{_accuracy(stats.get('exact', stats['correct']), count):>11}"
              f"{stats['correct']:>8}{_accuracy(stats['correct'], count):>12}{recall:>9}")
    total = summary["total"]
    print(f"{'total':<18}{'':<14}{total['questions']:>5}{total['exact']:>9}"
          f"{_accuracy(total['exact'], total['questions']):>11}{total['correct']:>8}"
          f"{_accuracy(total['correct'], total['questions']):>12}")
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
    global OPEN_BOOK_BUDGET
    parser = argparse.ArgumentParser(description="FinSight accuracy evaluation harness")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--deterministic", action="store_true",
                      help="no network: re-derive golden answers from the database (default)")
    mode.add_argument("--live", action="store_true",
                      help="ask SubQ Savant (subq-savant-1.4); needs SUBQ_API_KEY")
    parser.add_argument("--mode", choices=LIVE_MODES, default="open-book",
                        help="live mode: 'open-book' (raw filing pages, default, honest) or "
                             "'digest' (ORACLE upper bound: metric digest in the prompt)")
    parser.add_argument("--limit", type=int, default=None,
                        help="maximum number of golden questions (applies after --category)")
    parser.add_argument("--category", action="append", choices=CATEGORIES, default=None,
                        help="only run this category (repeatable)")
    parser.add_argument("--budget", type=int, default=None,
                        help="open-book page budget in tokens (default: the built-in value)")
    args = parser.parse_args(argv)
    if args.budget:
        OPEN_BOOK_BUDGET = args.budget

    if not config.DB_PATH.exists():
        print(f"database not found: {config.DB_PATH}", file=sys.stderr)
        return 2
    if args.live and not config.SUBQ_API_KEY:
        print("SUBQ_API_KEY is not set; live mode needs it (use --deterministic instead)",
              file=sys.stderr)
        return 2

    categories = set(args.category) if args.category else None
    conn = connect_readonly()
    try:
        questions = build_golden_set(conn)
        if categories is not None:
            questions = [q for q in questions if q.category in categories]
        if not questions and (categories is None or categories & set(QA_CATEGORIES)):
            print("no golden questions could be built from the database", file=sys.stderr)
            return 1
        if args.live:
            summary = evaluate_live(conn, questions, args.limit, args.mode, categories)
        else:
            summary = evaluate_deterministic(conn, questions, categories)
    finally:
        conn.close()

    destination = write_section(section_key(summary), render_report(summary))
    print_summary(summary)
    print(f"\nreport section written to {destination.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
