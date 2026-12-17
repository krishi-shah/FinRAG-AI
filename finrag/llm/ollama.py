"""Local models through Ollama: free, offline, and behind the same interface as the Claude client.

The graph stores messages in the Claude format (content blocks), so this module translates to and from Ollama's
chat format. Local context windows are small, so two things differ from the Claude client:

* old tool results are shortened when the conversation would not fit (the evidence store keeps the full text,
  and the writer reads from there);
* `truncate` is off, so a prompt that still does not fit is an error rather than a silently cut prompt.
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any

import httpx
from pydantic import ValidationError

from finrag.config import Settings, get_settings
from finrag.llm.claude import LLMResponse, T
from finrag.observability.tracing import observation

log = logging.getLogger(__name__)

# Conservative: filings are full of digits, which take more tokens per character than prose.
CHARS_PER_TOKEN = 2.5
SHORTENED_CHARS = 300


def _to_ollama(system: str, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = [{"role": "system", "content": system}]
    tool_names: dict[str, str] = {}
    for m in messages:
        if isinstance(m["content"], str):
            out.append({"role": m["role"], "content": m["content"]})
            continue
        text, calls, results = [], [], []
        for b in m["content"]:
            if b["type"] == "text":
                text.append(b["text"])
            elif b["type"] == "tool_use":
                tool_names[b["id"]] = b["name"]
                calls.append({"function": {"name": b["name"], "arguments": b["input"]}})
            elif b["type"] == "tool_result":
                results.append(
                    {
                        "role": "tool",
                        "tool_name": tool_names.get(b["tool_use_id"], ""),
                        "content": b["content"],
                    }
                )
        if text or calls or not results:
            msg: dict[str, Any] = {"role": m["role"], "content": "".join(text)}
            if calls:
                msg["tool_calls"] = calls
            out.append(msg)
        out.extend(results)
    return out


def _fit(messages: list[dict[str, Any]], budget_chars: float) -> list[dict[str, Any]]:
    """Shorten tool results, oldest first, until the conversation fits. The newest result is never touched."""
    size = len(json.dumps(messages))
    tool_positions = [i for i, m in enumerate(messages) if m["role"] == "tool"]
    for i in tool_positions[:-1]:
        if size <= budget_chars:
            break
        content = messages[i]["content"]
        if len(content) > SHORTENED_CHARS:
            short = (
                content[:SHORTENED_CHARS] + "\n... (older result shortened; it is still saved as evidence)"
            )
            messages[i] = {**messages[i], "content": short}
            size -= len(content) - len(short)
    return messages


class OllamaLLM:
    def __init__(self, settings: Settings | None = None, client: httpx.Client | None = None):
        self.settings = settings or get_settings()
        self.client = client or httpx.Client(
            base_url=self.settings.ollama_url, timeout=self.settings.ollama_timeout_seconds
        )
        self.num_ctx = self.settings.ollama_num_ctx
        self.num_predict = self.num_ctx // 4

    def _chat(self, *, name: str, model: str, messages: list[dict[str, Any]], **extra: Any) -> LLMResponse:
        body = {
            "model": model,
            "messages": messages,
            "stream": False,
            "think": self.settings.ollama_think,
            "truncate": False,
            "options": {"num_ctx": self.num_ctx, "num_predict": self.num_predict, "temperature": 0},
            **extra,
        }
        with observation(name, as_type="generation", model=model, input=messages) as gen:
            r = self.client.post("/api/chat", json=body)
            if r.is_error:
                raise RuntimeError(f"Ollama error {r.status_code} for {model}: {r.text}")
            data = r.json()
            msg = data["message"]
            content: list[dict[str, Any]] = []
            if msg.get("content"):
                content.append({"type": "text", "text": msg["content"]})
            for call in msg.get("tool_calls") or []:
                fn = call["function"]
                content.append(
                    {
                        "type": "tool_use",
                        "id": f"call_{uuid.uuid4().hex}",
                        "name": fn["name"],
                        "input": fn.get("arguments") or {},
                    }
                )
            resp = LLMResponse(
                content=content,
                stop_reason="tool_use" if msg.get("tool_calls") else data.get("done_reason"),
                model=f"ollama/{model}",  # the prefix marks the run as free of charge
                usage={
                    "input_tokens": data.get("prompt_eval_count", 0),
                    "output_tokens": data.get("eval_count", 0),
                },
            )
            gen.update(
                output=content, model=resp.model, usage_details=resp.usage, cost_details={"total": 0.0}
            )
        return resp

    def tool_step(
        self,
        *,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        effort: str,
        name: str,
    ) -> LLMResponse:
        specs = [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t["description"],
                    "parameters": t["input_schema"],
                },
            }
            for t in tools
        ]
        budget = (self.num_ctx - self.num_predict) * CHARS_PER_TOKEN - len(json.dumps(specs))
        return self._chat(
            name=name,
            model=self.settings.agent_model,
            messages=_fit(_to_ollama(system, messages), budget),
            tools=specs,
        )

    def structured(
        self,
        *,
        system: str,
        messages: list[dict[str, Any]],
        output_model: type[T],
        effort: str,
        name: str,
        model: str | None = None,
    ) -> tuple[T, LLMResponse]:
        model_id = model or self.settings.agent_model
        usage = {"input_tokens": 0, "output_tokens": 0}
        msgs = _to_ollama(system, messages)
        error: ValidationError | None = None
        for _ in range(2):
            resp = self._chat(
                name=name, model=model_id, messages=msgs, format=output_model.model_json_schema()
            )
            usage = {k: usage[k] + resp.usage[k] for k in usage}
            resp.usage = usage
            try:
                return output_model.model_validate_json(resp.text), resp
            except ValidationError as e:
                error = e
                log.warning(
                    "%s: invalid structured output from %s (stop=%s)", name, model_id, resp.stop_reason
                )
                msgs = [
                    *msgs,
                    {"role": "assistant", "content": resp.text[:2000]},
                    {
                        "role": "user",
                        "content": f"That was not valid: {str(e)[:500]}\nReturn only valid JSON.",
                    },
                ]
        raise ValueError(f"{name}: no valid structured output from {model_id}: {error}")
