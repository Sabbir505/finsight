from app.services import calculations


def test_growth_basic():
    r = calculations.growth(120, 100)
    assert r.status == "valid"
    assert r.value == 0.2


def test_growth_zero_denominator_is_undefined_not_infinity():
    r = calculations.growth(50, 0)
    assert r.status == "undefined"
    assert r.value is None


def test_growth_missing_input():
    assert calculations.growth(None, 10).status == "missing_input"
    assert calculations.growth(10, None).status == "missing_input"


def test_growth_negative_previous_uses_abs_base():
    r = calculations.growth(50, -100)
    assert r.status == "valid"
    assert r.value == 1.5
    assert "negative" in r.note


def test_margin_normal_and_zero_revenue():
    assert calculations.gross_margin(80, 100).value == 0.8
    r = calculations.gross_margin(80, 0)
    assert r.status == "undefined"
    assert r.value is None


def test_margin_negative_revenue_flagged():
    r = calculations.operating_margin(-5, -100)
    assert r.value == 0.05
    assert "negative" in r.note


def test_current_ratio():
    assert calculations.current_ratio(200, 100).value == 2.0
    assert calculations.current_ratio(200, 0).status == "undefined"


def test_debt_to_equity_negative_equity_note():
    r = calculations.debt_to_equity(100, -50)
    assert r.value == -2.0
    assert "not meaningful" in r.note


def test_free_cash_flow():
    r = calculations.free_cash_flow(500, 200)
    assert r.value == 300
    assert calculations.free_cash_flow(None, 200).status == "missing_input"


def test_cagr():
    r = calculations.cagr(100, 400, 2)
    assert r.status == "valid"
    assert abs(r.value - 1.0) < 1e-9


def test_cagr_invalid_cases():
    assert calculations.cagr(0, 400, 2).status == "undefined"
    assert calculations.cagr(-100, 400, 2).status == "undefined"
    assert calculations.cagr(100, 400, 0).status == "undefined"
    assert calculations.cagr(None, 400, 2).status == "missing_input"


def test_yoy_growth_series():
    series = calculations.yoy_growth_series([(2022, 100), (2023, 150), (2024, 120)])
    assert [item["fiscal_year"] for item in series] == [2023, 2024]
    assert abs(series[0]["value"] - 0.5) < 1e-9
    assert abs(series[1]["value"] + 0.2) < 1e-9


def test_check_periods_compatible():
    assert calculations.check_periods_compatible("FY", "FY")
    assert calculations.check_periods_compatible("Q1", "Q2")
    assert not calculations.check_periods_compatible("FY", "Q2")


def test_normalize_capex():
    assert calculations.normalize_capex(-123) == 123
    assert calculations.normalize_capex(None) is None
