"""Embedding providers. Production uses Titan Text Embeddings V2 on Bedrock; Ollama runs a
free local model; tests use a deterministic hashing embedder."""

from __future__ import annotations

import hashlib
import json
import math
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Protocol

import httpx

from finrag.config import Settings, get_settings


class Embedder(Protocol):
    dim: int

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class BedrockTitanEmbedder:
    """Titan Text Embeddings V2 takes one text per call, so documents are embedded with a small thread pool."""

    def __init__(self, model_id: str, region: str, dim: int = 1024, workers: int = 8):
        import boto3

        self.model_id = model_id
        self.dim = dim
        self.workers = workers
        self._client = boto3.client("bedrock-runtime", region_name=region)

    def _embed(self, text: str) -> list[float]:
        body = json.dumps({"inputText": text[:40000], "dimensions": self.dim, "normalize": True})
        resp = self._client.invoke_model(modelId=self.model_id, body=body, contentType="application/json")
        return json.loads(resp["body"].read())["embedding"]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            return list(pool.map(self._embed, texts))

    def embed_query(self, text: str) -> list[float]:
        return self._embed(text)


class OllamaEmbedder:
    """A local embedding model served by Ollama. Vectors from different models are not comparable, so a database
    must be ingested and queried with the same one."""

    def __init__(
        self, model: str, url: str, dim: int = 1024, batch_size: int = 16, client: httpx.Client | None = None
    ):
        self.model = model
        self.dim = dim
        self.batch_size = batch_size
        self._client = client or httpx.Client(base_url=url, timeout=600)
        # Qwen3 embedding models are trained with an instruction on the query side only.
        self._query_prefix = (
            "Instruct: Given a question about SEC filings, retrieve passages that answer it\nQuery: "
            if model.startswith("qwen3-embedding")
            else ""
        )

    def _embed(self, texts: list[str]) -> list[list[float]]:
        r = self._client.post(
            "/api/embed", json={"model": self.model, "input": texts, "dimensions": self.dim}
        )
        if r.is_error:
            raise RuntimeError(f"Ollama error {r.status_code} for {self.model}: {r.text}")
        vectors = r.json()["embeddings"]
        for v in vectors:
            if len(v) != self.dim:
                raise ValueError(f"{self.model} returned {len(v)} dimensions, the database needs {self.dim}")
        return vectors

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), self.batch_size):
            out.extend(self._embed(texts[i : i + self.batch_size]))
        return out

    def embed_query(self, text: str) -> list[float]:
        return self._embed([self._query_prefix + text])[0]


_TOKEN = re.compile(r"[a-z0-9]+")


class HashingEmbedder:
    """Feature hashing of unigrams and bigrams. Not semantic, but deterministic, offline and good enough
    for tests and a no credentials demo."""

    def __init__(self, dim: int = 1024):
        self.dim = dim

    def _vec(self, text: str) -> list[float]:
        tokens = _TOKEN.findall(text.lower())
        feats = tokens + [f"{a}_{b}" for a, b in zip(tokens, tokens[1:], strict=False)]
        v = [0.0] * self.dim
        for f in feats:
            h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "little")
            v[h % self.dim] += 1.0 if (h >> 63) & 1 else -1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vec(text)


def build_embedder(settings: Settings | None = None) -> Embedder:
    s = settings or get_settings()
    if s.embedding_provider == "bedrock":
        return BedrockTitanEmbedder(s.embedding_model, s.aws_region, s.embedding_dim)
    if s.embedding_provider == "ollama":
        return OllamaEmbedder(s.embedding_model, s.ollama_url, s.embedding_dim)
    return HashingEmbedder(s.embedding_dim)
