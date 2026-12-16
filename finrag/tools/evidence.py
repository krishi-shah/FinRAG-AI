"""Evidence: every piece of information a tool returns gets a stable id that answers must cite.

Ids are prefixed by kind: C = filing chunk, F = XBRL fact, K = calculation.
The store is a plain dict so it can live in LangGraph state and be checkpointed.
"""

from __future__ import annotations

from typing import Any, Literal, TypedDict

EvidenceKind = Literal["chunk", "fact", "calc"]


class Evidence(TypedDict):
    id: str
    kind: EvidenceKind
    text: str
    source: dict[str, Any]


EvidenceStore = dict[str, Evidence]


def add_evidence(
    store: EvidenceStore, ev_id: str, kind: EvidenceKind, text: str, source: dict[str, Any]
) -> Evidence:
    ev: Evidence = {"id": ev_id, "kind": kind, "text": text, "source": source}
    store[ev_id] = ev
    return ev


def next_calc_id(store: EvidenceStore) -> str:
    n = sum(1 for k in store if k.startswith("K")) + 1
    return f"K{n}"
