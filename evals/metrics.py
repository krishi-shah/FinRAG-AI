"""Deterministic metrics: no model in the loop, so they are cheap, exact and never drift."""

from __future__ import annotations

import math
import statistics
from collections import Counter
from collections.abc import Sequence
from typing import Any

from finrag.tools.numbers import extract_numbers, matches


def numeric_recall(answer: str, expected: Sequence[float]) -> float | None:
    """Share of expected figures that appear in the answer, allowing rounding and scale (billions vs raw)."""
    if not expected:
        return None
    shown = [n for n in extract_numbers(answer) if n.is_material or n.decimals > 0]
    found = sum(1 for e in expected if any(matches(s, float(e)) for s in shown))
    return found / len(expected)


def refusal_correct(answerable: bool, insufficient_evidence: bool) -> bool:
    """An unanswerable question should be declined; an answerable one should be answered."""
    return insufficient_evidence != answerable


def percentile(values: Sequence[float], p: float) -> float:
    if not values:
        return math.nan
    ordered = sorted(values)
    k = (len(ordered) - 1) * p / 100
    lo, hi = math.floor(k), math.ceil(k)
    return ordered[lo] if lo == hi else ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo)


def mean(values: Sequence[float | None]) -> float | None:
    clean = [v for v in values if v is not None and not (isinstance(v, float) and math.isnan(v))]
    return statistics.fmean(clean) if clean else None


def cohen_kappa(a: Sequence[Any], b: Sequence[Any]) -> float:
    """Agreement between two raters beyond chance (1 = perfect, 0 = chance)."""
    if len(a) != len(b) or not a:
        raise ValueError("ratings must be non empty and the same length")
    n = len(a)
    observed = sum(1 for x, y in zip(a, b, strict=True) if x == y) / n
    ca, cb = Counter(a), Counter(b)
    expected = sum(ca[k] * cb[k] for k in set(ca) | set(cb)) / (n * n)
    return 1.0 if expected == 1 else (observed - expected) / (1 - expected)


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate per question rows from run_eval into the report's headline numbers."""
    answerable = [r for r in rows if r["answerable"]]
    lat = [r["latency_ms"] for r in rows if r.get("latency_ms") is not None]
    out: dict[str, Any] = {
        "n": len(rows),
        "errors": sum(1 for r in rows if r.get("error")),
        "numeric_recall": mean([r.get("numeric_recall") for r in answerable]),
        "refusal_accuracy": mean([1.0 if r.get("refusal_correct") else 0.0 for r in rows]),
        "verified_rate": mean([1.0 if r.get("verified") else 0.0 for r in rows]),
        "citations_per_answer": mean([float(r.get("n_citations", 0)) for r in answerable]),
        "tool_calls_per_answer": mean([float(r.get("tool_calls", 0)) for r in rows]),
        "latency_p50_ms": percentile(lat, 50),
        "latency_p95_ms": percentile(lat, 95),
        "cost_per_answer_usd": mean([r.get("cost_usd") for r in rows]),
    }
    for key in ("faithfulness", "context_precision", "context_recall", "factual_correctness"):
        out[f"ragas_{key}"] = mean([r.get("ragas", {}).get(key) for r in answerable])
    for key in ("correctness", "citation_support", "completeness"):
        out[f"judge_{key}"] = mean([r.get("judge", {}).get(key) for r in rows])
    by_cat: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_cat.setdefault(r["category"], []).append(r)
    out["by_category"] = {
        c: {
            "n": len(rs),
            "numeric_recall": mean([r.get("numeric_recall") for r in rs]),
            "judge_correctness": mean([r.get("judge", {}).get("correctness") for r in rs]),
        }
        for c, rs in sorted(by_cat.items())
    }
    return out
