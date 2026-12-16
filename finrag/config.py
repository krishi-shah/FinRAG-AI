"""Central settings, read from environment variables (prefix FINRAG_) or a .env file."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FINRAG_", env_file=".env", extra="ignore")

    # Storage
    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/finrag"
    # On AWS the password comes from the RDS managed secret, so the URL is assembled from parts when db_host is set.
    db_host: str = ""
    db_port: int = 5432
    db_name: str = "finrag"
    db_user: str = ""
    db_password: str = ""
    raw_cache_dir: str = "data/raw"

    # SEC EDGAR. The SEC asks automated clients to identify themselves with a real contact.
    sec_user_agent: str = Field(default="", description="For example: 'YourName your.email@domain.com'")
    sec_requests_per_second: float = 8.0

    # LLM
    llm_provider: Literal["bedrock", "anthropic", "ollama"] = "bedrock"
    aws_region: str = "us-east-1"
    agent_model: str = "anthropic.claude-opus-5-5"
    fallback_model: str = "anthropic.claude-opus-4-8"
    judge_model: str = "anthropic.claude-sonnet-5-5"
    agent_effort: Literal["low", "medium", "high", "xhigh", "max"] = "high"
    planner_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    max_agent_iterations: int = 8
    max_evidence_chars: int = Field(
        default=400_000, description="Bounds the writer's prompt; lower it for small local models."
    )
    max_synthesis_attempts: int = 2
    disabled_tools: list[str] = Field(default_factory=list, description="Tool names to hide (ablations).")
    # Local models through Ollama (llm_provider or embedding_provider set to "ollama")
    ollama_url: str = "http://localhost:11434"
    ollama_num_ctx: int = 16384
    ollama_think: bool = False
    ollama_timeout_seconds: float = 900.0
    # "postgres" stores every graph run in Postgres (LangGraph checkpointer), so runs can be inspected and resumed.
    checkpointer: Literal["none", "postgres"] = "none"

    # Embeddings
    embedding_provider: Literal["bedrock", "ollama", "hashing"] = "bedrock"
    embedding_model: str = "amazon.titan-embed-text-v2:0"
    embedding_dim: int = 1024

    # Retrieval
    search_candidates: int = 40
    search_top_k: int = 8
    rrf_k: int = 60
    search_mode: Literal["hybrid", "dense", "sparse"] = "hybrid"  # dense or sparse only for ablations
    rerank_provider: Literal["none", "bedrock"] = "none"
    rerank_model: str = "cohere.rerank-v3-5:0"

    # Observability
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "https://cloud.langfuse.com"
    release: str = "dev"

    @model_validator(mode="after")
    def _assemble_database_url(self) -> Settings:
        if self.db_host:
            from urllib.parse import quote_plus

            self.database_url = (
                f"postgresql+psycopg://{quote_plus(self.db_user)}:{quote_plus(self.db_password)}"
                f"@{self.db_host}:{self.db_port}/{self.db_name}?sslmode=require"
            )
        return self

    @property
    def langfuse_enabled(self) -> bool:
        return bool(self.langfuse_public_key and self.langfuse_secret_key)


@lru_cache
def get_settings() -> Settings:
    return Settings()
