"""Test doubles: a scripted LLM and an in memory repository, so the graph runs without AWS or a database."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from finrag.db.repository import FactRow, FilingInfo, SearchFilters, SearchHit
from finrag.llm.claude import LLMResponse


def tool_use(id_: str, name: str, **args: Any) -> dict[str, Any]:
    return {"type": "tool_use", "id": id_, "name": name, "input": args}


def text(t: str) -> dict[str, Any]:
    return {"type": "text", "text": t}


class ScriptedLLM:
    """tool_step returns the scripted turns in order; structured() calls a builder per output model name,
    which receives the request messages so it can respond to what the graph sent."""

    def __init__(
        self, turns: list[list[dict[str, Any]]], builders: dict[str, Callable[[list[dict[str, Any]]], Any]]
    ):
        self.turns = list(turns)
        self.builders = builders
        self.calls: list[tuple[str, Any]] = []

    def tool_step(self, *, system, messages, tools, effort, name):
        self.calls.append((name, messages))
        content = self.turns.pop(0) if self.turns else [text("done")]
        stop = "tool_use" if any(b["type"] == "tool_use" for b in content) else "end_turn"
        return LLMResponse(
            content=content,
            stop_reason=stop,
            model="anthropic.claude-opus-5-5",
            usage={"input_tokens": 1000, "output_tokens": 100},
        )

    def structured(self, *, system, messages, output_model, effort, name, model=None):
        self.calls.append((name, messages))
        obj = self.builders[output_model.__name__](messages)
        return obj, LLMResponse(
            content=[text(obj.model_dump_json())],
            stop_reason="end_turn",
            model="anthropic.claude-opus-5-5",
            usage={"input_tokens": 2000, "output_tokens": 300},
        )


class MemoryRepository:
    def __init__(self, hits: list[SearchHit], facts: list[FactRow]):
        self.hits = hits
        self.facts = facts

    def hybrid_search(
        self, query, query_embedding, filters: SearchFilters, *, candidates, top_k, rrf_k, mode="hybrid"
    ):
        out = [h for h in self.hits if not filters.ticker or h.ticker == filters.ticker.upper()]
        return out[:top_k]

    def list_filings(self, ticker, form=None, limit=20):
        return [
            FilingInfo(
                "0000320193-23-000106",
                "AAPL",
                "Apple Inc.",
                "10-K",
                2023,
                "FY",
                None,
                __import__("datetime").date(2023, 11, 3),
                "https://example.invalid",
                5,
            )
        ]

    def get_facts(self, ticker, concept, fiscal_year=None, fiscal_period=None):
        return [
            f
            for f in self.facts
            if f.concept == concept and (fiscal_year is None or f.fiscal_year == fiscal_year)
        ]

    def find_concepts(self, ticker, keyword, limit=15):
        return [(f.concept, f.label, f.unit) for f in self.facts if keyword.lower() in f.concept.lower()][
            :limit
        ]
