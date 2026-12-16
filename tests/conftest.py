from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"
TEST_DB_URL = os.getenv("FINRAG_TEST_DATABASE_URL")


@pytest.fixture
def tenk_html() -> str:
    return (FIXTURES / "aapl_10k_excerpt.htm").read_text(encoding="utf-8")


@pytest.fixture
def companyfacts() -> dict:
    return json.loads((FIXTURES / "aapl_companyfacts_excerpt.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def pg_engine():
    if not TEST_DB_URL:
        pytest.skip("set FINRAG_TEST_DATABASE_URL to run database tests")
    from sqlalchemy import text

    from finrag.db.models import Base
    from finrag.db.session import create_all, make_engine

    engine = make_engine(TEST_DB_URL)
    Base.metadata.drop_all(engine)
    create_all(engine)
    yield engine
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE facts, chunks, filings RESTART IDENTITY CASCADE"))
    engine.dispose()


@pytest.fixture
def seeded_engine(pg_engine, tenk_html, companyfacts):
    """A database holding the fixture 10-K (hashing embeddings) and its XBRL facts."""
    from datetime import date

    from sqlalchemy import text

    from finrag.ingest.embeddings import HashingEmbedder
    from finrag.ingest.pipeline import FilingMeta, ingest_document, load_facts

    with pg_engine.begin() as conn:
        conn.execute(text("TRUNCATE facts, chunks, filings RESTART IDENTITY CASCADE"))
    meta = FilingMeta(
        accession="0000320193-23-000106",
        cik="0000320193",
        ticker="AAPL",
        company_name="Apple Inc.",
        form="10-K",
        fiscal_year=2023,
        fiscal_period="FY",
        period_of_report=date(2023, 9, 30),
        filed_at=date(2023, 11, 3),
        primary_document="aapl-20230930.htm",
        url="https://www.sec.gov/Archives/edgar/data/320193/000032019323000106/aapl-20230930.htm",
    )
    ingest_document(pg_engine, HashingEmbedder(), meta, tenk_html)
    load_facts(pg_engine, companyfacts, "AAPL")
    return pg_engine
