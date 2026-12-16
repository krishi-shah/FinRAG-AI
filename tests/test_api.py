import json

from fastapi.testclient import TestClient

from finrag.api.main import app, get_agent
from tests.test_graph import GOOD, make_agent


def client():
    agent, _ = make_agent([GOOD, GOOD])
    app.dependency_overrides[get_agent] = lambda: agent
    return TestClient(app)


def test_health():
    assert client().get("/health").json()["status"] == "ok"


def test_ask_returns_payload():
    r = client().post("/ask", json={"question": "How did Apple's revenue change?"})
    assert r.status_code == 200
    body = r.json()
    assert body["verified"] and body["citations"][0]["evidence_id"] == "F1"


def test_ask_validates_input():
    assert client().post("/ask", json={"question": ""}).status_code == 422


def test_stream_sends_events():
    with client().stream("POST", "/ask/stream", json={"question": "How did Apple's revenue change?"}) as r:
        lines = [line for line in r.iter_lines() if line.startswith("data:")]
    events = [json.loads(line[5:]) for line in lines]
    assert events[0]["node"] == "plan"
    assert events[-1]["event"] == "answer"


def test_feedback_without_langfuse_is_accepted():
    r = client().post("/feedback", json={"trace_id": "abc", "value": 1})
    assert r.json() == {"status": "recorded"}
    assert client().post("/feedback", json={"trace_id": "abc", "value": 5}).status_code == 422
