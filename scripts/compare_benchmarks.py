"""Comparison table: published external benchmark numbers vs FinSight's own.

Every external number is embedded as a constant together with its source URL,
so this script runs offline and never guesses a figure at runtime. Every row is
labelled MEASURED (produced by this repository's harness) or PUBLISHED
(reported by the named source).

The rendered section is merged into ``docs/ACCURACY.md`` between HTML markers,
next to the deterministic and live accuracy tables written by
``scripts/evaluate_accuracy.py``.

Run from the repository root::

    python scripts/compare_benchmarks.py
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DESTINATION = ROOT / "docs" / "ACCURACY.md"
START = "<!-- benchmarks:start -->"
END = "<!-- benchmarks:end -->"

# ---------------------------------------------------------------------------
# Researched constants (checked against the source pages; no network at runtime)
#
# PUBLISHED rows are other people's numbers on other benchmarks. They are not
# comparable one-to-one with FinSight's internal golden set - see the caveat.

ROWS: list[dict] = [
    {
        "system": "GPT-4-Turbo, long context",
        "test": "FinanceBench (150 human-labelled cases, full filing in context)",
        "metric": "correct answers",
        "result": "118/150 = 79%",
        "status": "PUBLISHED",
        "source": "Islam et al. 2023, FinanceBench, Table 2 (arXiv:2311.11944)",
        "url": "https://arxiv.org/abs/2311.11944",
    },
    {
        "system": "GPT-4-Turbo, single vector store (RAG)",
        "test": "FinanceBench (150 human-labelled cases, retrieval per filing)",
        "metric": "correct answers",
        "result": "75/150 = 50%",
        "status": "PUBLISHED",
        "source": "Islam et al. 2023, FinanceBench, Table 2 (arXiv:2311.11944)",
        "url": "https://arxiv.org/abs/2311.11944",
    },
    {
        "system": "Best FinQA model (2021)",
        "test": "FinQA test set (expert-written questions over financial reports)",
        "metric": "answer accuracy",
        "result": "65.05%",
        "status": "PUBLISHED",
        "source": "Chen et al. 2021, FinQA (EMNLP) - test-set results",
        "url": "https://aclanthology.org/2021.emnlp-main.300/",
    },
    {
        "system": "Human finance experts / crowd",
        "test": "FinQA test set",
        "metric": "answer accuracy",
        "result": "91.16% experts, 50.68% non-expert crowd",
        "status": "PUBLISHED",
        "source": "Chen et al. 2021, FinQA (EMNLP), Section 5",
        "url": "https://aclanthology.org/2021.emnlp-main.300/",
    },
    {
        "system": "17 LLMs averaged (Fin-RATE)",
        "test": "Fin-RATE: single-document QA -> longitudinal tracking QA",
        "metric": "accuracy drop",
        "result": "-18.60 percentage points",
        "status": "PUBLISHED",
        "source": "Fin-RATE benchmark, arXiv:2602.07294",
        "url": "https://arxiv.org/abs/2602.07294",
    },
    {
        "system": "17 LLMs averaged (Fin-RATE)",
        "test": "Fin-RATE: single-document QA -> cross-entity comparison QA",
        "metric": "accuracy drop",
        "result": "-14.35 percentage points",
        "status": "PUBLISHED",
        "source": "Fin-RATE benchmark, arXiv:2602.07294",
        "url": "https://arxiv.org/abs/2602.07294",
    },
    {
        "system": "BloombergGPT (50B)",
        "test": "ConvFinQA public dev set (conversational numerical reasoning)",
        "metric": "exact-match accuracy",
        "result": "43.41%",
        "status": "PUBLISHED",
        "source": "Wu et al. 2023, BloombergGPT, Table 8 (arXiv:2303.17564) - vendor research",
        "url": "https://arxiv.org/abs/2303.17564",
    },
    {
        "system": "AlphaSense",
        "test": "Citation accuracy of its research answers",
        "metric": "citation accuracy",
        "result": "98% (vendor claim)",
        "status": "PUBLISHED",
        "source": "AlphaSense security page - vendor claim, not independently reproduced",
        "url": "https://alpha-sense.com/security",
    },
    {
        "system": "FinChat / Fiscal.ai",
        "test": "FinanceBench (vendor-reported comparison)",
        "metric": "relative score",
        "result": "2-4x better than general-purpose LLMs (no absolute score given)",
        "status": "PUBLISHED",
        "source": "Fiscal.ai blog - vendor claim, relative and not independently reproduced",
        "url": "https://fiscal.ai/blog/finchat-copilot-the-complete-ai-for-investors",
    },
    {
        "system": "Koyfin",
        "test": "AI assistant (Kai), data from S&P Capital IQ",
        "metric": "accuracy claim",
        "result": "no numeric accuracy claim published; AI output must be verified",
        "status": "PUBLISHED",
        "source": "Koyfin LLM info + terms - vendor statement, no accuracy figure",
        "url": "https://koyfin.com/llm-info",
    },
    {
        "system": "FinSight harness, subq-savant-1.4",
        "test": "FinSight golden set, 50 XBRL-derived questions (previous full run)",
        "metric": "answer accuracy",
        "result": "49/50 = 98.0%, 0 entity-attribution errors",
        "status": "MEASURED",
        "source": "docs/ACCURACY.md in this repository (live run)",
        "url": "docs/ACCURACY.md",
    },
    {
        "system": "FinSight harness, subq-savant-1.4",
        "test": "FinSight golden set, 50 XBRL-derived questions (latest full run, 2026-12-10)",
        "metric": "answer accuracy",
        "result": "50/50 = 100.0%, 0 entity-attribution errors",
        "status": "MEASURED",
        "source": "docs/ACCURACY.md in this repository (live run)",
        "url": "docs/ACCURACY.md",
    },
    {
        "system": "FinSight harness, subq-savant-1.4",
        "test": "FinSight cross-company entity-swap questions (10)",
        "metric": "entity attribution",
        "result": "10/10 correct, 0 entity errors",
        "status": "MEASURED",
        "source": "docs/ACCURACY.md in this repository (live run)",
        "url": "docs/ACCURACY.md",
    },
    {
        "system": "FinSight contradiction detector",
        "test": "5 seeded metric restatements in a temp copy + clean company",
        "metric": "recall / false positives",
        "result": "5/5 recall, 0 false positives",
        "status": "MEASURED",
        "source": "scripts/evaluate_accuracy.py --deterministic",
        "url": "docs/ACCURACY.md",
    },
    {
        "system": "FinSight management audit",
        "test": "4 adjudicated statements (partially=2, missed=2)",
        "metric": "agreement with stored class",
        "result": "4/4 = 100% (n=4)",
        "status": "MEASURED",
        "source": "scripts/evaluate_accuracy.py --deterministic",
        "url": "docs/ACCURACY.md",
    },
]

CAVEAT = (
    "These benchmark sets differ, so the table compares context, not a single "
    "leaderboard. FinanceBench, FinQA, ConvFinQA and Fin-RATE use different filings, "
    "question types, splits and grading rules (human-labelled correctness, exact match, "
    "or accuracy deltas), and vendor claims are self-reported and were not independently "
    "reproduced here. FinSight's numbers come from a small internal golden set built from "
    "one database: 50 question/answer items, 5 seeded contradiction checks and 4 "
    "adjudicated statements. A 50-question run has a wide confidence interval - one "
    "answer is worth 2 percentage points - so no row supports a claim that one system "
    "is better than another."
)


def _source_cell(row: dict) -> str:
    if row["url"].startswith("http"):
        return f"[source]({row['url']}) - {row['source']}"
    return row["source"]


def _table_row(index: int, row: dict) -> str:
    return (f"| {index} | {row['system']} | {row['test']} | {row['metric']} | "
            f"{row['result']} | **{row['status']}** | {_source_cell(row)} |")


def render() -> str:
    lines = [
        "## Comparison with other published numbers",
        "",
        "Every row is labelled **MEASURED** (produced by this repository's harness) or "
        "**PUBLISHED** (reported by the named source). The external numbers were read "
        "from the cited sources and embedded in `scripts/compare_benchmarks.py`; the "
        "script runs offline.",
        "",
        "| # | system / source | benchmark or test | metric | result | status | source |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    lines.extend(_table_row(index, row) for index, row in enumerate(ROWS, start=1))
    lines += ["", "### What this table does and does not show", "", CAVEAT]
    return "\n".join(lines)


def validate() -> None:
    for row in ROWS:
        missing = [key for key in ("system", "test", "metric", "result", "status", "source", "url")
                   if not row.get(key)]
        if missing:
            raise ValueError(f"comparison row is missing {missing}: {row}")
        if row["status"] not in ("MEASURED", "PUBLISHED"):
            raise ValueError(f"unknown status {row['status']!r}")


def write_section(body: str) -> Path:
    section = f"{START}\n{body.rstrip()}\n{END}"
    text = DESTINATION.read_text(encoding="utf-8") if DESTINATION.exists() \
        else "# Accuracy Evaluation\n"
    if START in text and END in text:
        pattern = re.compile(re.escape(START) + r".*?" + re.escape(END), re.DOTALL)
        text = pattern.sub(lambda _match: section, text)
    else:
        text = text.rstrip() + "\n\n" + section + "\n"
    DESTINATION.parent.mkdir(parents=True, exist_ok=True)
    DESTINATION.write_text(text.rstrip() + "\n", encoding="utf-8")
    return DESTINATION


def main() -> int:
    validate()
    body = render()
    destination = write_section(body)
    print(body)
    print(f"\ncomparison section written to {destination.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
