"""Thin Streamlit client for the FinRAG API: streams the agent's progress, then shows the answer, its citations
and the calculation trail."""

from __future__ import annotations

import json
import os

import requests
import streamlit as st

API_URL = os.getenv("FINRAG_API_URL", "http://localhost:8000")

st.set_page_config(page_title="FinRAG", page_icon=":bar_chart:", layout="wide")
st.title("FinRAG")
st.caption(
    "Ask about companies' 10-K and 10-Q filings. Every figure is cited, and every calculation is shown."
)

examples = [
    "How did Apple's revenue change from fiscal 2022 to fiscal 2023, and what drove it?",
    "Compare Microsoft's and Alphabet's operating margins for fiscal 2023.",
    "What were NVIDIA's data center revenue and its growth rate in fiscal 2024?",
]
question = st.text_area("Question", value=st.session_state.get("q", ""), height=90)
cols = st.columns(len(examples))
for col, ex in zip(cols, examples, strict=True):
    if col.button(ex[:48] + "...", use_container_width=True):
        st.session_state["q"] = ex
        st.rerun()


def stream_answer(q: str) -> dict | None:
    payload = None
    with st.status("Researching...", expanded=True) as status:
        with requests.post(f"{API_URL}/ask/stream", json={"question": q}, stream=True, timeout=600) as resp:
            resp.raise_for_status()
            event = None
            for raw in resp.iter_lines(decode_unicode=True):
                if not raw:
                    continue
                if raw.startswith("event:"):
                    event = raw.split(":", 1)[1].strip()
                elif raw.startswith("data:"):
                    data = json.loads(raw.split(":", 1)[1])
                    if event == "node":
                        status.write(f"**{data['node']}**: {data['detail']}")
                    elif event == "answer":
                        payload = data["payload"]
        status.update(label="Done", state="complete", expanded=False)
    return payload


if st.button("Ask", type="primary", disabled=len(question.strip()) < 3):
    try:
        st.session_state["result"] = stream_answer(question.strip())
    except requests.RequestException as e:
        st.error(f"API error: {e}")

result = st.session_state.get("result")
if result:
    if result["verified"]:
        st.success("All citations and figures verified against the sources.")
    else:
        st.warning(
            "Some statements could not be verified:\n\n"
            + "\n".join(f"* {e}" for e in result["verification_errors"])
        )
    if result["insufficient_evidence"]:
        st.info("The filings did not fully answer this question.")

    st.markdown(result["answer"])

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Confidence", result["confidence"])
    m2.metric("Tool calls", result["tool_calls"])
    m3.metric("Latency", f"{result['latency_ms'] / 1000:.1f}s")
    m4.metric("Est. cost", f"${result['cost_usd']:.3f}")

    if result["calculations"]:
        st.subheader("Calculations")
        for c in result["calculations"]:
            inputs = ", ".join(f"{v['name']} = {v['value']:,} [{v['evidence_id']}]" for v in c["inputs"])
            st.code(f"[{c['evidence_id']}] {c['expression']}\n    {inputs}\n    = {c['result']:,.4f}")

    st.subheader("Sources")
    for c in result["citations"]:
        label = f"[{c['evidence_id']}] {c.get('ticker') or ''} {c.get('form') or ''} FY{c.get('fiscal_year') or '?'}"
        if c.get("section"):
            label += f", Item {c['section']}"
        with st.expander(label):
            if c.get("quote"):
                st.markdown(f"> {c['quote']}")
            st.text(c["snippet"])
            if c.get("url"):
                st.markdown(f"[Open on EDGAR]({c['url']})")

    if result.get("trace_id"):
        f1, f2, _ = st.columns([1, 1, 6])
        for col, label, value in ((f1, "Helpful", 1), (f2, "Not helpful", 0)):
            if col.button(label):
                requests.post(
                    f"{API_URL}/feedback", json={"trace_id": result["trace_id"], "value": value}, timeout=10
                )
                st.toast("Thanks for the feedback")
