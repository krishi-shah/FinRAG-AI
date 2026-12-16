from finrag.agent.schemas import Claim, FinAnswer, Quote
from finrag.agent.verify import cited_ids, verify_answer
from finrag.tools.calculator import run_calculation
from finrag.tools.evidence import add_evidence


def store():
    s = {}
    add_evidence(s, "F1", "fact", "AAPL Revenue fiscal year 2023 FY: 383,285,000,000 USD", {})
    add_evidence(s, "F2", "fact", "AAPL Revenue fiscal year 2022 FY: 394,328,000,000 USD", {})
    add_evidence(
        s,
        "C7",
        "chunk",
        "Apple (AAPL) 10-K FY2023 | Item 7\nThe decrease in net sales during 2023 was driven by "
        "lower net sales of Mac and iPhone, partially offset by higher net sales of Services.",
        {},
    )
    run_calculation(
        s,
        "pct_change(a, b)",
        [
            {"name": "a", "value": 394328e6, "evidence_id": "F2"},
            {"name": "b", "value": 383285e6, "evidence_id": "F1"},
        ],
    )
    return s


def good_answer(**overrides):
    base = dict(
        answer="Apple's FY2023 revenue was $383.3 billion [F1], down 2.8% [K1] from $394.3 billion [F2], driven by "
        "lower Mac and iPhone sales [C7].",
        claims=[
            Claim(text="FY2023 revenue was $383.3 billion", evidence_ids=["F1"]),
            Claim(text="Revenue fell 2.8% from $394.3 billion", evidence_ids=["K1", "F2"]),
            Claim(text="The decline was driven by lower Mac and iPhone sales", evidence_ids=["C7"]),
        ],
        quotes=[Quote(evidence_id="C7", quote="driven by lower net sales of Mac and iPhone")],
        insufficient_evidence=False,
        confidence="high",
    )
    base.update(overrides)
    return FinAnswer(**base)


def test_good_answer_passes():
    assert verify_answer(good_answer(), store()) == []


def test_unknown_citation_fails():
    a = good_answer(answer="Revenue was $383.3 billion [F1, F99].")
    assert any("F99" in e for e in verify_answer(a, store()))


def test_fabricated_quote_fails():
    a = good_answer(quotes=[Quote(evidence_id="C7", quote="driven by record demand for Vision Pro")])
    assert any("quote is not in C7" in e for e in verify_answer(a, store()))


def test_unsupported_number_in_claim_fails():
    a = good_answer(claims=[Claim(text="FY2023 revenue was $390.1 billion", evidence_ids=["F1"])])
    errors = verify_answer(a, store())
    assert any("$390.1 billion" in e for e in errors)


def test_number_only_in_answer_text_fails():
    a = good_answer(answer=good_answer().answer + " Gross margin was 44.1%.")
    assert any("44.1%" in e for e in verify_answer(a, store()))


def test_complete_answer_needs_claims():
    a = good_answer(claims=[], quotes=[])
    assert any("no claims" in e for e in verify_answer(a, store()))


def test_insufficient_evidence_answer_may_have_no_claims():
    a = FinAnswer(
        answer="The ingested filings do not cover Apple's FY2030 revenue.",
        claims=[],
        quotes=[],
        insufficient_evidence=True,
        confidence="low",
    )
    assert verify_answer(a, store()) == []


def test_cited_ids_parses_groups():
    assert cited_ids("a [F1] b [C2, K3] c [not an id]") == ["F1", "C2", "K3"]
