"""Accuracy evaluation harness for FinSight.

Builds a golden set from the XBRL-structured metrics in the FinSight SQLite
database, so every expected answer is known from source data rather than hand
written, and grades answers against it.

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
    ``SUBQ_API_KEY``; it is not part of the deterministic evaluation.

The report is written to ``docs/ACCURACY.md`` and a summary is printed.
"""

from __future__ import annotations

import argparse
import re
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app import config  # noqa: E402
from app.services import calculations  # noqa: E402

NUMBER_RE = re.compile(
    r"(-?\d[\d,]*(?:\.\d+)?)\s*(%|percent|billion|million|thousand|bn|mn|b|m|k)?",
    re.IGNORECASE,
)
SCALE = {
    "billion": 1e9, "bn": 1e9, "b": 1e9,
    "million": 1e6, "mn": 1e6, "m": 1e6,
    "thousand": 1e3, "k": 1e3,
}
CATEGORIES = ("numeric_qa", "longitudinal", "cross_company")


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
    return summarize(rows, mode="deterministic")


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
        data = savant.call(
            prompt,
            instructions="You are a precise financial analyst. Never guess a figure.",
        )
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
    return summarize(rows, mode="live", model=config.SUBQ_MODEL)


def summarize(rows: list[dict], mode: str, model: str | None = None) -> dict:
    categories: dict[str, dict] = {}
    for row in rows:
        stats = categories.setdefault(row["question"].category, {
            "questions": 0, "correct": 0, "covered": 0, "attribution_errors": 0,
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


def render_report(summary: dict) -> str:
    total = summary["total"]
    lines = [
        "# Accuracy Evaluation",
        "",
        f"Mode: `{summary['mode']}`"
        + (f", model `{summary['model']}`" if summary["model"] else "")
        + ". Generated by `scripts/evaluate_accuracy.py`.",
        "",
        "## Results",
        "",
        "| category | questions | correct | accuracy |",
        "| --- | --- | --- | --- |",
    ]
    for category in CATEGORIES:
        stats = summary["categories"].get(category)
        if stats is None:
            lines.append(f"| {category} | 0 | 0 | n/a (no data) |")
        else:
            lines.append(f"| {category} | {stats['questions']} | {stats['correct']} | "
                         f"{_accuracy(stats['correct'], stats['questions'])} |")
    lines.append(f"| **total** | {total['questions']} | {total['correct']} | "
                 f"{_accuracy(total['correct'], total['questions'])} |")
    lines.append("")
    if summary["mode"] == "deterministic":
        lines.append(
            f"Coverage (questions whose answer could be re-derived from the database): "
            f"{total['covered']}/{total['questions']} "
            f"({_accuracy(total['covered'], total['questions'])})."
        )
        lines.append("")
        lines.append(
            f"Internal consistency (re-derived answer equals the golden answer): "
            f"{total['correct']}/{total['questions']} "
            f"({_accuracy(total['correct'], total['questions'])})."
        )
        lines.append("")
        lines.append(
            f"Entity-swap attribution: {total['attribution_errors']} attribution errors across "
            f"{summary['discriminative_traps']} discriminative company pairs."
        )
    else:
        lines.append(
            f"Questions answered: {total['covered']}/{total['questions']}. "
            f"Entity-swap attribution errors: {total['attribution_errors']}."
        )
    if summary["failures"]:
        lines += ["", "## Missed Questions", ""]
        for failure in summary["failures"][:20]:
            lines.append(f"- {failure['question']} (expected {failure['expected']!r}, "
                         f"got {failure.get('got')!r})")
    lines += [
        "",
        "## Methodology",
        "",
        "The golden set is built from FinSight's XBRL-structured metrics in "
        "`data/finsight.db` (revenue, net income, operating income), so every answer is known "
        "from the source data instead of being written by hand. `numeric_qa` asks point lookups "
        "of revenue and net income, `longitudinal` asks revenue CAGR and operating-margin "
        "questions whose answers are computed by `backend/app/services/calculations.py`, and "
        "`cross_company` asks the same revenue question about two companies to catch entity "
        "attribution errors. The deterministic mode (no network) re-derives each answer from "
        "the database and checks it against the golden value. The optional live mode sends the "
        "questions to SubQ Savant (`subq-savant-1.4`, see `backend/app/services/savant.py`) "
        "with a metric digest of the relevant companies and grades an answer as correct when "
        "it contains the golden number within 1%.",
        "",
    ]
    return "\n".join(lines)


def print_summary(summary: dict) -> None:
    print(f"mode: {summary['mode']}" + (f" ({summary['model']})" if summary["model"] else ""))
    print(f"{'category':<16}{'questions':>10}{'correct':>9}{'accuracy':>10}")
    for category in CATEGORIES:
        stats = summary["categories"].get(category)
        if stats is None:
            print(f"{category:<16}{0:>10}{0:>9}{'n/a':>10}")
        else:
            print(f"{category:<16}{stats['questions']:>10}{stats['correct']:>9}"
                  f"{_accuracy(stats['correct'], stats['questions']):>10}")
    total = summary["total"]
    print(f"{'total':<16}{total['questions']:>10}{total['correct']:>9}"
          f"{_accuracy(total['correct'], total['questions']):>10}")
    if summary["mode"] == "deterministic":
        print(f"coverage: {total['covered']}/{total['questions']}, "
              f"attribution errors: {total['attribution_errors']}")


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

    report = render_report(summary)
    destination = ROOT / "docs" / "ACCURACY.md"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(report, encoding="utf-8")
    print_summary(summary)
    print(f"\nreport written to {destination.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
