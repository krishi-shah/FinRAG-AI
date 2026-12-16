.PHONY: install up down migrate ingest demo api ui test test-db lint format typecheck eval-smoke eval-full retrieval-bench clean

TICKERS ?= AAPL MSFT NVDA AMZN GOOGL
TEST_DB ?= postgresql+psycopg://postgres:postgres@localhost:5432/finrag_test

install:
	uv venv && uv pip install -e ".[dev,evals,ui]"

up:
	docker compose up -d --build

down:
	docker compose down

migrate:
	alembic upgrade head

ingest:
	finrag-ingest edgar --tickers $(TICKERS) --forms 10-K 10-Q --limit 6

demo:  ## offline: ingest the test fixture with hashing embeddings
	FINRAG_EMBEDDING_PROVIDER=hashing finrag-ingest local --html tests/fixtures/aapl_10k_excerpt.htm --ticker AAPL --company "Apple Inc." --fiscal-year 2023

api:
	uvicorn finrag.api.main:app --reload --port 8000

ui:
	streamlit run ui/streamlit_app.py

test:
	pytest

test-db:
	FINRAG_TEST_DATABASE_URL=$(TEST_DB) pytest --cov=finrag --cov-report=term-missing

lint:
	ruff check . && ruff format --check .

format:
	ruff format . && ruff check --fix .

typecheck:
	mypy finrag evals

eval-smoke:
	finrag-eval --suite smoke --tag smoke

eval-full:
	python -m evals.build_xbrl_questions --tickers $(TICKERS) --years 2022 2023 2024
	finrag-eval --suite full --ragas --tag full

retrieval-bench:
	python -m evals.retrieval_bench --k 5 10

clean:
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
	rm -rf .pytest_cache .ruff_cache .mypy_cache htmlcov .coverage
