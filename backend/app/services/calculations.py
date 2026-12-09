"""Deterministic financial calculations.

The LLM is never trusted to do arithmetic. Every calculation returns a
structured record with the formula, inputs, and a validity status so the
result can be stored and audited in ``calculation_records``.

Edge cases are explicit:
  * missing inputs          -> status "missing_input"
  * zero denominator        -> status "undefined" (value None)
  * negative denominators   -> computed, but flagged in notes where the
                              ratio is not meaningful (e.g. margin on
                              negative revenue)
  * mixed fiscal periods    -> rejected by ``check_periods_compatible``
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from typing import Sequence


@dataclass
class CalculationResult:
    metric_name: str
    formula: str
    inputs: dict
    value: float | None
    unit: str
    status: str  # valid | undefined | missing_input | incompatible_periods
    note: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def _finish(metric: str, formula: str, inputs: dict, value: float | None,
            unit: str, status: str = "valid", note: str = "") -> CalculationResult:
    return CalculationResult(metric, formula, inputs, value, unit, status, note)


def _ratio(numerator: float | None, denominator: float | None) -> tuple[float | None, str, str]:
    if numerator is None or denominator is None:
        return None, "missing_input", "one or more inputs are missing"
    if denominator == 0:
        return None, "undefined", "denominator is zero"
    value = numerator / denominator
    note = ""
    if denominator < 0:
        note = "denominator is negative; the ratio is not economically meaningful"
    return value, "valid", note


def growth(current: float | None, previous: float | None) -> CalculationResult:
    inputs = {"current": current, "previous": previous}
    if current is None or previous is None:
        return _finish("growth", "(current - previous) / previous", inputs, None, "ratio", "missing_input")
    if previous == 0:
        return _finish("growth", "(current - previous) / previous", inputs, None, "ratio", "undefined", "previous value is zero")
    value = (current - previous) / abs(previous)
    note = "previous value is negative; growth uses |previous| as base" if previous < 0 else ""
    return _finish("growth", "(current - previous) / |previous|", inputs, value, "ratio", "valid", note)


def margin(profit: float | None, revenue: float | None, name: str = "margin") -> CalculationResult:
    inputs = {"profit": profit, "revenue": revenue}
    value, status, note = _ratio(profit, revenue)
    return _finish(name, f"{name} = profit / revenue", inputs, value, "ratio", status, note)


def gross_margin(gross_profit: float | None, revenue: float | None) -> CalculationResult:
    return margin(gross_profit, revenue, "gross_margin")


def operating_margin(operating_income: float | None, revenue: float | None) -> CalculationResult:
    return margin(operating_income, revenue, "operating_margin")


def net_margin(net_income: float | None, revenue: float | None) -> CalculationResult:
    return margin(net_income, revenue, "net_margin")


def current_ratio(current_assets: float | None, current_liabilities: float | None) -> CalculationResult:
    inputs = {"current_assets": current_assets, "current_liabilities": current_liabilities}
    value, status, note = _ratio(current_assets, current_liabilities)
    return _finish("current_ratio", "current_assets / current_liabilities", inputs, value, "ratio", status, note)


def debt_to_equity(total_debt: float | None, equity: float | None) -> CalculationResult:
    inputs = {"total_debt": total_debt, "equity": equity}
    value, status, note = _ratio(total_debt, equity)
    if equity is not None and equity < 0:
        note = "shareholders' equity is negative; leverage ratio is not meaningful"
    return _finish("debt_to_equity", "total_debt / shareholders_equity", inputs, value, "ratio", status, note)


def free_cash_flow(operating_cash_flow: float | None, capex: float | None) -> CalculationResult:
    inputs = {"operating_cash_flow": operating_cash_flow, "capex": capex}
    if operating_cash_flow is None or capex is None:
        return _finish("free_cash_flow", "operating_cash_flow - capex", inputs, None, "USD", "missing_input")
    # capex is stored as a positive spend figure.
    return _finish("free_cash_flow", "operating_cash_flow - capex", inputs, operating_cash_flow - capex, "USD")


def fcf_margin(fcf: float | None, revenue: float | None) -> CalculationResult:
    inputs = {"free_cash_flow": fcf, "revenue": revenue}
    value, status, note = _ratio(fcf, revenue)
    return _finish("fcf_margin", "free_cash_flow / revenue", inputs, value, "ratio", status, note)


def cagr(begin: float | None, end: float | None, years: int | None) -> CalculationResult:
    inputs = {"begin": begin, "end": end, "years": years}
    if begin is None or end is None or years is None:
        return _finish("cagr", "(end/begin)^(1/years) - 1", inputs, None, "ratio", "missing_input")
    if years <= 0:
        return _finish("cagr", "(end/begin)^(1/years) - 1", inputs, None, "ratio", "undefined", "years must be positive")
    if begin == 0:
        return _finish("cagr", "(end/begin)^(1/years) - 1", inputs, None, "ratio", "undefined", "begin value is zero")
    if begin < 0 or end < 0:
        return _finish("cagr", "(end/begin)^(1/years) - 1", inputs, None, "ratio", "undefined", "CAGR is undefined for negative values")
    value = (end / begin) ** (1.0 / years) - 1.0
    return _finish("cagr", "(end/begin)^(1/years) - 1", inputs, value, "ratio")


def yoy_growth_series(values: Sequence[tuple[int, float]]) -> list[dict]:
    """Growth between consecutive fiscal years of annual values."""
    ordered = sorted(values, key=lambda item: item[0])
    out = []
    for (prev_year, prev), (year, cur) in zip(ordered, ordered[1:]):
        result = growth(cur, prev)
        out.append({
            "fiscal_year": year,
            "previous_year": prev_year,
            "value": result.value,
            "status": result.status,
            "note": result.note,
        })
    return out


def check_periods_compatible(a_period: str, b_period: str) -> bool:
    """Refuse to mix quarterly and annual figures without transformation."""
    annual = {"FY"}
    a_annual = a_period in annual
    b_annual = b_period in annual
    return a_annual == b_annual


def normalize_capex(raw: float | None) -> float | None:
    """Capex is stored as a positive spend figure regardless of sign convention."""
    if raw is None:
        return None
    return abs(raw)


def serialize_inputs(inputs: dict) -> str:
    return json.dumps(inputs, default=str, sort_keys=True)
