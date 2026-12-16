"""Read side of the database: hybrid search, filing listings and XBRL fact lookups.

The tools depend on the `Repository` protocol, so unit tests can swap in an in memory fake.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Protocol

from sqlalchemy import Engine, text


@dataclass(frozen=True)
class SearchFilters:
    ticker: str | None = None
    form: str | None = None
    fiscal_year: int | None = None
    section: str | None = None


@dataclass
class SearchHit:
    chunk_id: int
    text: str
    context: str
    section: str
    section_title: str
    kind: str
    ticker: str
    form: str
    fiscal_year: int | None
    fiscal_period: str | None
    accession: str
    url: str
    score: float = 0.0
    ranks: dict[str, int] = field(default_factory=dict)


@dataclass
class FilingInfo:
    accession: str
    ticker: str
    company_name: str
    form: str
    fiscal_year: int | None
    fiscal_period: str | None
    period_of_report: date | None
    filed_at: date
    url: str
    chunk_count: int


@dataclass
class FactRow:
    id: int
    cik: str
    ticker: str
    concept: str
    label: str
    unit: str
    value: float
    fiscal_year: int | None
    fiscal_period: str | None
    form: str
    period_start: date | None
    period_end: date
    accession: str
    filed_at: date


class Repository(Protocol):
    def hybrid_search(
        self,
        query: str,
        query_embedding: list[float],
        filters: SearchFilters,
        *,
        candidates: int,
        top_k: int,
        rrf_k: int,
        mode: str = "hybrid",
    ) -> list[SearchHit]: ...

    def list_filings(self, ticker: str, form: str | None = None, limit: int = 20) -> list[FilingInfo]: ...

    def get_facts(
        self, ticker: str, concept: str, fiscal_year: int | None = None, fiscal_period: str | None = None
    ) -> list[FactRow]: ...

    def find_concepts(self, ticker: str, keyword: str, limit: int = 15) -> list[tuple[str, str, str]]: ...


_TOKEN = re.compile(r"[a-z0-9]+")


def to_or_tsquery(query: str) -> str:
    """Turn a natural language question into an OR tsquery, so BM25 style recall isn't killed by AND semantics."""
    tokens = [t for t in _TOKEN.findall(query.lower()) if len(t) > 1]
    seen: list[str] = []
    for t in tokens:
        if t not in seen:
            seen.append(t)
    return " | ".join(seen)


_FILTER_SQL = """
      (CAST(:ticker AS text) IS NULL OR f.ticker = :ticker)
  AND (CAST(:form AS text) IS NULL OR f.form = :form)
  AND (CAST(:fiscal_year AS int) IS NULL OR f.fiscal_year = :fiscal_year)
  AND (CAST(:section AS text) IS NULL OR c.section = :section)
"""

# Reciprocal Rank Fusion of a pgvector cosine search and a Postgres full text search, in one round trip.
HYBRID_SQL = f"""
WITH dense AS (
    SELECT c.id, row_number() OVER (ORDER BY c.embedding <=> CAST(:qvec AS vector)) AS rank
    FROM chunks c JOIN filings f ON f.id = c.filing_id
    WHERE c.embedding IS NOT NULL AND {_FILTER_SQL}
    ORDER BY c.embedding <=> CAST(:qvec AS vector)
    LIMIT :dense_limit
),
sparse AS (
    SELECT c.id, row_number() OVER (ORDER BY ts_rank_cd(c.tsv, q) DESC) AS rank
    FROM chunks c JOIN filings f ON f.id = c.filing_id, to_tsquery('english', :tsq) q
    WHERE :tsq <> '' AND c.tsv @@ q AND {_FILTER_SQL}
    ORDER BY ts_rank_cd(c.tsv, q) DESC
    LIMIT :sparse_limit
),
fused AS (
    SELECT id,
           SUM(1.0 / (:rrf_k + rank)) AS score,
           MIN(rank) FILTER (WHERE src = 'dense') AS dense_rank,
           MIN(rank) FILTER (WHERE src = 'sparse') AS sparse_rank
    FROM (
        SELECT id, rank, 'dense' AS src FROM dense
        UNION ALL
        SELECT id, rank, 'sparse' AS src FROM sparse
    ) u
    GROUP BY id
)
SELECT c.id, c.text, c.context, c.section, c.section_title, c.kind,
       f.ticker, f.form, f.fiscal_year, f.fiscal_period, f.accession, f.url,
       fu.score, fu.dense_rank, fu.sparse_rank
FROM fused fu
JOIN chunks c ON c.id = fu.id
JOIN filings f ON f.id = c.filing_id
ORDER BY fu.score DESC, c.id
LIMIT :top_k
"""


