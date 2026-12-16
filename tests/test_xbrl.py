from datetime import date

from finrag.ingest.xbrl import filing_report_dates, parse_company_facts


def test_report_date_ignores_instants_after_period_end(companyfacts):
    reports = filing_report_dates(companyfacts)
    assert reports["0000320193-23-000106"] == (date(2023, 9, 30), 2023, "FY")
    assert reports["0000320193-23-000077"] == (date(2023, 7, 1), 2023, "Q3")


def test_comparative_values_get_their_own_fiscal_year(companyfacts):
    rows = parse_company_facts(companyfacts, "aapl")
    rev = {
        (r.fiscal_year, r.fiscal_period, r.form): r.value
        for r in rows
        if r.concept == "RevenueFromContractWithCustomerExcludingAssessedTax"
    }
    # All three annual values come from the FY2023 10-K, tagged fy=2023 by the SEC, but cover different years.
    assert rev[(2023, "FY", "10-K")] == 383285000000
    assert rev[(2022, "FY", "10-K")] == 394328000000
    assert rev[(2021, "FY", "10-K")] == 365817000000
    assert rev[(2023, "Q3", "10-Q")] == 81797000000
    assert rev[(2022, "Q3", "10-Q")] == 82959000000
    assert rev[(2023, "9M", "10-Q")] == 293787000000


def test_instant_values(companyfacts):
    rows = parse_company_facts(companyfacts, "AAPL")
    cash = {r.fiscal_year: r.value for r in rows if r.concept == "CashAndCashEquivalentsAtCarryingValue"}
    assert cash == {2023: 29965000000, 2022: 23646000000}
    assert all(r.ticker == "AAPL" and r.cik == "0000320193" for r in rows)
    assert not any(r.taxonomy == "dei" for r in rows)
