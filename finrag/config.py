"""Central settings, read from environment variables (prefix FINRAG_) or a .env file."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FINRAG_", env_file=".env", extra="ignore")

    # Storage
    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/finrag"
    raw_cache_dir: str = "data/raw"

    # SEC EDGAR. The SEC asks automated clients to identify themselves with a real contact.
    sec_user_agent: str = Field(default="", description="For example: 'YourName your.email@domain.com'")
    sec_requests_per_second: float = 8.0

    # LLM
    llm_provider: Literal["bedrock", "anthropic"] = "bedrock"
    aws_region: str = "us-east-1"
    agent_model: str = "anthropic.claude-opus-5-5"
    fallback_model: str = "anthropic.claude-opus-4-8"
    judge_model: str = "anthropic.claude-sonnet-5-5"
    agent_effort: Literal["low", "medium", "high", "xhigh", "max"] = "high"
    planner_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    max_agent_iterations: int = 8
    max_synthesis_attempts: int = 2
    # "postgres" stores every graph run in Postgres (LangGraph checkpointer), so runs can be inspected and resumed.
    checkpointer: Literal["none", "postgres"] = "none"

    # Embeddings
    embedding_provider: Literal["bedrock", "hashing"] = "bedrock"
    embedding_model: str = "amazon.titan-embed-text-v2:0"
    embedding_dim: int = 1024

    # Retrieval
    search_candidates: int = 40
    search_top_k: int = 8
    rrf_k: int = 60
    rerank_provider: Literal["none", "bedrock"] = "none"
    rerank_model: str = "cohere.rerank-v3-5:0"

    # Observability
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "https://cloud.langfuse.com"
    release: str = "dev"

    @property
    def langfuse_enabled(self) -> bool:
        return bool(self.langfuse_public_key and self.langfuse_secret_key)


@lru_cache
def get_settings() -> Settings:
    return Settings()
