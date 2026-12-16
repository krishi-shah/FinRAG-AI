from __future__ import annotations

from typing import Any, TypedDict

from finrag.tools.evidence import EvidenceStore


class AgentState(TypedDict, total=False):
    question: str
    plan: dict[str, Any] | None
    messages: list[dict[str, Any]]  # the tool loop conversation, append only (thinking blocks kept verbatim)
    evidence: EvidenceStore
    iterations: int
    tool_calls: int
    agent_notes: str
    draft: dict[str, Any] | None  # FinAnswer as a dict
    verify_errors: list[str]
    synth_attempts: int
    verified: bool
    usage: list[dict[str, Any]]  # one entry per LLM call: node, model, tokens, estimated cost
    error: str | None
