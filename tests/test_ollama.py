"""The local Ollama provider, against a mocked HTTP transport (no server needed)."""

from __future__ import annotations

import json

import httpx
import pytest
from pydantic import BaseModel

from finrag.config import Settings
from finrag.ingest.embeddings import OllamaEmbedder, build_embedder
from finrag.llm import build_llm
from finrag.llm.claude import estimate_cost
from finrag.llm.ollama import OllamaLLM

TOOLS = [
    {
        "name": "list_filings",
        "description": "List filings.",
        "strict": True,
        "input_schema": {"type": "object", "properties": {"ticker": {"type": "string"}}},
    }
]


class Verdict(BaseModel):
    ok: bool


def settings(**kw) -> Settings:
    base = {"llm_provider": "ollama", "agent_model": "local:4b", "judge_model": "local-judge:4b"}
    return Settings(_env_file=None, **{**base, **kw})


def fake_server(*messages, seen: list[dict]):
    replies = list(messages)

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "model": seen[-1]["model"],
                "message": {"role": "assistant", **replies.pop(0)},
                "done_reason": "stop",
                "prompt_eval_count": 11,
                "eval_count": 7,
            },
        )

    return httpx.Client(base_url="http://ollama.test", transport=httpx.MockTransport(handler))


def step(llm: OllamaLLM, messages):
    return llm.tool_step(system="sys", messages=messages, tools=TOOLS, effort="high", name="agent")


def test_tool_calls_become_tool_use_blocks_with_unique_ids():
    seen: list[dict] = []
    call = {"function": {"name": "list_filings", "arguments": {"ticker": "AAPL"}}}
    llm = OllamaLLM(settings(), fake_server({"content": "", "tool_calls": [call, call]}, seen=seen))

    resp = step(llm, [{"role": "user", "content": "q"}])

    assert [(b["name"], b["input"]) for b in resp.tool_uses] == [("list_filings", {"ticker": "AAPL"})] * 2
    assert len({b["id"] for b in resp.tool_uses}) == 2
    assert resp.stop_reason == "tool_use"
    assert resp.usage["input_tokens"] == 11 and resp.usage["output_tokens"] == 7
    assert seen[0]["messages"][0] == {"role": "system", "content": "sys"}
    assert seen[0]["tools"][0]["function"]["parameters"] == TOOLS[0]["input_schema"]
    assert seen[0]["truncate"] is False


def test_tool_results_are_sent_back_as_tool_messages():
    seen: list[dict] = []
    llm = OllamaLLM(settings(), fake_server({"content": "done"}, seen=seen))

    step(
        llm,
        [
            {"role": "user", "content": "q"},
            {
                "role": "assistant",
                "content": [
                    {"type": "tool_use", "id": "t1", "name": "list_filings", "input": {"ticker": "A"}}
                ],
            },
            {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": "t1", "content": "rows", "is_error": False}
                ],
            },
        ],
    )

    _, _, assistant, tool = seen[0]["messages"]
    assert assistant["tool_calls"][0]["function"] == {"name": "list_filings", "arguments": {"ticker": "A"}}
    assert tool == {"role": "tool", "tool_name": "list_filings", "content": "rows"}


def test_old_tool_results_are_shortened_to_fit_the_context_but_the_question_and_latest_stay():
    seen: list[dict] = []
    llm = OllamaLLM(settings(ollama_num_ctx=8192), fake_server({"content": "done"}, seen=seen))
    messages: list[dict] = [{"role": "user", "content": "the question"}]
    for i in range(6):
        tid = f"t{i}"
        use = {"type": "tool_use", "id": tid, "name": "list_filings", "input": {}}
        result = {"type": "tool_result", "tool_use_id": tid, "content": f"[C{i}] " + "x" * 5000}
        messages += [{"role": "assistant", "content": [use]}, {"role": "user", "content": [result]}]

    step(llm, messages)

    sent = seen[0]["messages"]
    tools = [m["content"] for m in sent if m["role"] == "tool"]
    assert sent[1]["content"] == "the question"
    assert len(tools[-1]) > 5000
    assert len(tools[0]) < 500 and "[C0]" in tools[0]
    assert len(messages[2]["content"][0]["content"]) > 5000  # the graph's own state is not modified


def test_structured_sends_the_schema_and_uses_the_requested_model():
    seen: list[dict] = []
    llm = OllamaLLM(settings(), fake_server({"content": '{"ok": true}'}, seen=seen))

    out, _ = llm.structured(
        system="s",
        messages=[{"role": "user", "content": "q"}],
        output_model=Verdict,
        effort="low",
        name="judge",
        model="local-judge:4b",
    )

    assert out.ok is True
    assert seen[0]["model"] == "local-judge:4b"
    assert seen[0]["format"] == Verdict.model_json_schema()


def test_structured_retries_once_then_fails():
    def call(*contents):
        seen: list[dict] = []
        llm = OllamaLLM(settings(), fake_server(*({"content": c} for c in contents), seen=seen))
        out, resp = llm.structured(
            system="s",
            messages=[{"role": "user", "content": "q"}],
            output_model=Verdict,
            effort="low",
            name="plan",
        )
        return out, resp

    out, resp = call("not json", '{"ok": false}')
    assert out.ok is False
    assert resp.usage["output_tokens"] == 14  # both attempts are counted
    with pytest.raises(ValueError, match="plan: no valid structured output"):
        call("not json", "still not json")


def test_server_errors_carry_the_server_message():
    client = httpx.Client(
        base_url="http://ollama.test",
        transport=httpx.MockTransport(lambda r: httpx.Response(404, json={"error": "model not found"})),
    )
    with pytest.raises(RuntimeError, match="model not found"):
        step(OllamaLLM(settings(), client), [{"role": "user", "content": "q"}])


def test_local_models_cost_nothing():
    seen: list[dict] = []
    llm = OllamaLLM(settings(), fake_server({"content": "done"}, seen=seen))
    resp = step(llm, [{"role": "user", "content": "q"}])
    assert estimate_cost(resp.model, resp.usage) == 0.0


def test_build_llm_selects_ollama_and_rejects_bedrock_model_ids():
    assert isinstance(build_llm(settings()), OllamaLLM)
    with pytest.raises(ValueError, match="FINRAG_JUDGE_MODEL"):
        build_llm(settings(judge_model="anthropic.claude-sonnet-5-5"))


def test_ollama_embedder_batches_and_keeps_order():
    sizes: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        sizes.append(len(body["input"]))
        assert body["dimensions"] == 4
        return httpx.Response(200, json={"embeddings": [[float(t), 0, 0, 0] for t in body["input"]]})

    client = httpx.Client(base_url="http://ollama.test", transport=httpx.MockTransport(handler))
    emb = OllamaEmbedder("some-embedder", "http://ollama.test", dim=4, batch_size=2, client=client)

    assert [v[0] for v in emb.embed_documents(["1", "2", "3"])] == [1.0, 2.0, 3.0]
    assert sizes == [2, 1]


def test_ollama_embedder_rejects_a_wrong_dimension():
    client = httpx.Client(
        base_url="http://ollama.test",
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"embeddings": [[1.0, 2.0]]})),
    )
    with pytest.raises(ValueError, match="2 dimensions"):
        OllamaEmbedder("m", "http://ollama.test", dim=4, client=client).embed_query("q")


def test_build_embedder_selects_ollama():
    s = settings(embedding_provider="ollama", embedding_model="qwen3-embedding:0.6b")
    assert isinstance(build_embedder(s), OllamaEmbedder)
