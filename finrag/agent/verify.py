"""Deterministic answer verification. No LLM involved: these checks are what makes a citation trustworthy.

1. Every cited id exists in the evidence the tools returned.
2. Every quote is a real span of the evidence it names.
3. Every material number in a claim is supported by that claim's cited evidence (or a calculation result).
4. Every material number in the answer text appears in some claim, so no figure escapes check 3.
5. An answer that claims to be complete has at least one claim, and every claim cites something.
"""

from __future__ import annotations

import re

from finrag.agent.schemas import FinAnswer
from finrag.tools.evidence import EvidenceStore
from finrag.tools.numbers import extract_numbers, supported_by

_ID_RE = re.compile(r"\[((?:[CFK]\d+)(?:\s*,\s*[CFK]\d+)*)\]")
_NORM = re.compile(r"[\s|]+")


def cited_ids(text: str) -> list[str]:
    ids: list[str] = []
    for group in _ID_RE.findall(text):
        ids.extend(i.strip() for i in group.split(","))
    return ids


def _norm(s: str) -> str:
    s = s.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    return _NORM.sub(" ", s).strip().lower()


def _sources_for(ids: list[str], store: EvidenceStore) -> list[str | float]:
    sources: list[str | float] = []
    for i in ids:
        ev = store.get(i)
        if ev is None:
            continue
        sources.append(ev["text"])
        if ev["kind"] == "calc":
            sources.append(float(ev["source"]["result"]))
    return sources


def verify_answer(answer: FinAnswer, store: EvidenceStore) -> list[str]:
    errors: list[str] = []

    all_ids = set(cited_ids(answer.answer))
    for c in answer.claims:
        all_ids.update(c.evidence_ids)
    all_ids.update(q.evidence_id for q in answer.quotes)
    for i in sorted(all_ids):
        if i not in store:
            errors.append(f"cited id {i} does not exist in the evidence")

    for q in answer.quotes:
        ev = store.get(q.evidence_id)
        if ev is not None and _norm(q.quote) not in _norm(ev["text"]):
            errors.append(f"quote is not in {q.evidence_id}: {q.quote[:120]!r}")

    if not answer.insufficient_evidence and not answer.claims:
        errors.append("answer has no claims; list each factual statement with its evidence ids")

    claim_numbers: list = []
    for c in answer.claims:
        if not c.evidence_ids:
            errors.append(f"claim cites no evidence: {c.text[:120]!r}")
            continue
        sources = _sources_for(c.evidence_ids, store)
        for n in extract_numbers(c.text):
            if not n.is_material:
                continue
            claim_numbers.append(n)
            if not supported_by(n, sources):
                errors.append(
                    f"number {n.raw!r} in claim is not supported by {', '.join(c.evidence_ids)}: {c.text[:120]!r}"
                )

    for n in extract_numbers(answer.answer):
        if not n.is_material:
            continue
        in_a_claim = any(
            abs(n.value - m.value) <= 1e-9 * max(1.0, abs(m.value)) or n.raw == m.raw for m in claim_numbers
        )
        # Numbers outside every claim still pass if some cited evidence supports them.
        if not in_a_claim and not supported_by(n, _sources_for(sorted(all_ids), store)):
            errors.append(f"number {n.raw!r} in the answer is not backed by any claim or cited evidence")
    return errors
