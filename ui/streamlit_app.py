"""Thin Streamlit client for the FinRAG API: streams the agent's progress, then shows the answer next to its
calculations and sources."""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any

import requests
import streamlit as st

API_URL = os.getenv("FINRAG_API_URL", "http://localhost:8000")

EXAMPLES = {
    "Microsoft revenue growth": "By what percentage did Microsoft's total revenue grow from fiscal 2022 to fiscal 2023?",
    "Apple research spending": "How much did Apple spend on research and development in fiscal 2023, and what percentage of net sales was that?",
    "Why Apple's sales fell": "Why did Apple's net sales decline in fiscal 2023?",
}
STEPS = {
    "plan": "Plan",
    "agent": "Research",
    "tools": "Evidence",
    "synthesize": "Write",
    "verify": "Verify",
}
CITATION = re.compile(r"\[([CFK]\d+(?:\s*,\s*[CFK]\d+)*)\]")
# The sentence the API writes for an XBRL fact.
FACT = re.compile(
    r"\((?P<label>.+)\) fiscal year .+?, (?P<period>[^:]+): (?P<value>\S+) (?P<unit>\S+) \(reported"
)
# Calculator helpers that return a percentage, when the whole expression is a single call to one of them.
PERCENT_CALL = re.compile(r"(pct_change|margin|cagr)\([^()]*\)")

CSS = """
<style>
.block-container { max-width: 1180px; padding-top: 4.5rem; }
[data-testid="stMarkdownContainer"], [data-testid="stMetricValue"] { font-variant-numeric: tabular-nums; }
.st-key-ask, .st-key-answer, [class*="st-key-calc_"], [class*="st-key-source_"] { background: #FFFFFF; }
.st-key-hero { background: #0A3B2D; border-radius: 10px; padding: 1.5rem 1.75rem 1.6rem; }
.st-key-hero h1 { color: #FFFFFF; padding: 0; font-size: 2.2rem; }
.st-key-hero p { color: #CFE3DA; font-size: 1.05rem; }
.st-key-answer_text p { font-size: 1.12rem; line-height: 1.65; }
</style>
"""


class AgentError(Exception):
    """The API accepted the question but the agent failed while answering it."""


def safe(text: str) -> str:
    """Escape dollar signs, which Streamlit would otherwise read as LaTeX delimiters."""
    return re.sub(r"(?<!\\)\$", r"\\$", text)


def badge(evidence_id: str) -> str:
    color = {"K": "violet", "F": "green"}.get(evidence_id[0], "blue")
    return f":{color}-badge[{evidence_id}]"


def with_badges(text: str) -> str:
    """Turn inline citations such as [F12, K1] into colored badges."""
    return CITATION.sub(lambda m: " ".join(badge(i.strip()) for i in m[1].split(",")), safe(text))


def format_result(expression: str, result: float) -> str:
    if PERCENT_CALL.fullmatch(expression.strip()):
        return f"{result:,.2f}%"
    return f"{result:,.0f}" if abs(result) >= 1000 else f"{result:,.4f}"


def format_seconds(seconds: float) -> str:
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes}m {rest:02d}s" if minutes else f"{rest}s"


def stream_answer(question: str) -> dict[str, Any]:
    payload = None
    start = time.monotonic()
    with st.status("Reading the filings...", expanded=True) as status:
        try:
            with requests.post(
                f"{API_URL}/ask/stream", json={"question": question}, stream=True, timeout=600
            ) as resp:
                resp.raise_for_status()
                resp.encoding = "utf-8"
                event = None
                for raw in resp.iter_lines(decode_unicode=True):
                    if raw.startswith("event:"):
                        event = raw.split(":", 1)[1].strip()
                    elif raw.startswith("data:"):
                        data = json.loads(raw.split(":", 1)[1])
                        if event == "node":
                            step = STEPS.get(data["node"], data["node"])
                            detail = "drafted the answer" if data["node"] == "synthesize" else data["detail"]
                            elapsed = format_seconds(time.monotonic() - start)
                            status.markdown(f"**{step}** {safe(detail)} :gray[{elapsed}]")
                        elif event == "answer":
                            payload = data["payload"]
                        elif event == "error":
                            raise AgentError(data["message"])
            if payload is None:
                raise AgentError("The connection closed before an answer arrived.")
        except Exception:
            status.update(label="Stopped", state="error")
            raise
        status.update(
            label=f"Finished in {format_seconds(time.monotonic() - start)}", state="complete", expanded=False
        )
    return payload


