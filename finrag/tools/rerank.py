"""Optional second stage reranking with a Bedrock hosted rerank model (Cohere Rerank 3.5 by default)."""

from __future__ import annotations

from typing import Protocol

from finrag.db.repository import SearchHit


class Reranker(Protocol):
    def rerank(self, query: str, hits: list[SearchHit], top_k: int) -> list[SearchHit]: ...


class NoopReranker:
    def rerank(self, query: str, hits: list[SearchHit], top_k: int) -> list[SearchHit]:
        return hits[:top_k]


class BedrockReranker:
    def __init__(self, model_id: str, region: str):
        import boto3

        self._client = boto3.client("bedrock-agent-runtime", region_name=region)
        self._model_arn = f"arn:aws:bedrock:{region}::foundation-model/{model_id}"

    def rerank(self, query: str, hits: list[SearchHit], top_k: int) -> list[SearchHit]:
        if not hits:
            return []
        resp = self._client.rerank(
            queries=[{"type": "TEXT", "textQuery": {"text": query}}],
            sources=[
                {
                    "type": "INLINE",
                    "inlineDocumentSource": {
                        "type": "TEXT",
                        "textDocument": {"text": f"{h.context}\n{h.text}"[:8000]},
                    },
                }
                for h in hits
            ],
            rerankingConfiguration={
                "type": "BEDROCK_RERANKING_MODEL",
                "bedrockRerankingConfiguration": {
                    "numberOfResults": min(top_k, len(hits)),
                    "modelConfiguration": {"modelArn": self._model_arn},
                },
            },
        )
        out: list[SearchHit] = []
        for r in resp["results"]:
            hit = hits[r["index"]]
            hit.ranks["rerank"] = len(out) + 1
            hit.score = float(r["relevanceScore"])
            out.append(hit)
        return out
