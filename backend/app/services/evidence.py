"""Evidence validation.

Every significant claim the model makes is matched against the sources that
were actually supplied. Claims with no support are flagged, never silently
accepted:

  verified        evidence resolves and every figure in the claim is found
  unverifiable    evidence resolves but a figure could not be matched, or the
                  claim is explicitly a CHECK
  unsupported     a FACT/CALCULATION claim with no evidence at all
  contradictory   reserved for claims whose figures contradict the source
"""

from __future__ import annotations

import re
import sqlite3

from ..schemas import Claim, EvidenceSource

NUMBER_RE = re.compile(
    r"(?<![\w.])(\$?\s?\d[\d,]*(?:\.\d+)?)\s?(%|percent|billion|million|thousand|bn|mn|b|m|k)?",
    re.IGNORECASE,
)
UNIT_SCALE = {
    "billion": 1e9, "bn": 1e9, "b": 1e9,
    "million": 1e6, "mn": 1e6, "m": 1e6,
    "thousand": 1e3, "k": 1e3,
}


def extract_numbers(text: str) -> list[tuple[float, bool]]:
    """(value, is_percent) pairs; bare 4-digit years are ignored."""
    out: list[tuple[float, bool]] = []
    for match in NUMBER_RE.finditer(text):
        raw = match.group(1).replace(",", "").replace("$", "").replace(" ", "")
        try:
            value = float(raw)
        except ValueError:
            continue
        unit = (match.group(2) or "").lower()
        is_percent = unit in ("%", "percent")
        if unit in UNIT_SCALE:
            value *= UNIT_SCALE[unit]
        elif not is_percent and raw.isdigit() and len(raw) == 4 and 1900 <= value <= 2100:
            continue  # a year like FY2024 / 2024
        out.append((value, is_percent))
    return out


def _number_supported(value: float, is_percent: bool, pool: list[tuple[float, bool]],
                      calc_values: list[float]) -> bool:
    if is_percent:
        for candidate, cand_percent in pool:
            if cand_percent and abs(candidate - value) <= max(0.15, abs(value) * 0.02):
                return True
        # percentages are often stated as e.g. "0.244" or "24.4"
        for candidate, _ in pool:
            if abs(candidate - value) <= max(0.15, abs(value) * 0.02):
                return True
            if abs(candidate * 100 - value) <= max(0.15, abs(value) * 0.02):
                return True
        for calc in calc_values:
            if abs(calc - value) <= max(0.15, abs(value) * 0.02):
                return True
            if abs(calc * 100 - value) <= max(0.15, abs(value) * 0.02):
                return True
        return False
    for candidate, _ in pool:
        if abs(candidate - value) <= max(1.0, abs(value) * 0.02):
            return True
    for calc in calc_values:
        if abs(calc - value) <= max(1.0, abs(value) * 0.02):
            return True
    return False


def validate_claims(
    conn: sqlite3.Connection,
    investigation_id: int,
    claims: list[Claim],
    source_map: dict[str, EvidenceSource],
    calc_values: list[float],
) -> dict:
    summary = {"verified": 0, "unverifiable": 0, "unsupported": 0, "contradictory": 0,
               "claims": len(claims), "unsupported_claims": []}
    for claim in claims:
        resolved = [source_map[eid] for eid in claim.evidence_ids if eid in source_map]
        missing_ids = [eid for eid in claim.evidence_ids if eid not in source_map]
        numbers = extract_numbers(claim.text)

        if not claim.evidence_ids:
            status = "unsupported" if claim.claim_type in ("FACT", "CALCULATION") else "unverifiable"
            notes = "No evidence was cited for this claim."
            conn.execute(
                "INSERT INTO evidence_references(investigation_id, claim_id, claim_type, "
                "validation_status, validation_notes) VALUES (?,?,?,?,?)",
                (investigation_id, claim.claim_id, claim.claim_type, status, notes),
            )
            summary[status] += 1
            if status == "unsupported":
                summary["unsupported_claims"].append(claim.claim_id)
            continue

        if missing_ids and not resolved:
            status = "unverifiable"
            notes = f"Cited evidence ids not supplied in context: {', '.join(missing_ids)}"
            conn.execute(
                "INSERT INTO evidence_references(investigation_id, claim_id, claim_type, "
                "validation_status, validation_notes) VALUES (?,?,?,?,?)",
                (investigation_id, claim.claim_id, claim.claim_type, status, notes),
            )
            summary[status] += 1
            continue

        pool: list[tuple[float, bool]] = []
        for source in resolved:
            pool.extend(extract_numbers(source.text))
        unmatched = [n for n in numbers if not _number_supported(n[0], n[1], pool, calc_values)]

        if claim.claim_type == "CHECK":
            status = "unverifiable"
            notes = "Claim is explicitly marked CHECK (requires verification)."
        elif unmatched:
            status = "unverifiable"
            notes = "Figures not found in cited evidence: " + ", ".join(
                f"{value:,.4g}{'%' if is_pct else ''}" for value, is_pct in unmatched[:6]
            )
        else:
            status = "verified"
            notes = ""
        if missing_ids:
            notes = (notes + " " if notes else "") + f"Ignored unknown evidence ids: {', '.join(missing_ids)}"

        for source in resolved:
            conn.execute(
                "INSERT INTO evidence_references(investigation_id, claim_id, document_id, "
                "page_number, section_heading, supporting_text, claim_type, validation_status, "
                "validation_notes) VALUES (?,?,?,?,?,?,?,?,?)",
                (investigation_id, claim.claim_id, source.document_id, source.page_number,
                 source.section_heading, source.text[:600], claim.claim_type, status, notes),
            )
        if not resolved:
            conn.execute(
                "INSERT INTO evidence_references(investigation_id, claim_id, claim_type, "
                "validation_status, validation_notes) VALUES (?,?,?,?,?)",
                (investigation_id, claim.claim_id, claim.claim_type, status, notes),
            )
        summary[status] += 1
        if status == "unsupported":
            summary["unsupported_claims"].append(claim.claim_id)
    conn.commit()
    return summary
