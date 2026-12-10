"""Evidence validation.

Every significant claim the model makes is matched against the sources that
were actually supplied. Claims with no support are flagged, never silently
accepted:

  verified        evidence resolves and every figure in the claim is found,
                  or a typed CALCULATION claim agrees with a deterministic
                  calculation record
  unverifiable    evidence resolves but a figure could not be matched, the
                  claim is explicitly a CHECK, or a cited page is about a
                  different entity/period
  unsupported     a FACT/CALCULATION claim with no evidence at all
  contradictory   the claim's typed value disagrees with a calculation
                  record, or the cited text names the claim's metric next to
                  a different figure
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
PERCENT_UNITS = {"%", "percent", "pct"}
RATIO_UNITS = {"ratio", "fraction", "x"}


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


def _is_percent_unit(unit: str | None) -> bool:
    """Whether a claim unit denotes a percentage."""
    return (unit or "").strip().lower() in PERCENT_UNITS


def _normalize_label(text: str) -> str:
    """Lowercase alphanumeric words, for case-insensitive label comparison."""
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _metric_key(metric: str | None) -> str:
    """Canonical metric name: 'Revenue CAGR' and 'revenue_cagr' both match."""
    return _normalize_label(metric or "").replace(" ", "_")


def _period_year(period: str | None) -> int | None:
    """First four-digit year in a period label such as 'FY2020' or '2020'."""
    if not period:
        return None
    match = re.search(r"(?:19|20)\d{2}", period)
    return int(match.group(0)) if match else None


def _record_year(record: dict) -> int | None:
    raw = record.get("fiscal_year")
    try:
        return int(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None


def _match_calculation_record(claim: Claim, records: list[dict]) -> dict | None:
    """The calculation record a typed CALCULATION claim refers to, if unambiguous."""
    if not claim.metric or claim.value is None:
        return None
    key = _metric_key(claim.metric)
    year = _period_year(claim.period)
    candidates = [
        record for record in records
        if _metric_key(str(record.get("metric_name", ""))) == key
        and (year is None or _record_year(record) in (None, year))
    ]
    if year is None and len(candidates) > 1:
        return None  # ambiguous metric without a period
    return candidates[0] if candidates else None


def _record_value_matches(claim: Claim, record: dict) -> bool:
    """Whether the claim's typed value agrees with a record within 1%."""
    record_value = record.get("value")
    if claim.value is None or record_value is None:
        return False
    try:
        record_value = float(record_value)
    except (TypeError, ValueError):
        return False
    claimed = claim.value
    claim_unit = (claim.unit or "").strip().lower()
    record_unit = str(record.get("unit") or "").strip().lower()
    if _is_percent_unit(claim_unit) and record_unit in RATIO_UNITS:
        claimed = claimed / 100
    elif claim_unit in RATIO_UNITS and _is_percent_unit(record_unit):
        claimed = claimed * 100
    tolerance = max(abs(record_value) * 0.01, 1e-9)
    return abs(claimed - record_value) <= tolerance


def _record_description(record: dict) -> str:
    """Human-readable record label for validation notes."""
    metric = record.get("metric_name", "calculation")
    year = _record_year(record)
    period = f" FY{year}" if year is not None else ""
    unit = str(record.get("unit") or "")
    try:
        shown = f"{float(record.get('value')):,.6g}"
    except (TypeError, ValueError):
        shown = str(record.get("value"))
    suffix = f" {unit}" if unit else ""
    return f"{metric}{period} = {shown}{suffix}"


def _entity_matches_title(entity: str, title: str) -> bool:
    """Case-insensitive entity/title comparison, tolerant of tickers."""
    entity_norm = _normalize_label(entity)
    title_norm = _normalize_label(title)
    if not entity_norm or not title_norm:
        return True
    if entity_norm in title_norm or title_norm in entity_norm:
        return True
    title_words = [word for word in title_norm.split() if len(word) >= 3]
    if not title_words:
        return True  # a generic title such as "10-K" carries no entity signal
    if any(word in entity_norm for word in title_words):
        return True
    # a ticker such as NVDA shares its prefix with "NVIDIA"
    compact = entity_norm.replace(" ", "")
    if len(compact) <= 5 and compact.isalpha():
        if any(word.startswith(compact[:2]) for word in title_words):
            return True
    return False


