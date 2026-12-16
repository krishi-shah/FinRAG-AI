from finrag.ingest.chunker import chunk_sections, context_header
from finrag.ingest.section_parser import _merge_cells, parse_filing_html


def test_items_are_found_and_toc_is_skipped(tenk_html):
    sections = parse_filing_html(tenk_html, "10-K")
    items = [s.item for s in sections]
    assert items == ["0", "1", "1A", "7", "8"]
    mdna = next(s for s in sections if s.item == "7")
    assert mdna.title.startswith("Management's Discussion")
    assert any("decreased 3%" in b.text for b in mdna.blocks)


def test_hidden_xbrl_header_and_comments_are_dropped(tenk_html):
    text = " ".join(b.text for s in parse_filing_html(tenk_html, "10-K") for b in s.blocks)
    assert "hidden xbrl facts" not in text
    assert "Test fixture" not in text


def test_tables_keep_numbers_with_their_labels(tenk_html):
    mdna = next(s for s in parse_filing_html(tenk_html, "10-K") if s.item == "7")
    table = next(b for b in mdna.blocks if b.kind == "table")
    iphone = next(line for line in table.text.splitlines() if line.startswith("| iPhone"))
    assert "$200,583" in iphone and "(2)%" in iphone and "$205,489" in iphone


def test_merge_cells_glues_currency_and_parentheses():
    assert _merge_cells(["Net", "$", "(1,234", ")", "5", "%"]) == ["Net", "$(1,234)", "5%"]


def test_table_chunks_carry_their_caption(tenk_html):
    chunks = chunk_sections(parse_filing_html(tenk_html, "10-K"))
    table_chunks = [c for c in chunks if c.kind == "table"]
    assert len(table_chunks) == 2
    assert table_chunks[0].text.startswith("The following table shows net sales by category")
    assert all(c.section in {"7", "8"} for c in table_chunks)


def test_chunks_never_cross_items(tenk_html):
    chunks = chunk_sections(parse_filing_html(tenk_html, "10-K"), max_tokens=40)
    for c in chunks:
        if c.section == "1A":
            assert "Fiscal 2023 Highlights" not in c.text


def test_long_tables_split_with_header_repeated():
    from finrag.ingest.section_parser import Block, Section

    rows = "\n".join(f"| row {i} | {i * 1000:,} |" for i in range(400))
    table = "| Item | Value |\n| (in millions) | 2023 |\n" + rows
    chunks = chunk_sections(
        [Section("8", "Financial Statements", [Block("table", table)])], table_max_tokens=300
    )
    assert len(chunks) > 3
    assert all(c.text.splitlines()[0] == "| Item | Value |" for c in chunks)


def test_context_header():
    h = context_header("Apple Inc.", "AAPL", "10-Q", 2024, "Q2", "I.2", "MD&A")
    assert h == "Apple Inc. (AAPL) 10-Q FY2024 Q2 | Item I.2: MD&A"


def test_10q_items_use_part_prefix():
    html = """<html><body>
    <div>PART I. FINANCIAL INFORMATION</div><div>Item 1. Financial Statements</div><div>statements here</div>
    <div>Item 2. Management's Discussion and Analysis</div><div>mdna text that is long enough</div>
    <div>PART II. OTHER INFORMATION</div><div>Item 1A. Risk Factors</div><div>risk text</div>
    </body></html>"""
    items = [s.item for s in parse_filing_html(html, "10-Q")]
    assert items == ["I.1", "I.2", "II.1A"]
