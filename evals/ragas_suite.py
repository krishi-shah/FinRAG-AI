"""RAGAS metrics, run through Claude with native structured outputs.

RAGAS's built in Anthropic adapter (via instructor) forces a tool call and sends temperature, and current Claude
models reject both. This adapter implements RAGAS's LLM interface on top of our Claude client instead.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from finrag.config import get_settings
from finrag.llm.claude import LLM

log = logging.getLogger(__name__)


def make_ragas_llm(llm: LLM):
    from ragas.llms.base import InstructorBaseRagasLLM

    model = get_settings().judge_model

    class ClaudeRagasLLM(InstructorBaseRagasLLM):
        def generate(self, prompt: str, response_model):  # type: ignore[override]
            parsed, _ = llm.structured(
                system="Follow the instructions exactly and answer in the requested format.",
                messages=[{"role": "user", "content": prompt}],
                output_model=response_model,
                effort="low",
                name="ragas",
                model=model,
            )
            return parsed

        async def agenerate(self, prompt: str, response_model):  # type: ignore[override]
            return await asyncio.to_thread(self.generate, prompt, response_model)

    return ClaudeRagasLLM()


class RagasSuite:
    def __init__(self, llm: LLM):
        from ragas.metrics.collections import (
            ContextPrecision,
            ContextRecall,
            FactualCorrectness,
            Faithfulness,
        )

        rl = make_ragas_llm(llm)
        self.faithfulness = Faithfulness(llm=rl)
        self.context_precision = ContextPrecision(llm=rl)
        self.context_recall = ContextRecall(llm=rl)
        self.factual_correctness = FactualCorrectness(llm=rl)

    def score(self, *, question: str, answer: str, contexts: list[str], reference: str) -> dict[str, Any]:
        return asyncio.run(self._score(question, answer, contexts, reference))

    async def _score(self, question: str, answer: str, contexts: list[str], reference: str) -> dict[str, Any]:
        # Calculation results and XBRL facts are evidence too; RAGAS only sees retrieved text, so keep contexts
        # bounded and include them when present.
        contexts = contexts[:20] or ["(no context retrieved)"]
        out: dict[str, Any] = {}
        jobs = {
            "faithfulness": self.faithfulness.ascore(
                user_input=question, response=answer, retrieved_contexts=contexts
            ),
            "context_precision": self.context_precision.ascore(
                user_input=question, reference=reference, retrieved_contexts=contexts
            ),
            "context_recall": self.context_recall.ascore(
                user_input=question, retrieved_contexts=contexts, reference=reference
            ),
            "factual_correctness": self.factual_correctness.ascore(response=answer, reference=reference),
        }
        results = await asyncio.gather(*jobs.values(), return_exceptions=True)
        for name, res in zip(jobs, results, strict=True):
            if isinstance(res, BaseException):
                log.warning("ragas %s failed: %s", name, res)
                out[name] = None
            else:
                out[name] = float(res.value) if res.value is not None else None
        return out
