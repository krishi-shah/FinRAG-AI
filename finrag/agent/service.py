"""FinRAGAgent: wires the graph to its dependencies and turns a final state into the API answer payload."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Iterator
from typing import Any, cast

from finrag.agent.graph import build_graph
from finrag.agent.nodes import Nodes
from finrag.agent.schemas import AnswerPayload, Calculation, Citation, FinAnswer
from finrag.agent.state import AgentState
from finrag.agent.verify import cited_ids
from finrag.config import Settings, get_settings
from finrag.llm.claude import LLM, LLMRefusalError
from finrag.observability import tracing
from finrag.tools.evidence import EvidenceStore
from finrag.tools.registry import ToolRunner

log = logging.getLogger(__name__)


def _initial_state(question: str) -> AgentState:
    return {
        "question": question,
        "plan": None,
        "messages": [],
        "evidence": {},
        "iterations": 0,
        "tool_calls": 0,
        "agent_notes": "",
        "draft": None,
        "verify_errors": [],
        "synth_attempts": 0,
        "verified": False,
        "usage": [],
        "error": None,
    }


def build_payload(question: str, state: AgentState, latency_ms: int, trace_id: str | None) -> AnswerPayload:
    store: EvidenceStore = state.get("evidence", {})
    draft = FinAnswer.model_validate(state["draft"]) if state.get("draft") else None
    if draft is None:
        draft = FinAnswer(
            answer=state.get("error") or "No answer was produced.",
            claims=[],
            quotes=[],
            insufficient_evidence=True,
            confidence="low",
        )

    ids: list[str] = []
    for i in (
        cited_ids(draft.answer)
        + [i for c in draft.claims for i in c.evidence_ids]
        + [q.evidence_id for q in draft.quotes]
    ):
        if i not in ids and i in store:
            ids.append(i)
    # Calculations pull in the evidence their inputs came from, so the trail is complete.
    for i in list(ids):
        if store[i]["kind"] == "calc":
            for j in store[i]["source"]["input_evidence_ids"]:
                if j not in ids and j in store:
                    ids.append(j)

    quotes = {q.evidence_id: q.quote for q in draft.quotes}
    citations, calculations = [], []
    for i in ids:
        ev = store[i]
        src = ev["source"]
        if ev["kind"] == "calc":
            calculations.append(
                Calculation(
                    evidence_id=i, expression=src["expression"], inputs=src["variables"], result=src["result"]
                )
            )
            continue
        citations.append(
            Citation(
                evidence_id=i,
                kind=ev["kind"],
                ticker=src.get("ticker"),
                form=src.get("form"),
                fiscal_year=src.get("fiscal_year"),
                fiscal_period=src.get("fiscal_period"),
                section=src.get("section"),
                accession=src.get("accession"),
                url=src.get("url"),
                quote=quotes.get(i),
                snippet=ev["text"][:600],
            )
        )

    return AnswerPayload(
        question=question,
        answer=draft.answer,
        claims=draft.claims,
        citations=citations,
        calculations=calculations,
        insufficient_evidence=draft.insufficient_evidence,
        confidence=draft.confidence,
        verified=bool(state.get("verified")),
        verification_errors=state.get("verify_errors", []),
        tool_calls=state.get("tool_calls", 0),
        cost_usd=round(sum(u.get("cost_usd", 0.0) for u in state.get("usage", [])), 6),
        latency_ms=latency_ms,
        trace_id=trace_id,
        retrieved_contexts=[ev["text"] for ev in store.values() if ev["kind"] == "chunk"],
    )


class FinRAGAgent:
    def __init__(
        self, llm: LLM, tools: ToolRunner, settings: Settings | None = None, checkpointer: Any = None
    ):
        self.settings = settings or get_settings()
        self.graph = build_graph(Nodes(llm, tools, self.settings), checkpointer=checkpointer)
        self._checkpointed = checkpointer is not None

    def _config(self, thread_id: str | None) -> dict[str, Any]:
        cfg: dict[str, Any] = {
            "callbacks": tracing.langchain_callbacks(),
            "recursion_limit": 4 * self.settings.max_agent_iterations + 10,
        }
        if self._checkpointed:
            cfg["configurable"] = {"thread_id": thread_id or str(uuid.uuid4())}
        return cfg

    def ask(
        self,
        question: str,
        *,
        thread_id: str | None = None,
        user_id: str | None = None,
        tags: list[str] | None = None,
    ) -> AnswerPayload:
        start = time.monotonic()
        with (
            tracing.trace_attributes(session_id=thread_id, user_id=user_id, tags=tags),
            tracing.observation("finrag.ask", as_type="agent", input={"question": question}) as root,
        ):
            try:
                state = self.graph.invoke(_initial_state(question), self._config(thread_id))
            except LLMRefusalError as e:
                state = {**_initial_state(question), "error": f"The model declined this request: {e}"}
            payload = build_payload(
                question, state, int((time.monotonic() - start) * 1000), tracing.current_trace_id()
            )
            root.update(
                output={
                    "answer": payload.answer,
                    "verified": payload.verified,
                    "citations": [c.evidence_id for c in payload.citations],
                }
            )
        return payload

    def stream(self, question: str, *, thread_id: str | None = None) -> Iterator[dict[str, Any]]:
        """Yield progress events (one per node) and then the final payload."""
        start = time.monotonic()
        state: dict[str, Any] = dict(_initial_state(question))
        with (
            tracing.trace_attributes(session_id=thread_id),
            tracing.observation("finrag.ask", as_type="agent", input={"question": question}),
        ):
            try:
                for update in self.graph.stream(
                    _initial_state(question), self._config(thread_id), stream_mode="updates"
                ):
                    for node, delta in update.items():
                        state.update(delta or {})
                        yield {"event": "node", "node": node, "detail": _describe(node, delta or {}, state)}
            except LLMRefusalError as e:
                state["error"] = f"The model declined this request: {e}"
            payload = build_payload(
                question,
                cast(AgentState, state),
                int((time.monotonic() - start) * 1000),
                tracing.current_trace_id(),
            )
        yield {"event": "answer", "payload": payload.model_dump()}


def _describe(node: str, delta: dict[str, Any], state: dict[str, Any]) -> str:
    if node == "plan" and delta.get("plan"):
        return f"planned {len(delta['plan']['subquestions'])} subquestions"
    if node == "agent":
        last = delta["messages"][-1]["content"]
        calls = [b["name"] for b in last if b.get("type") == "tool_use"]
        return f"calling {', '.join(calls)}" if calls else "finished research"
    if node == "tools":
        return f"{len(state.get('evidence', {}))} pieces of evidence so far"
    if node == "verify":
        return (
            "verified"
            if delta.get("verified")
            else f"{len(delta.get('verify_errors', []))} verification issues"
        )
    return node


def build_default_agent(settings: Settings | None = None) -> FinRAGAgent:
    """Production wiring: Postgres repository, and the configured embeddings and chat model."""
    from finrag.db.repository import PgRepository
    from finrag.db.session import get_engine
    from finrag.ingest.embeddings import build_embedder
    from finrag.llm import build_llm
    from finrag.tools.rerank import BedrockReranker, NoopReranker

    s = settings or get_settings()
    reranker = (
        BedrockReranker(s.rerank_model, s.aws_region) if s.rerank_provider == "bedrock" else NoopReranker()
    )
    tools = ToolRunner(
        PgRepository(get_engine()),
        build_embedder(s),
        reranker,
        candidates=s.search_candidates,
        top_k=s.search_top_k,
        rrf_k=s.rrf_k,
        search_mode=s.search_mode,
        disabled_tools=s.disabled_tools,
    )
    return FinRAGAgent(
        build_llm(s),
        tools,
        s,
        checkpointer=_postgres_checkpointer(s) if s.checkpointer == "postgres" else None,
    )


def _postgres_checkpointer(s: Settings) -> Any:
    from langgraph.checkpoint.postgres import PostgresSaver
    from psycopg_pool import ConnectionPool

    url = s.database_url.replace("postgresql+psycopg://", "postgresql://")
    pool = ConnectionPool(url, kwargs={"autocommit": True, "prepare_threshold": 0}, open=True)
    saver = PostgresSaver(pool)  # type: ignore[arg-type]
    saver.setup()
    return saver
