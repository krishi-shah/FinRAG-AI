"""The Streamlit client, run headless against a fake API response."""

from __future__ import annotations

import json
from typing import Any

import pytest

pytest.importorskip("streamlit", reason="needs the ui extra")
import requests  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

PAYLOAD: dict[str, Any] = {
    "question": "Net margin?",
    "answer": "Net income was $97.0 billion on sales of $383.3 billion [F1, F2], a margin of 25.31% [K1].",
    "claims": [{"text": "Sales were $383.3 billion.", "evidence_ids": ["F1"]}],
    "citations": [
        {
            "evidence_id": "F1",
            "kind": "fact",
            "ticker": "AAPL",
            "form": "10-K",
            "fiscal_year": 2023,
            "snippet": "AAPL NetIncomeLoss (Net Income (Loss)) fiscal year 2023 FY, 2022-09-25 to 2023-09-30: 96,995,000,000 USD (reported in 10-K, accession 1, filed 2023-11-03)",
        },
        {
            "evidence_id": "C2",
            "kind": "chunk",
            "ticker": "AAPL",
            "section": "7",
            "quote": "$5",
            "snippet": "y",
        },
    ],
    "calculations": [
        {
            "evidence_id": "K1",
            "expression": "margin(ni, rev)",
            "inputs": [{"name": "ni", "value": 96995000000, "evidence_id": "F1"}],
            "result": 25.3062,
        }
    ],
    "insufficient_evidence": False,
    "confidence": "high",
    "verified": True,
    "verification_errors": [],
    "tool_calls": 3,
    "cost_usd": 0.0,
    "latency_ms": 80000,
    "trace_id": None,
}


class FakeResponse:
    encoding = None

    def __init__(self, events: list[tuple[str, dict[str, Any]]]):
        self.lines = [x for e, d in events for x in (f"event: {e}", f"data: {json.dumps(d)}", "")]

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *_: Any) -> None:
        pass

    def raise_for_status(self) -> None:
        pass

    def iter_lines(self, decode_unicode: bool = False) -> list[str]:
        return self.lines


def ask(monkeypatch: pytest.MonkeyPatch, *events: tuple[str, dict[str, Any]]) -> AppTest:
    monkeypatch.setattr(requests, "post", lambda *a, **k: FakeResponse(list(events)))
    app = AppTest.from_file("../ui/streamlit_app.py", default_timeout=30).run()
    app.text_area[0].set_value("Net margin?")
    app.button[0].click().run()
    assert not app.exception
    return app


def test_answer_escapes_dollars_and_shows_citations_and_calculation(monkeypatch):
    app = ask(
        monkeypatch,
        ("node", {"node": "plan", "detail": "planned 1 subquestions"}),
        ("answer", {"payload": PAYLOAD}),
    )
    text = "\n".join(m.value for m in app.markdown)
    assert r"\$97.0 billion on sales of \$383.3 billion :green-badge[F1] :green-badge[F2]" in text
    assert r"* Sales were \$383.3 billion. :green-badge[F1]" in text
    assert "Net Income (Loss)  \n**96,995,000,000 USD**" in text
    assert "### 25.31%" in text
    assert "Figures and citations checked" in text
    assert "Not fully verified" not in text


def test_unverified_answer_is_marked_and_lists_the_problems(monkeypatch):
    payload = {**PAYLOAD, "verified": False, "verification_errors": ["number '$9' is not supported"]}
    app = ask(monkeypatch, ("answer", {"payload": payload}))
    text = "\n".join(m.value for m in app.markdown)
    assert "Not fully verified" in text
    assert "Figures and citations checked" not in text
    assert r"number '\$9' is not supported" in text


@pytest.mark.parametrize(
    ("events", "message"),
    [([("error", {"message": "ReadTimeout: model"})], "ReadTimeout"), ([], "before an answer arrived")],
)
def test_failed_stream_is_reported(monkeypatch, events, message):
    app = ask(monkeypatch, *events)
    assert message in app.error[0].value


def test_example_fills_the_question():
    app = AppTest.from_file("../ui/streamlit_app.py", default_timeout=30).run()
    app.button[1].click().run()
    assert "Microsoft" in app.text_area[0].value
