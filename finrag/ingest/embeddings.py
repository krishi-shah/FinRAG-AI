"""Embedding providers. Production uses Titan Text Embeddings V2 on Bedrock; tests use a deterministic hashing embedder."""

from __future__ import annotations

import hashlib
import json
import math
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Protocol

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
    return HashingEmbedder(s.embedding_dim)
