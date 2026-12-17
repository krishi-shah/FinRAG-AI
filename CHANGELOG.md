# Changelog

## [Unreleased]

### Added
- Ollama provider for the chat model and embeddings, so the whole stack can run locally for free
- `FINRAG_MAX_EVIDENCE_CHARS` setting to bound the writer's prompt for small context windows
- Demo video in the README

### Changed
- Redesigned the Streamlit UI: the answer and its claims sit next to the calculations and sources. It now needs Streamlit 1.50 or newer

### Fixed
- The UI reports agent errors instead of ignoring them, and shows dollar amounts as text instead of LaTeX

## [3.0.0] - 2026-12-16

Rebuilt from scratch as an agent. v2 is preserved in `legacy/`.

### Added
- LangGraph agent: plan, tool loop, structured synthesis, deterministic verifier with one retry
- Tools: hybrid filing search, XBRL concept search and fact lookup, calculator with evidence checked inputs, filing list
- Claude on Amazon Bedrock (Opus 5.5 agent, Sonnet 5.5 judge) with structured outputs, strict tools, prompt caching and client side refusal fallback; first party API as an option
- PostgreSQL 16 with pgvector: HNSW plus full text hybrid search fused with RRF in one query, Alembic migrations
- SEC EDGAR ingestion: rate limited client with caching, 10-K and 10-Q section parser, table aware chunking, XBRL facts
- FastAPI service with SSE streaming and feedback; Streamlit client
- Evals: deterministic metrics, rubric based LLM judge with kappa calibration, RAGAS, retrieval benchmark, XBRL generated and FinanceBench datasets, threshold gate, ablation switches
- Langfuse tracing for graph runs, LLM calls, tools, verifier and eval scores
- Terraform for VPC, RDS, ECR, ECS Fargate, ALB, scheduled ingestion, IAM, GitHub OIDC and budget alerts
- CI with lint, mypy, tests against pgvector and a smoke eval gate; deploy workflow

### Removed
- FAISS index, BM25 in memory index, FinBERT sentiment and the LangChain RetrievalQA chain (see `legacy/`)
- Unverified evaluation numbers from the README

## [2.0.0] - 2025-07-07

### Added
- **LangChain Integration**: Full RAG orchestration using LangChain with `RetrievalQA` chains and `RecursiveCharacterTextSplitter`
- **Hybrid Retrieval**: Combined BM25 sparse + FAISS dense retrieval with configurable alpha weighting (Reciprocal Rank Fusion)
- **Cross-Encoder Reranking**: Two-stage retrieval with `ms-marco-MiniLM-L-6-v2` for improved precision
- **SEC EDGAR Integration**: Automated download and parsing of 10-K/10-Q filings from SEC EDGAR API
- **Expanded Knowledge Base**: 12 real SEC filing excerpts from Apple, Tesla, Microsoft, and Amazon (FY2023)
- **Proper Chunking**: Overlapping text windows (512 chars, 128 overlap) using recursive character splitting
- **Evaluation Framework**: Industry-standard metrics (context recall, context precision, faithfulness, answer relevance)
- **Experiment Tracking**: Ablation study framework comparing chunking strategies and retrieval modes
- **Golden QA Set**: Expanded from 10 to 25 question-answer pairs with real financial data
- **Docker Support**: Dockerfile and docker-compose for single-command deployment
- **Structured Logging**: Replaced print statements with Python logging module
- **Index Persistence**: FAISS index save/load wired into application startup
- **Pipeline Configuration**: All RAG parameters configurable via environment variables
- **UI Enhancements**: Retrieval explainability panel, pipeline config sidebar, experiment dashboard
- **Proper Packaging**: `pyproject.toml`, `__init__.py` files, removed sys.path hacks

### Changed
- Evaluation metrics upgraded from token overlap to embedding-based semantic evaluation
- CI/CD pipeline enhanced with model caching, linting (ruff), and evaluation gating
- Requirements updated to include LangChain, rank-bm25, and removed unused packages
- README rewritten with updated architecture diagrams and benchmark results

### Removed
- Unused dependencies: `newspaper3k`, `nltk`, `scikit-learn`
- Dead code: Yahoo Finance references, unused Pinecone stubs

## [1.0.0] - 2025-01-15

### Added
- Initial RAG pipeline with FAISS vector search
- Sentence-transformers (MiniLM) embeddings
- FinBERT sentiment analysis
- Streamlit UI with dark theme
- Basic evaluation framework
- GitHub Actions CI
- PDF report parser
- News scraper with NewsAPI
