from __future__ import annotations

from finrag.config import Settings, get_settings
from finrag.llm.claude import LLM


def build_llm(settings: Settings | None = None) -> LLM:
    """The chat model client for the configured provider."""
    s = settings or get_settings()
    if s.llm_provider != "ollama":
        from finrag.llm.claude import ClaudeLLM

        return ClaudeLLM(s)

    from finrag.llm.ollama import OllamaLLM

    for field in ("agent_model", "judge_model"):
        if getattr(s, field).startswith("anthropic."):
            raise ValueError(f"FINRAG_LLM_PROVIDER=ollama needs a local model in FINRAG_{field.upper()}")
    return OllamaLLM(s)