def _source_appropriateness_note(claim: Claim, sources: list[EvidenceSource]) -> str | None:
    """Note when a cited document page cannot be about the claimed entity/period."""
    claim_year = _period_year(claim.period)
    for source in sources:
        if source.kind != "document_page":
            continue
        if claim_year is not None and source.fiscal_year is not None \
                and source.fiscal_year != claim_year:
            return (f"source period FY{source.fiscal_year} does not match "
                    f"claim period {claim.period}")
        if claim.entity and source.document_title \
                and not _entity_matches_title(claim.entity, source.document_title):
            return (f"source title '{source.document_title}' does not match "
                    f"claim entity '{claim.entity}'")
    return None


def _metric_in_text(metric: str, text: str) -> bool:
    """Whether every word of the metric label appears in the text."""
    words = _metric_key(metric).split("_")
    text_words = set(_normalize_label(text).split())
    return bool(words) and all(word in text_words for word in words)


def _contradiction_note(claim: Claim, sources: list[EvidenceSource],
                        pool: list[tuple[float, bool]],
                        calc_values: list[float]) -> str | None:
    """Heuristic contradiction: the source names the metric with a different figure."""
    if not claim.metric or claim.value is None:
        return None
    value = claim.value
    percent = _is_percent_unit(claim.unit)
    if _number_supported(value, percent, pool, calc_values):
        return None  # the claimed figure is present, so nothing contradicts it
    for source in sources:
        if not _metric_in_text(claim.metric, source.text):
            continue
        for candidate, candidate_percent in extract_numbers(source.text):
            if _number_supported(candidate, candidate_percent, [(value, percent)], []):
                continue
            alternatives = [candidate]
            if candidate_percent:
                alternatives.append(candidate / 100)
            for alternative in alternatives:
                if value == 0:
                    continue
                delta = abs(alternative - value) / abs(value)
                if 0 < delta <= 0.5:
                    shown = f"{alternative:,.4g}{'%' if candidate_percent else ''}"
                    claimed = f"{value:,.4g}{'%' if percent else ''}"
                    return (f"Source text mentions '{claim.metric}' with {shown}, "
                            f"which differs from the claimed {claimed}.")
    return None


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
    calc_values: list[float] | None = None,
    calculation_records: list[dict] | None = None,
) -> dict:
    """Validate claims against cited evidence and deterministic calculations.

    ``calc_values`` keeps the original flat list of calculation results working.
    ``calculation_records`` adds structured {metric_name, fiscal_year, value,
    unit} records so a typed CALCULATION claim can be matched exactly and a
    disagreement can be marked contradictory instead of merely unverifiable.
    """
    flat_calcs = calc_values or []
    records = calculation_records or []
    summary = {"verified": 0, "unverifiable": 0, "unsupported": 0, "contradictory": 0,
               "claims": len(claims), "unsupported_claims": []}
    for claim in claims:
        resolved = [source_map[eid] for eid in claim.evidence_ids if eid in source_map]
        missing_ids = [eid for eid in claim.evidence_ids if eid not in source_map]
        numbers = extract_numbers(claim.text)
        if claim.value is not None:
            numbers.append((claim.value, _is_percent_unit(claim.unit)))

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
        unmatched = [n for n in numbers if not _number_supported(n[0], n[1], pool, flat_calcs)]

        record = _match_calculation_record(claim, records) \
            if claim.claim_type == "CALCULATION" else None
        record_match = record is not None and _record_value_matches(claim, record)
        record_mismatch = record is not None and not record_match
        source_issue = _source_appropriateness_note(claim, resolved)

        if claim.claim_type == "CHECK":
            status = "unverifiable"
            notes = "Claim is explicitly marked CHECK (requires verification)."
        elif record_mismatch:
            status = "contradictory"
            claimed = f"{claim.value:,.6g}{'%' if _is_percent_unit(claim.unit) else ''}"
            notes = (f"Claim value {claimed} contradicts calculation record "
                     f"{_record_description(record)}.")
        elif source_issue:
            status = "unverifiable"
            notes = source_issue
        elif record_match:
            status = "verified"
            notes = ""
        elif unmatched:
            contradiction = _contradiction_note(claim, resolved, pool, flat_calcs)
            if contradiction:
                status = "contradictory"
                notes = contradiction
            else:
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
