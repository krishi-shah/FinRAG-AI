"""Integration tests against a real Postgres with pgvector (FINRAG_TEST_DATABASE_URL)."""

import pytest

from finrag.db.repository import PgRepository, SearchFilters, to_or_tsquery
from finrag.ingest.embeddings import HashingEmbedder
from finrag.tools.registry import ToolRunner

pytestmark = pytest.mark.db


def test_to_or_tsquery():
    assert to_or_tsquery("What was Apple's iPhone revenue?") == "what | was | apple | iphone | revenue"
    assert to_or_tsquery("!!") == ""


def test_hybrid_search_finds_the_table(seeded_engine):
    repo = PgRepository(seeded_engine)
    q = "iPhone net sales by category"
    hits = repo.hybrid_search(
        q, HashingEmbedder().embed_query(q), SearchFilters(ticker="aapl"), candidates=20, top_k=5, rrf_k=60
    )
    assert hits, "expected results"
    table = next(h for h in hits[:2] if h.kind == "table")
    assert "200,583" in table.text and table.text.startswith(
        "The following table shows net sales by category"
    )
    assert set(table.ranks) == {"dense", "sparse"}
    assert table.section == "7" and table.accession == "0000320193-23-000106"


def test_filters_apply(seeded_engine):
    repo = PgRepository(seeded_engine)
    emb = HashingEmbedder().embed_query("risk")
    assert (
        repo.hybrid_search("risk", emb, SearchFilters(ticker="MSFT"), candidates=20, top_k=5, rrf_k=60) == []
    )
    hits = repo.hybrid_search(
        "competitive markets",
        emb,
        SearchFilters(ticker="AAPL", section="1A"),
        candidates=20,
        top_k=5,
        rrf_k=60,
    )
    assert hits and all(h.section == "1A" for h in hits)
    assert (
        repo.hybrid_search("x", emb, SearchFilters(fiscal_year=2019), candidates=20, top_k=5, rrf_k=60) == []
    )


def test_distinct_chunks_with_same_prefix_are_not_merged(seeded_engine):
    """v1 fused results keyed on text[:100], merging different chunks that start alike. v2 keys on chunk id."""
    repo = PgRepository(seeded_engine)
    q = "Total net sales"
    hits = repo.hybrid_search(
        q, HashingEmbedder().embed_query(q), SearchFilters(), candidates=40, top_k=40, rrf_k=60
    )
    assert len({h.chunk_id for h in hits}) == len(hits)


def test_fact_lookup_and_concepts(seeded_engine):
    repo = PgRepository(seeded_engine)
    rows = repo.get_facts("AAPL", "RevenueFromContractWithCustomerExcludingAssessedTax", 2022, "FY")
    assert [r.value for r in rows] == [394328000000.0]
    concepts = repo.find_concepts("AAPL", "income")
    assert concepts[0][0] == "NetIncomeLoss"


def test_reingest_is_idempotent(seeded_engine, tenk_html, companyfacts):
    from datetime import date

    from sqlalchemy import text

    from finrag.ingest.pipeline import FilingMeta, ingest_document, load_facts

    meta = FilingMeta(
        "0000320193-23-000106",
        "0000320193",
        "AAPL",
        "Apple Inc.",
        "10-K",
        2023,
        "FY",
        date(2023, 9, 30),
        date(2023, 11, 3),
        "x.htm",
        "https://x",
    )
    assert ingest_document(seeded_engine, HashingEmbedder(), meta, tenk_html) == 0
    load_facts(seeded_engine, companyfacts, "AAPL")
    with seeded_engine.connect() as conn:
        assert (
            conn.execute(text("SELECT count(*) FROM facts")).scalar() == 10
        )  # 6 revenue + 2 net income + 2 cash values; dei facts are not loaded


def test_tools_end_to_end_on_the_database(seeded_engine):
    runner = ToolRunner(PgRepository(seeded_engine), HashingEmbedder(), top_k=4)
    store = {}
    out = runner.run(
        "get_xbrl_fact",
        {
            "ticker": "AAPL",
            "concept": "RevenueFromContractWithCustomerExcludingAssessedTax",
            "fiscal_year": None,
            "fiscal_period": "FY",
        },
        store,
    )
    assert not out.is_error and len(out.evidence_ids) == 3
    by_year = {store[i]["source"]["fiscal_year"]: i for i in out.evidence_ids}
    calc = runner.run(
        "calculate",
        {
            "expression": "pct_change(a, b)",
            "variables": [
                {"name": "a", "value": 394328000000, "evidence_id": by_year[2022]},
                {"name": "b", "value": 383285000000, "evidence_id": by_year[2023]},
            ],
        },
        store,
    )
    assert not calc.is_error and "-2.80046" in calc.content
    search = runner.run(
        "search_filings",
        {
            "query": "Services net sales increase reasons",
            "ticker": "AAPL",
            "form": "10-K",
            "fiscal_year": 2023,
            "section": "7",
        },
        store,
    )
    assert not search.is_error and search.content.startswith("[C")
    listing = runner.run("list_filings", {"ticker": "AAPL", "form": None}, store)
    assert '"fiscal_year": 2023' in listing.content


def test_ablation_modes(seeded_engine):
    repo = PgRepository(seeded_engine)
    q = "iPhone net sales"
    emb = HashingEmbedder().embed_query(q)
    dense = repo.hybrid_search(q, emb, SearchFilters(), candidates=20, top_k=5, rrf_k=60, mode="dense")
    sparse = repo.hybrid_search(q, emb, SearchFilters(), candidates=20, top_k=5, rrf_k=60, mode="sparse")
    assert dense and all(set(h.ranks) == {"dense"} for h in dense)
    assert sparse and all(set(h.ranks) == {"sparse"} for h in sparse)


def test_disabled_tools_are_hidden_and_refused(seeded_engine):
    runner = ToolRunner(PgRepository(seeded_engine), HashingEmbedder(), disabled_tools=["calculate"])
    assert "calculate" not in [t["name"] for t in runner.schemas]
    assert runner.run("calculate", {"expression": "1", "variables": []}, {}).is_error


def test_load_facts_handles_a_real_company_sized_file(seeded_engine):
    """Postgres accepts at most 65,535 parameters per statement; a large company has tens of thousands of facts."""
    from finrag.ingest.pipeline import load_facts

    n = 5001
    row = {"start": "2022-01-01", "end": "2022-12-31", "fy": 2022, "fp": "FY", "form": "10-K"}
    rows = [{**row, "accn": f"0000000001-23-{i:06d}", "val": i, "filed": "2023-02-01"} for i in range(n)]
    facts = {"cik": 1, "facts": {"us-gaap": {"Assets": {"label": "Assets", "units": {"USD": rows}}}}}

    assert load_facts(seeded_engine, facts, "BIG") == n
    assert len(PgRepository(seeded_engine).get_facts("BIG", "Assets", 2022, "FY")) > 0
