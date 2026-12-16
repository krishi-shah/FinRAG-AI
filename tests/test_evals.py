import json
from pathlib import Path

import pytest

from evals import run_eval
from evals.judge import JudgeScores
from evals.metrics import cohen_kappa, numeric_recall, refusal_correct, summarize
from tests.test_graph import GOOD, make_agent


def test_numeric_recall_tolerates_rounding_and_scale():
    answer = "Revenue was $383.3 billion in FY2023, down 2.8% from $394.3 billion."
    assert numeric_recall(answer, [383285e6, 394328e6, -2.8004604]) == 1.0
    assert numeric_recall(answer, [383285e6, 85200e6]) == 0.5
    assert numeric_recall(answer, []) is None


def test_refusal_correct():
    assert refusal_correct(answerable=True, insufficient_evidence=False)
    assert refusal_correct(answerable=False, insufficient_evidence=True)
    assert not refusal_correct(answerable=False, insufficient_evidence=False)


def test_cohen_kappa():
    assert cohen_kappa([1, 1, 0, 0], [1, 1, 0, 0]) == 1.0
    assert cohen_kappa([1, 0, 1, 0], [0, 1, 0, 1]) == -1.0
    assert abs(cohen_kappa([5, 4, 3, 5, 2, 4], [5, 4, 3, 4, 2, 4]) - 0.769) < 0.01
    with pytest.raises(ValueError):
        cohen_kappa([], [])


def test_datasets_are_well_formed():
    required = {"id", "question", "reference", "category", "tickers", "expected_numbers", "answerable"}
    ids = set()
    for path in Path("evals/datasets").glob("*.jsonl"):
        if path.name == "retrieval.jsonl":
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            item = json.loads(line)
            assert required <= set(item), (path.name, item.get("id"))
            assert item["id"] not in ids
            ids.add(item["id"])
            if not item["answerable"]:
                assert item["expected_numbers"] == []


def test_evaluate_item_scores_an_answer():
    agent, _ = make_agent([GOOD])
    judge_llm, _ = make_agent([])
    scores = JudgeScores(
        correctness=5, citation_support=5, completeness=4, refusal_appropriate=True, reasons="ok"
    )
    judge_llm = type("J", (), {"structured": lambda self, **kw: (scores, None)})()
    item = {
        "id": "x",
        "question": "How did Apple's revenue change?",
        "category": "calculation",
        "answerable": True,
        "reference": "down 2.8%",
        "expected_numbers": [383285e6, -2.80046],
    }
    row = run_eval.evaluate_item(agent, item, judge_llm, None)
    assert row["numeric_recall"] == 1.0 and row["verified"] and row["refusal_correct"]
    assert row["judge"]["correctness"] == 5
    summary = summarize([row])
    assert summary["judge_correctness"] == 5 and summary["by_category"]["calculation"]["n"] == 1


def test_threshold_gate(tmp_path):
    path = tmp_path / "t.yaml"
    path.write_text("smoke:\n  numeric_recall: {min: 0.8}\n  latency_p95_ms: {max: 1000}\n")
    assert run_eval.check_thresholds({"numeric_recall": 0.9, "latency_p95_ms": 500}, "smoke", path) == []
    fails = run_eval.check_thresholds({"numeric_recall": 0.5, "latency_p95_ms": 5000}, "smoke", path)
    assert len(fails) == 2


def test_settings_overrides():
    s = run_eval._settings_with_overrides(
        ["search_mode=dense", "disabled_tools=calculate,get_xbrl_fact", "max_agent_iterations=3"]
    )
    assert (
        s.search_mode == "dense"
        and s.disabled_tools == ["calculate", "get_xbrl_fact"]
        and s.max_agent_iterations == 3
    )


def test_ragas_adapter_uses_structured_outputs():
    pytest.importorskip("ragas")
    from pydantic import BaseModel

    from evals.ragas_suite import make_ragas_llm

    class Out(BaseModel):
        verdict: int

    calls = []

    class Fake:
        def structured(self, **kw):
            calls.append(kw)
            return Out(verdict=1), None

    llm = make_ragas_llm(Fake())
    assert llm.generate("prompt", Out).verdict == 1
    assert calls[0]["output_model"] is Out and "temperature" not in calls[0]


def test_financebench_conversion():
    from evals.financebench import convert

    rows = [
        {
            "financebench_id": "id_1",
            "company": "Apple",
            "question": "Q?",
            "answer": "$383.3 billion",
            "question_type": "metrics-generated",
            "doc_name": "APPLE_2023_10K",
        },
        {"financebench_id": "id_2", "company": "Boeing", "question": "Q2?", "answer": "n/a"},
    ]
    items = convert(rows, {"AAPL"})
    assert len(items) == 1 and items[0]["tickers"] == ["AAPL"] and items[0]["expected_numbers"] == [383.3e9]


def test_database_url_from_parts():
    from finrag.config import Settings

    s = Settings(db_host="db.example.internal", db_user="finrag", db_password="p@ss/word", db_name="finrag")
    assert (
        s.database_url
        == "postgresql+psycopg://finrag:p%40ss%2Fword@db.example.internal:5432/finrag?sslmode=require"
    )


def test_report_can_contain_any_character(tmp_path, monkeypatch):
    """Windows defaults to a legacy encoding that cannot write symbols models use, such as an approximately sign."""
    import io

    from evals.run_eval import write_report
    from finrag.config import Settings

    real = io.text_encoding
    monkeypatch.setattr(io, "text_encoding", lambda enc, *a: "cp1252" if enc is None else real(enc, *a))
    row = {"id": "x", "judge": {"correctness": 5, "reasons": "0.2531 ≈ 25.3%"}}
    write_report(tmp_path, "t", Settings(_env_file=None), {"by_category": {}}, [row], [])
    assert "≈" in (tmp_path / "report.md").read_text(encoding="utf-8")
