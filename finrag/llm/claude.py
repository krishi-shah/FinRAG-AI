"""Claude client for the agent.

Calls go through the Anthropic Python SDK directly instead of a LangChain chat model wrapper, because current
Claude models reject several things those wrappers send by default:

* forced tool choice (`any` or a named tool) returns a 400, so tools run with `tool_choice: auto` plus
  `strict: true` schemas, and the final answer uses native structured outputs (`output_format`);
* `temperature` and `top_p` are not accepted, and assistant prefill is not supported;
* thinking blocks must be passed back unchanged, so assistant turns are stored exactly as returned.

On Bedrock, server side refusal fallbacks are not available, so the SDK's client side
BetaRefusalFallbackMiddleware retries a refused request on the fallback model.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel

from finrag.config import Settings, get_settings
from finrag.observability.tracing import observation

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

# List prices per million tokens (input, output) on the Claude API. Bedrock pricing is set by AWS and can differ;
# these give an order of magnitude cost per answer for the eval report.
PRICES = {
    "claude-opus-5-5": (4.0, 20.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-opus-4-8": (5.0, 25.0),
}


class LLMRefusalError(RuntimeError):
    pass


@dataclass
class LLMResponse:
    content: list[dict[str, Any]]
    stop_reason: str | None
    model: str
    usage: dict[str, int] = field(default_factory=dict)

    @property
    def tool_uses(self) -> list[dict[str, Any]]:
        return [b for b in self.content if b.get("type") == "tool_use"]

    @property
    def text(self) -> str:
        return "".join(b.get("text", "") for b in self.content if b.get("type") == "text")


def estimate_cost(model: str, usage: dict[str, int]) -> float:
    if model.startswith("ollama/"):
        return 0.0
    base = model.removeprefix("anthropic.").removeprefix("global.").removeprefix("us.")
    price_in, price_out = PRICES.get(base, (4.0, 20.0))
    return (
        usage.get("input_tokens", 0) * price_in
        + usage.get("cache_creation_input_tokens", 0) * price_in * 1.25
        + usage.get("cache_read_input_tokens", 0) * price_in * 0.1
        + usage.get("output_tokens", 0) * price_out
    ) / 1_000_000


class LLM(Protocol):
    def tool_step(
        self,
        *,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        effort: str,
        name: str,
    ) -> LLMResponse: ...

    def structured(
        self,
        *,
        system: str,
        messages: list[dict[str, Any]],
        output_model: type[T],
        effort: str,
        name: str,
        model: str | None = None,
    ) -> tuple[T, LLMResponse]: ...


def _usage_dict(usage: Any) -> dict[str, int]:
    if usage is None:
        return {}
    keys = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
    return {k: int(getattr(usage, k, 0) or 0) for k in keys}


def build_client(settings: Settings):
    from anthropic import AnthropicBedrockMantle, BetaRefusalFallbackMiddleware

    if settings.llm_provider == "bedrock":
        middleware = [
            BetaRefusalFallbackMiddleware(
                [{"model": settings.fallback_model, "thinking": {"type": "adaptive"}}]
            )
        ]
        return AnthropicBedrockMantle(aws_region=settings.aws_region, middleware=middleware)
    from anthropic import Anthropic

    return Anthropic()


class ClaudeLLM:
    def __init__(self, settings: Settings | None = None, client: Any = None):
        self.settings = settings or get_settings()
        self.client = client or build_client(self.settings)
        self.first_party = self.settings.llm_provider == "anthropic"

    def _model(self, model: str | None = None) -> str:
        m = model or self.settings.agent_model
        return m.removeprefix("anthropic.") if self.first_party else m

    def _extra(self) -> dict[str, Any]:
        # On the Claude API itself, refusals fall back server side.
        if self.first_party:
            return {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
        return {}

    @staticmethod
    def _system(system: str) -> list[dict[str, Any]]:
        # The breakpoint here caches tools and system prompt together (tools render before system).
        return [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]

    def _finish(self, resp: Any, gen: Any) -> LLMResponse:
        usage = _usage_dict(getattr(resp, "usage", None))
        out = LLMResponse(
            content=[b.to_dict(mode="json") for b in resp.content],
            stop_reason=resp.stop_reason,
            model=getattr(resp, "model", "") or "",
            usage=usage,
        )
        gen.update(
            output=out.content,
            model=out.model,
            usage_details=usage,
            cost_details={"total": estimate_cost(out.model or self.settings.agent_model, usage)},
        )
        if resp.stop_reason == "refusal":
            details = getattr(resp, "stop_details", None)
            raise LLMRefusalError(f"model declined the request ({getattr(details, 'category', None)})")
        return out

    def tool_step(
        self,
        *,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        effort: str,
        name: str,
    ) -> LLMResponse:
        model = self._model()
        with observation(
            name, as_type="generation", model=model, input=messages, model_parameters={"effort": effort}
        ) as gen:
            resp = self.client.beta.messages.create(
                model=model,
                max_tokens=16000,
                system=self._system(system),
                tools=tools,
                tool_choice={"type": "auto"},
                messages=messages,
                thinking={"type": "adaptive"},
                output_config={"effort": effort},
                cache_control={"type": "ephemeral"},
                **self._extra(),
            )
            return self._finish(resp, gen)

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
        model_id = self._model(model)
        with observation(
            name, as_type="generation", model=model_id, input=messages, model_parameters={"effort": effort}
        ) as gen:
            resp = self.client.beta.messages.parse(
                model=model_id,
                max_tokens=16000,
                system=self._system(system),
                messages=messages,
                thinking={"type": "adaptive"},
                output_config={"effort": effort},
                output_format=output_model,
                **self._extra(),
            )
            out = self._finish(resp, gen)
            parsed = resp.parsed_output
            if parsed is None:
                raise ValueError(f"{name}: no structured output (stop_reason={resp.stop_reason})")
            return parsed, out
