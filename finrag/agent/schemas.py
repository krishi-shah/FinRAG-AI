"""Structured output schemas for the planner and the final answer, and the API's answer payload."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class SubQuestion(BaseModel):
    question: str
    tickers: list[str] = Field(description="Stock tickers involved, upper case.")
    fiscal_years: list[int] = Field(description="Fiscal years involved; empty if not stated.")
    needs_calculation: bool


class Plan(BaseModel):
    subquestions: list[SubQuestion]
    answerable_from_filings: bool = Field(
        description="False for questions SEC filings cannot answer, such as predictions, stock prices or advice."
    )
    notes: str = Field(
        description="Ambiguities to resolve, for example which fiscal year end the company uses."
    )


class Claim(BaseModel):
    text: str = Field(
        description="One factual statement from the answer, with its numbers as written in the answer."
    )
    evidence_ids: list[str] = Field(description="Evidence ids (C#, F#, K#) that support this claim.")


class Quote(BaseModel):
    evidence_id: str
    quote: str = Field(description="A short span copied exactly from that evidence.")


class FinAnswer(BaseModel):
    answer: str = Field(description="The answer in markdown, citing evidence inline like [F12] or [C3456].")
    claims: list[Claim]
    quotes: list[Quote]
    insufficient_evidence: bool
    confidence: Literal["high", "medium", "low"]


class Citation(BaseModel):
    evidence_id: str
    kind: str
    ticker: str | None = None
    form: str | None = None
    fiscal_year: int | None = None
    fiscal_period: str | None = None
    section: str | None = None
    accession: str | None = None
    url: str | None = None
    quote: str | None = None
    snippet: str


class Calculation(BaseModel):
    evidence_id: str
    expression: str
    inputs: list[dict[str, Any]]
    result: float


class AnswerPayload(BaseModel):
    question: str
    answer: str
    claims: list[Claim]
    citations: list[Citation]
    calculations: list[Calculation]
    insufficient_evidence: bool
    confidence: str
    verified: bool
    verification_errors: list[str]
    tool_calls: int
    cost_usd: float
    latency_ms: int
    trace_id: str | None = None
    retrieved_contexts: list[str] = Field(
        default_factory=list, description="Text of every chunk the agent saw (for evals)."
    )
