import math

import pytest
from hypothesis import given
from hypothesis import strategies as st

from finrag.tools.calculator import CalculationError, cagr, evaluate, margin, pct_change, run_calculation
from finrag.tools.evidence import add_evidence

finite = st.floats(min_value=1e-3, max_value=1e12, allow_nan=False, allow_infinity=False)


@given(finite, finite)
def test_pct_change_round_trips(old, new):
    # Tolerance is relative to the larger value, since a big drop cancels most digits.
    assert math.isclose(
        old * (1 + pct_change(old, new) / 100), new, rel_tol=1e-9, abs_tol=1e-9 * max(old, new)
    )


@given(finite, finite, st.integers(min_value=1, max_value=30))
def test_cagr_compounds_back(start, end, years):
    assert math.isclose(
        start * (1 + cagr(start, end, years) / 100) ** years,
        end,
        rel_tol=1e-6,
        abs_tol=1e-9 * max(start, end),
    )


@given(finite, finite)
def test_margin_is_a_percentage(part, whole):
    assert math.isclose(margin(part, whole), part / whole * 100)


def test_rejects_unsafe_expressions():
    for expr in ["__import__('os').system('ls')", "open('x')", "[].__class__", "a.__dict__"]:
        with pytest.raises(CalculationError):
            evaluate(expr, {"a": 1.0})


def test_zero_division_is_an_error():
    with pytest.raises(CalculationError):
        evaluate("pct_change(0, 5)", {})
    with pytest.raises(CalculationError):
        evaluate("a / 0", {"a": 1.0})


def _store():
    store = {}
    add_evidence(store, "F1", "fact", "AAPL Revenue fiscal year 2023 FY: 383,285,000,000 USD", {})
    add_evidence(store, "F2", "fact", "AAPL Revenue fiscal year 2022 FY: 394,328,000,000 USD", {})
    add_evidence(store, "C9", "chunk", "| Total net sales | $383,285 | (3)% | $394,328 |", {})
    return store


def test_run_calculation_records_evidence():
    store = _store()
    calc_id, result = run_calculation(
        store,
        "pct_change(r22, r23)",
        [
            {"name": "r22", "value": 394328e6, "evidence_id": "F2"},
            {"name": "r23", "value": 383285e6, "evidence_id": "F1"},
        ],
    )
    assert calc_id == "K1"
    assert math.isclose(result, -2.80046, rel_tol=1e-5)  # (383,285 - 394,328) / 394,328
    assert store["K1"]["source"]["input_evidence_ids"] == ["F2", "F1"]


def test_inputs_may_be_rescaled_but_not_invented():
    store = _store()
    # 383,285 in a "millions" table may be passed as 383285 or 383.285e9
    run_calculation(store, "a", [{"name": "a", "value": 383285, "evidence_id": "C9"}])
    run_calculation(store, "a", [{"name": "a", "value": 383.285e9, "evidence_id": "C9"}])
    with pytest.raises(CalculationError, match="does not appear"):
        run_calculation(store, "a", [{"name": "a", "value": 383000, "evidence_id": "C9"}])
    with pytest.raises(CalculationError, match="does not exist"):
        run_calculation(store, "a", [{"name": "a", "value": 1, "evidence_id": "F404"}])


def test_calculations_can_chain():
    store = _store()
    k1, diff = run_calculation(
        store,
        "b - a",
        [
            {"name": "a", "value": 383285e6, "evidence_id": "F1"},
            {"name": "b", "value": 394328e6, "evidence_id": "F2"},
        ],
    )
    k2, billions = run_calculation(store, "d / 1e9", [{"name": "d", "value": diff, "evidence_id": k1}])
    assert k2 == "K2" and math.isclose(billions, 11.043)
    with pytest.raises(CalculationError, match="does not equal"):
        run_calculation(store, "d", [{"name": "d", "value": diff + 1e6, "evidence_id": k1}])
