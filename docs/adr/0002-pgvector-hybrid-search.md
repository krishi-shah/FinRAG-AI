# ADR 0002: Postgres with pgvector and hybrid search in one query

Status: accepted

## Context

v1 kept FAISS and BM25 indexes in process memory, rebuilt at startup, with no metadata filtering. Questions about filings are almost always scoped (a ticker, a fiscal year, a form, a section), exact terms matter (line item names, segment names), and XBRL facts need a relational home anyway.

## Decision

Store filings, chunks and XBRL facts in PostgreSQL 16 with pgvector. Chunks carry a 1024 dimension Titan V2 embedding with an HNSW cosine index and a generated `tsvector` with a GIN index. Search runs a dense branch and a full text branch in one SQL statement, each with the metadata filters applied, and fuses them with reciprocal rank fusion (k = 60) keyed by chunk id. `hnsw.iterative_scan = relaxed_order` keeps filtered vector search from returning too few rows. Reranking with Cohere Rerank 3.5 on Bedrock is an optional second stage. Schema changes go through Alembic.

## Consequences

* One managed database (RDS) instead of a vector service plus an index file; backups, migrations and filters come for free.
* Hybrid, dense only and sparse only are a setting (`search_mode`), so `evals/retrieval_bench.py` and the full eval can compare them.
* At the scale of a few thousand filings HNSW in Postgres is ample. Beyond tens of millions of chunks a dedicated vector store or partitioning would need revisiting.
