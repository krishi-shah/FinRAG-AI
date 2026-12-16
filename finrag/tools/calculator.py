"""Safe arithmetic for the agent. The LLM never does math in its head: it calls this tool, and every input
must name the evidence it came from and match a number in that evidence."""

from __future__ import annotations

import math
from typing import Any

from simpleeval import EvalWithCompoundTypes, InvalidExpression

from finrag.tools.evidence import EvidenceStore, add_evidence, next_calc_id
from finrag.tools.numbers import ParsedNumber, supported_by


class CalculationError(ValueError):
    pass


def pct_change(old: float, new: float) -> float:
    """Percent change from old to new, in percent (for example 12.5 for +12.5%)."""
    if old == 0:
        raise CalculationError("pct_change: old value is zero")
    return (new - old) / abs(old) * 100.0


def cagr(start: float, end: float, years: float) -> float:
    """Compound annual growth rate, in percent."""
    if start <= 0 or end <= 0 or years <= 0:
        raise CalculationError("cagr: start, end and years must be positive")
    return ((end / start) ** (1.0 / years) - 1.0) * 100.0


def margin(part: float, whole: float) -> float:
    """part / whole in percent, for gross, operating or net margin."""
    if whole == 0:
        raise CalculationError("margin: whole is zero")
    return part / whole * 100.0


def ratio(a: float, b: float) -> float:
    if b == 0:
        raise CalculationError("ratio: denominator is zero")
    return a / b


FUNCTIONS = {
    "pct_change": pct_change,
    "cagr": cagr,
    "margin": margin,
    "ratio": ratio,
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
    "sum": sum,
    "sqrt": math.sqrt,
}


def evaluate(expression: str, variables: dict[str, float]) -> float:
    evaluator = EvalWithCompoundTypes(names=dict(variables), functions=FUNCTIONS)
    try:
        result = evaluator.eval(expression)
    except CalculationError:
        raise
    except (InvalidExpression, SyntaxError, TypeError, ZeroDivisionError, KeyError, NameError) as e:
        raise CalculationError(f"could not evaluate {expression!r}: {e}") from e
    except Exception as e:  # simpleeval raises its own family of errors
        raise CalculationError(f"could not evaluate {expression!r}: {e}") from e
    if isinstance(result, bool) or not isinstance(result, (int, float)):
        raise CalculationError(f"expression must produce a number, got {type(result).__name__}")
    if math.isnan(result) or math.isinf(result):
        raise CalculationError("result is not a finite number")
    return float(result)


def _input_supported(value: float, evidence_text: str) -> bool:
    shown = ParsedNumber(
        value=value, raw=str(value), decimals=_decimals(value), scale=1.0, is_percent=False, is_currency=False
    )
    # Inputs must be copied exactly (up to a power of a thousand), so the tolerance is tight.
    return supported_by(shown, [evidence_text], rel_tol=1e-6)


def _decimals(value: float) -> int:
    s = repr(float(value))
    if "e" in s or "." not in s:
        return 0
    frac = s.split(".")[1].rstrip("0")
    return len(frac)


def run_calculation(
    store: EvidenceStore, expression: str, variables: list[dict[str, Any]]
) -> tuple[str, float]:
    """Check inputs against their evidence, evaluate, and record the result as new evidence. Returns (id, result)."""
    names: dict[str, float] = {}
    trail: list[str] = []
    for v in variables:
        name, value, ev_id = v["name"], float(v["value"]), v["evidence_id"]
        if not name.isidentifier():
            raise CalculationError(f"variable name {name!r} is not a valid identifier")
        ev = store.get(ev_id)
        if ev is None:
            raise CalculationError(f"evidence {ev_id} does not exist; search or look up the number first")
        if ev["kind"] != "calc" and not _input_supported(value, ev["text"]):
            raise CalculationError(
                f"value {value} for {name} does not appear in evidence {ev_id}; copy the number exactly as reported "
                "(you may scale by thousands, millions or billions)"
            )
        if ev["kind"] == "calc" and abs(float(ev["source"]["result"]) - value) > 1e-9 * max(1.0, abs(value)):
            raise CalculationError(f"value {value} for {name} does not equal the result of {ev_id}")
        names[name] = value
        trail.append(f"{name}={value:g} [{ev_id}]")

    result = evaluate(expression, names)
    calc_id = next_calc_id(store)
    text = f"{expression} with {', '.join(trail) or 'no variables'} = {result:.6g}"
    add_evidence(
        store,
        calc_id,
        "calc",
        text,
        {
            "expression": expression,
            "variables": variables,
            "result": result,
            "input_evidence_ids": [v["evidence_id"] for v in variables],
        },
    )
    return calc_id, result
