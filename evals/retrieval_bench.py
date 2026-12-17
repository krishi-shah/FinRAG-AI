"""Retrieval benchmark: recall@k and MRR for hybrid vs dense only vs sparse only (and rerank, if configured).

    python -m evals.retrieval_bench --k 5 10

Uses evals/datasets/retrieval.jsonl. A hit is relevant when its text contains `substring` and, when given,
it comes from `section`.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from finrag.config import get_settings
from finrag.db.repository import PgRepository, SearchFilters, SearchHit
from finrag.db.session import get_engine
from finrag.ingest.embeddings import build_embedder


def is_relevant(hit: SearchHit, item: dict) -> bool:
    rel = item["relevant"]
    if "substring" in rel and rel["substring"] not in hit.text:
        return False
    return not ("section" in rel and hit.section != rel["section"])


def run(items: list[dict], ks: list[int], modes: list[str]) -> dict[str, dict[str, float]]:
    s = get_settings()
    repo = PgRepository(get_engine())
    embedder = build_embedder(s)
    depth = max(ks)
    report: dict[str, dict[str, float]] = {}
    for mode in modes:
        recall = {k: 0 for k in ks}
        rr = 0.0
        for item in items:
            filters = SearchFilters(
                ticker=item.get("ticker"), fiscal_year=item.get("fiscal_year"), form=item.get("form")
            )
            hits = repo.hybrid_search(
                item["query"],
                embedder.embed_query(item["query"]),
                filters,
                candidates=s.search_candidates,
                top_k=depth,
                rrf_k=s.rrf_k,
                mode=mode,
            )
            first = next((i for i, h in enumerate(hits) if is_relevant(h, item)), None)
            if first is not None:
                rr += 1 / (first + 1)
                for k in ks:
                    recall[k] += first < k
        n = len(items) or 1
        report[mode] = {**{f"recall@{k}": recall[k] / n for k in ks}, "mrr": rr / n}
    return report


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--dataset", default=str(Path(__file__).parent / "datasets" / "retrieval.jsonl"))
    p.add_argument("--k", nargs="+", type=int, default=[5, 10])
    p.add_argument("--modes", nargs="+", default=["hybrid", "dense", "sparse"])
    args = p.parse_args()
    items = [
        json.loads(line)
        for line in Path(args.dataset).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    report = run(items, args.k, args.modes)
    print(f"{len(items)} queries")
    for mode, vals in report.items():
        print(f"{mode:>7}: " + "  ".join(f"{k} {v:.3f}" for k, v in vals.items()))


if __name__ == "__main__":
    main()
