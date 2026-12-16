import pytest

from finrag.tools.numbers import extract_numbers, matches, supported_by


def nums(text):
    return [(n.value, n.is_percent, n.is_currency) for n in extract_numbers(text)]


def test_extracts_currency_scale_percent_and_negatives():
    assert nums("$383.3 billion") == [(383.3e9, False, True)]
    assert nums("down 2.8%") == [(2.8, True, False)]
    assert nums("$(1,234)") == [(-1234.0, False, True)]
    assert nums("383,285") == [(383285.0, False, False)]


def test_skips_form_names_and_fiscal_labels():
    found = [n for n in extract_numbers("In its 10-K for FY2023 (Q3 too), Item 7") if n.is_material]
    assert found == []


def test_years_are_not_material():
    assert not any(n.is_material for n in extract_numbers("in 2023 compared to 2022"))


@pytest.mark.parametrize(
    "shown,candidate",
    [
        ("$383.3 billion", 383285e6),
        ("383,285", 383285e6),
        ("2.8%", -2.8004),
        ("2.80%", 2.8004),
        ("0.25", 0.2549),
    ],
)
def test_matches_with_rounding_and_scale(shown, candidate):
    assert matches(extract_numbers(shown)[0], candidate)


def test_rejects_wrong_numbers():
    assert not matches(extract_numbers("$390.1 billion")[0], 383285e6)
    assert not supported_by(extract_numbers("12.4%")[0], ["growth of 9% in Services", 85200.0])