class PgRepository:
    def __init__(self, engine: Engine):
        self.engine = engine

    def hybrid_search(
        self,
        query: str,
        query_embedding: list[float],
        filters: SearchFilters,
        *,
        candidates: int = 40,
        top_k: int = 8,
        rrf_k: int = 60,
        mode: str = "hybrid",
    ) -> list[SearchHit]:
        """mode "dense" or "sparse" turns off the other retriever, for ablations."""
        params = {
            "qvec": _vector_literal(query_embedding),
            "tsq": to_or_tsquery(query),
            "dense_limit": 0 if mode == "sparse" else candidates,
            "sparse_limit": 0 if mode == "dense" else candidates,
            "candidates": candidates,
            "top_k": top_k,
            "rrf_k": rrf_k,
            "ticker": filters.ticker.upper() if filters.ticker else None,
            "form": filters.form,
            "fiscal_year": filters.fiscal_year,
            "section": filters.section,
        }
        stmt = text(HYBRID_SQL)
        with self.engine.connect() as conn:
            rows = conn.execute(stmt, params).mappings().all()
        hits = []
        for r in rows:
            ranks = {}
            if r["dense_rank"] is not None:
                ranks["dense"] = int(r["dense_rank"])
            if r["sparse_rank"] is not None:
                ranks["sparse"] = int(r["sparse_rank"])
            hits.append(
                SearchHit(
                    chunk_id=r["id"],
                    text=r["text"],
                    context=r["context"],
                    section=r["section"],
                    section_title=r["section_title"],
                    kind=r["kind"],
                    ticker=r["ticker"],
                    form=r["form"],
                    fiscal_year=r["fiscal_year"],
                    fiscal_period=r["fiscal_period"],
                    accession=r["accession"],
                    url=r["url"],
                    score=float(r["score"]),
                    ranks=ranks,
                )
            )
        return hits

    def list_filings(self, ticker: str, form: str | None = None, limit: int = 20) -> list[FilingInfo]:
        sql = text(
            """
            SELECT f.accession, f.ticker, f.company_name, f.form, f.fiscal_year, f.fiscal_period,
                   f.period_of_report, f.filed_at, f.url, count(c.id) AS chunk_count
            FROM filings f LEFT JOIN chunks c ON c.filing_id = f.id
            WHERE f.ticker = :ticker AND (CAST(:form AS text) IS NULL OR f.form = :form)
            GROUP BY f.id
            ORDER BY f.filed_at DESC
            LIMIT :limit
            """
        )
        with self.engine.connect() as conn:
            rows = (
                conn.execute(sql, {"ticker": ticker.upper(), "form": form, "limit": limit}).mappings().all()
            )
        return [FilingInfo(**dict(r)) for r in rows]

    def get_facts(
        self, ticker: str, concept: str, fiscal_year: int | None = None, fiscal_period: str | None = None
    ) -> list[FactRow]:
        # A value is restated in later filings; keep the latest filed version of each period.
        sql = text(
            """
            SELECT DISTINCT ON (period_start, period_end, unit)
                   id, cik, ticker, concept, label, unit, value, fiscal_year, fiscal_period, form,
                   period_start, period_end, accession, filed_at
            FROM facts
            WHERE ticker = :ticker AND concept = :concept
              AND (CAST(:fy AS int) IS NULL OR fiscal_year = :fy)
              AND (CAST(:fp AS text) IS NULL OR fiscal_period = :fp)
            ORDER BY period_start, period_end, unit, filed_at DESC
            """
        )
        with self.engine.connect() as conn:
            rows = (
                conn.execute(
                    sql,
                    {"ticker": ticker.upper(), "concept": concept, "fy": fiscal_year, "fp": fiscal_period},
                )
                .mappings()
                .all()
            )
        return [FactRow(**{**dict(r), "value": float(r["value"])}) for r in rows]

    def find_concepts(self, ticker: str, keyword: str, limit: int = 15) -> list[tuple[str, str, str]]:
        sql = text(
            """
            SELECT concept, max(label) AS label, max(unit) AS unit
            FROM facts
            WHERE ticker = :ticker AND (concept ILIKE :kw OR label ILIKE :kw)
            GROUP BY concept
            ORDER BY count(*) DESC
            LIMIT :limit
            """
        )
        with self.engine.connect() as conn:
            rows = conn.execute(sql, {"ticker": ticker.upper(), "kw": f"%{keyword}%", "limit": limit}).all()
        return [(r[0], r[1], r[2]) for r in rows]


def _vector_literal(vec: list[float]) -> str:
    return "[" + ",".join(f"{x:.7g}" for x in vec) + "]"
