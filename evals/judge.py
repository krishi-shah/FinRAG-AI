"""LLM as judge with a written rubric (evals/rubric.md).

The judge runs on a different, cheaper model than the agent (Claude Sonnet 5.5 by default) and returns
structured scores with reasons. Before trusting it, calibrate it against human labels (evals/calibration.py).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from finrag.config import get_settings
from finrag.llm.claude import LLM

RUBRIC = (Path(__file__).parent / "rubric.md").read_text(encoding="utf-8")


class JudgeScores(BaseModel):
    correctness: int = Field(description="1 to 5, per the rubric")
    citation_support: int = Field(description="1 to 5, per the rubric")
    completeness: int = Field(description="1 to 5, per the rubric")
    refusal_appropriate: bool = Field(
        description="True if the system answered an answerable question or declined an unanswerable one."
    )
    reasons: str = Field(description="Two to four sentences explaining the scores, naming specific errors.")


def judge(
    llm: LLM,
    *,
    question: str,
    reference: str,
    answerable: bool,
    answer: str,
    citations: list[dict[str, Any]],
    calculations: list[dict[str, Any]],
) -> JudgeScores:
    sources = "\n\n".join(f"[{c['evidence_id']}] {c.get('snippet', '')}" for c in citations) or "(none)"
    calcs = (
        "\n".join(f"[{c['evidence_id']}] {c['expression']} = {c['result']}" for c in calculations) or "(none)"
    )
    prompt = (
        f"Question:\n{question}\n\n"
        f"Answerable from filings: {'yes' if answerable else 'no'}\n\n"
        f"Reference answer (written by a person; may round differently):\n{reference}\n\n"
        f"System answer:\n{answer}\n\n"
        f"Sources the system cited:\n{sources}\n\n"
        f"Calculations the system ran:\n{calcs}"
    )
    scores, _ = llm.structured(
        system=RUBRIC,
        messages=[{"role": "user", "content": prompt}],
        output_model=JudgeScores,
        effort="medium",
        name="judge",
        model=get_settings().judge_model,
    )
    for field in ("correctness", "citation_support", "completeness"):
        setattr(scores, field, max(1, min(5, getattr(scores, field))))
    return scores