def show_answer(result: dict[str, Any]) -> None:
    with st.container(border=True, key="answer"):
        if result["insufficient_evidence"]:
            st.badge("Not fully answered from the filings", icon=":material/help:", color="orange")
        elif result["verified"]:
            st.badge("Figures and citations checked", icon=":material/check:", color="green")
        if not result["verified"]:
            st.badge("Not fully verified", icon=":material/warning:", color="orange")
        with st.container(key="answer_text"):
            answer = with_badges(result["answer"])
            # A bare figure is the whole answer, so show it at headline size.
            st.markdown(f"## {answer}" if len(result["answer"]) <= 24 and "\n" not in answer else answer)

    if result["claims"]:
        st.markdown("**Supporting claims**")
        st.markdown(
            "\n".join(
                f"* {with_badges(c['text'])} {' '.join(badge(i) for i in c['evidence_ids'])}"
                for c in result["claims"]
            )
        )

    facts = [
        f"{result['confidence'].capitalize()} confidence",
        f"{result['tool_calls']} tool calls",
        format_seconds(result["latency_ms"] / 1000),
        f"${result['cost_usd']:.3f}",
    ]
    st.caption(safe(" · ".join(facts)))

    if result["verification_errors"]:
        with st.expander("What could not be verified", expanded=True):
            st.markdown("\n".join(f"* {safe(e)}" for e in result["verification_errors"]))

    if result.get("trace_id"):
        with st.container(horizontal=True):
            for label, value in (("Helpful", 1), ("Not helpful", 0)):
                if st.button(label):
                    send_feedback(result["trace_id"], value)


def send_feedback(trace_id: str, value: int) -> None:
    try:
        requests.post(
            f"{API_URL}/feedback", json={"trace_id": trace_id, "value": value}, timeout=10
        ).raise_for_status()
    except requests.RequestException as e:
        st.error(f"Feedback was not saved: {e}")
    else:
        st.toast("Feedback saved")


def show_calculation(calc: dict[str, Any]) -> None:
    with st.container(border=True, key=f"calc_{calc['evidence_id']}"):
        st.markdown(f"{badge(calc['evidence_id'])} `{calc['expression']}`")
        st.markdown(
            "\n".join(f"* `{v['name']}` = {v['value']:,} {badge(v['evidence_id'])}" for v in calc["inputs"])
        )
        st.markdown(f"### {format_result(calc['expression'], calc['result'])}")


def show_source(source: dict[str, Any]) -> None:
    year = f"FY{source['fiscal_year']}" if source.get("fiscal_year") else None
    parts = [source.get("ticker"), source.get("form"), year]
    if source.get("section"):
        parts.append(f"Item {source['section']}")
    elif source["kind"] == "fact":
        parts.append("XBRL")
    with st.container(border=True, key=f"source_{source['evidence_id']}"):
        st.markdown(f"{badge(source['evidence_id'])} **{' · '.join(p for p in parts if p)}**")
        if fact := FACT.search(source["snippet"]) if source["kind"] == "fact" else None:
            st.markdown(
                f"{safe(fact['label'])}  \n**{fact['value']} {fact['unit']}**  \n:gray[{fact['period']}]"
            )
        elif source.get("quote"):
            st.markdown(f"> {safe(source['quote'])}")
        with st.expander("Source text"):
            st.text(source["snippet"])
        if source.get("url"):
            st.markdown(f"[Open on EDGAR]({source['url']})")


def use_example(question: str) -> None:
    st.session_state["question"] = question


st.set_page_config(page_title="FinRAG", page_icon=":material/query_stats:", layout="wide")
st.html(CSS)
with st.container(key="hero", gap="small"):
    st.title("FinRAG", anchor=False)
    st.markdown("Ask about a company's SEC filings. Answers cite their sources and show their calculations.")

with st.form("ask_form", border=False), st.container(border=True, key="ask"):
    question = st.text_area(
        "Your question",
        key="question",
        height=80,
        max_chars=2000,
        placeholder="For example: How much did Apple spend on research and development in fiscal 2023?",
    )
    submitted = st.form_submit_button("Ask", type="primary")

with st.container(horizontal=True, vertical_alignment="center"):
    st.caption("Try", width="content")
    for label, example in EXAMPLES.items():
        st.button(label, on_click=use_example, args=(example,))

if submitted:
    st.session_state.pop("result", None)
    if len(question.strip()) < 3:
        st.warning("Type a question first.")
    else:
        try:
            st.session_state["result"] = stream_answer(question.strip())
        except requests.ConnectionError:
            st.error(f"Cannot reach the FinRAG API at {API_URL}. Start it with `make api`, then ask again.")
        except (requests.RequestException, AgentError) as e:
            st.error(f"The question could not be answered. {safe(str(e))}")

if result := st.session_state.get("result"):
    st.markdown(f"#### {safe(result['question'])}")
    has_evidence = bool(result["calculations"] or result["citations"])
    main, side = st.columns([3, 2], gap="large") if has_evidence else (st.container(), None)
    with main:
        show_answer(result)
    if side is not None:
        with side:
            if result["calculations"]:
                st.markdown("**Calculations**")
                for calc in result["calculations"]:
                    show_calculation(calc)
            if result["citations"]:
                st.markdown("**Sources**")
                for source in result["citations"]:
                    show_source(source)
