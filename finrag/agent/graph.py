from __future__ import annotations

from typing import Any

from langgraph.graph import END, START, StateGraph

from finrag.agent.nodes import Nodes
from finrag.agent.state import AgentState


def build_graph(nodes: Nodes, checkpointer: Any = None):
    g = StateGraph(AgentState)
    g.add_node("plan", nodes.plan)
    g.add_node("agent", nodes.agent)
    g.add_node("tools", nodes.run_tools)
    g.add_node("synthesize", nodes.synthesize)
    g.add_node("verify", nodes.verify)

    g.add_edge(START, "plan")
    g.add_conditional_edges("plan", nodes.after_plan, {"agent": "agent", "synthesize": "synthesize"})
    g.add_conditional_edges("agent", nodes.after_agent, {"tools": "tools", "synthesize": "synthesize"})
    g.add_edge("tools", "agent")
    g.add_edge("synthesize", "verify")
    g.add_conditional_edges("verify", nodes.after_verify, {"synthesize": "synthesize", "end": END})
    return g.compile(checkpointer=checkpointer)
