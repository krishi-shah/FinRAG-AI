"""Graph nodes: plan -> agent <-> tools -> synthesize -> verify (-> synthesize once more on failure)."""

from __future__ import annotations

import json
import logging
from typing import Any

from finrag.agent import prompts
from finrag.agent.schemas import FinAnswer, Plan
from finrag.agent.state import AgentState
from finrag.agent.verify import verify_answer
from finrag.config import Settings
from finrag.llm.claude import LLM, LLMResponse, estimate_cost
from finrag.observability.tracing import observation
from finrag.tools.registry import TOOL_SCHEMAS, ToolRunner

log = logging.getLogger(__name__)

MAX_EVIDENCE_CHARS = 400_000  # keeps the writer's prompt bounded on very long runs


def _usage_entry(node: str, resp: LLMResponse) -> dict[str, Any]:
    return {
        "node": node,
        "model": resp.model,
        **resp.usage,
        "cost_usd": estimate_cost(resp.model, resp.usage),
    }


class Nodes:
    def __init__(self, llm: LLM, tools: ToolRunner, settings: Settings):
        self.llm = llm
        self.tools = tools
        self.settings = settings

    # plan

    def plan(self, state: AgentState) -> dict[str, Any]:
        plan, resp = self.llm.structured(
            system=prompts.get_prompt("planner", prompts.PLANNER),
            messages=[{"role": "user", "content": state["question"]}],
            output_model=Plan,
            effort=self.settings.planner_effort,
            name="plan",
        )
        plan_dict = plan.model_dump()
        kickoff = (
            f"Question: {state['question']}\n\nResearch plan:\n{json.dumps(plan_dict, indent=1)}\n\n"
            "Gather the evidence for every subquestion."
        )
        return {
            "plan": plan_dict,
            "messages": [{"role": "user", "content": kickoff}],
            "usage": state.get("usage", []) + [_usage_entry("plan", resp)],
        }

    @staticmethod
    def after_plan(state: AgentState) -> str:
        plan = state.get("plan") or {}
        return "agent" if plan.get("answerable_from_filings", True) else "synthesize"

    # agent

    def agent(self, state: AgentState) -> dict[str, Any]:
        resp = self.llm.tool_step(
            system=prompts.get_prompt("agent", prompts.AGENT),
            messages=state["messages"],
            tools=TOOL_SCHEMAS,
            effort=self.settings.agent_effort,
            name="agent",
        )
        return {
            "messages": state["messages"] + [{"role": "assistant", "content": resp.content}],
            "iterations": state.get("iterations", 0) + 1,
            "agent_notes": resp.text or state.get("agent_notes", ""),
            "usage": state.get("usage", []) + [_usage_entry("agent", resp)],
        }

    def after_agent(self, state: AgentState) -> str:
        last = state["messages"][-1]["content"]
        wants_tools = any(b.get("type") == "tool_use" for b in last)
        if wants_tools and state.get("iterations", 0) < self.settings.max_agent_iterations:
            return "tools"
        return "synthesize"

    # tools

    def run_tools(self, state: AgentState) -> dict[str, Any]:
        store = dict(state.get("evidence", {}))
        last = state["messages"][-1]["content"]
        results = []
        calls = 0
        for block in last:
            if block.get("type") != "tool_use":
                continue
            calls += 1
            with observation(f"tool.{block['name']}", as_type="tool", input=block["input"]) as obs:
                outcome = self.tools.run(block["name"], dict(block["input"]), store)
                obs.update(
                    output=outcome.content[:4000],
                    metadata={"is_error": outcome.is_error, "evidence_ids": outcome.evidence_ids},
                )
            results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": block["id"],
                    "content": outcome.content,
                    "is_error": outcome.is_error,
                }
            )
        # All results go back in one user message, which keeps parallel tool calls working well.
        return {
            "messages": state["messages"] + [{"role": "user", "content": results}],
            "evidence": store,
            "tool_calls": state.get("tool_calls", 0) + calls,
        }

    # synthesize

    def synthesize(self, state: AgentState) -> dict[str, Any]:
        store = state.get("evidence", {})
        catalog, used = [], 0
        for ev in reversed(list(store.values())):  # newest first, so recent searches win if the cap bites
            block = f"[{ev['id']}] ({ev['kind']})\n{ev['text']}"
            if used + len(block) > MAX_EVIDENCE_CHARS:
                break
            catalog.append(block)
            used += len(block)
        catalog.reverse()

        parts = [f"Question: {state['question']}"]
        plan = state.get("plan") or {}
        if not plan.get("answerable_from_filings", True):
            parts.append(
                "The planner judged that SEC filings cannot answer this question. Explain why briefly and set insufficient_evidence to true."
            )
        if state.get("agent_notes"):
            parts.append(f"Research notes from the agent:\n{state['agent_notes']}")
        parts.append("Evidence:\n\n" + ("\n\n".join(catalog) if catalog else "(no evidence was found)"))
        if state.get("verify_errors"):
            parts.append(
                "Your previous answer failed verification:\n"
                + json.dumps(state.get("draft"), indent=1)
                + "\n\nErrors:\n- "
                + "\n- ".join(state["verify_errors"])
                + "\n\nWrite a corrected answer. Remove or fix any statement you cannot support."
            )

        answer, resp = self.llm.structured(
            system=prompts.get_prompt("writer", prompts.WRITER),
            messages=[{"role": "user", "content": "\n\n".join(parts)}],
            output_model=FinAnswer,
            effort="high",
            name="synthesize",
        )
        return {
            "draft": answer.model_dump(),
            "synth_attempts": state.get("synth_attempts", 0) + 1,
            "usage": state.get("usage", []) + [_usage_entry("synthesize", resp)],
        }

    # verify

    def verify(self, state: AgentState) -> dict[str, Any]:
        answer = FinAnswer.model_validate(state["draft"])
        with observation("verify", as_type="guardrail", input={"claims": len(answer.claims)}) as obs:
            errors = verify_answer(answer, state.get("evidence", {}))
            obs.update(output={"errors": errors})
        return {"verify_errors": errors, "verified": not errors}

    def after_verify(self, state: AgentState) -> str:
        if state.get("verified") or state.get("synth_attempts", 0) >= self.settings.max_synthesis_attempts:
            return "end"
        return "synthesize"
