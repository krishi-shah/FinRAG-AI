"""Turn the SEC companyfacts JSON into rows with the fiscal year and period of the value itself.

companyfacts tags each value with the fiscal year of the filing that reported it, not of the period the value
covers. A FY2023 10-K reports FY2023, FY2022 and FY2021 revenue, all tagged fy=2023. Looking up "FY2022 revenue"
by that tag returns the wrong number, so the period's own fiscal year is derived from how far its end date sits
before the filing's report date.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date
from typing import Any

ANNUAL_FORMS = {"10-K", "10-K/A", "20-F", "40-F"}
QUARTERLY_FORMS = {"10-Q", "10-Q/A"}


@dataclass
class FactRecord:
    cik: str
    ticker: str
    taxonomy: str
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
    frame: str | None


def _years_before(report: date, end: date) -> int | None:
    """Whole years between a period end and the report date, or None if not close to a whole number."""
    days = (report - end).days
    years = round(days / 365.25)
    return years if abs(days - years * 365.25) <= 20 and years >= 0 else None


def _period_label(start: date | None, end: date, filing_fp: str | None) -> str | None:
    if start is None:
        return filing_fp  # instant value (balance sheet)
    days = (end - start).days
    if 340 <= days <= 380:
        return "FY"
    if 80 <= days <= 100:
        return filing_fp if filing_fp and filing_fp.startswith("Q") else None
    if 170 <= days <= 190:
        return "H1"
    if 260 <= days <= 280:
        return "9M"
    return None


def filing_report_dates(facts_json: dict[str, Any]) -> dict[str, tuple[date, int | None, str | None]]:
    """accession -> (report period end, filing fiscal year, filing fiscal period), inferred from us-gaap values."""
    ends: dict[str, Counter] = {}
    meta: dict[str, Counter] = {}
    for concept in facts_json.get("facts", {}).get("us-gaap", {}).values():
        for unit_rows in concept.get("units", {}).values():
            for r in unit_rows:
                meta.setdefault(r["accn"], Counter())[(r.get("fy"), r.get("fp"))] += 1
                # Only duration values: instants such as shares outstanding are often dated after period end.
                if r.get("start"):
                    ends.setdefault(r["accn"], Counter())[r["end"]] += 1
    out = {}
    for accn, c in ends.items():
        # The report date is the latest period end a filing reports (comparatives are earlier).
        report = max(date.fromisoformat(e) for e in c)
        fy, fp = meta[accn].most_common(1)[0][0]
        out[accn] = (report, fy, fp)
    return out


def parse_company_facts(
    facts_json: dict[str, Any], ticker: str, taxonomies: tuple[str, ...] = ("us-gaap",)
) -> list[FactRecord]:
    cik = str(facts_json.get("cik", "")).zfill(10)
    reports = filing_report_dates(facts_json)
    records: list[FactRecord] = []
    for taxonomy in taxonomies:
        for concept, body in facts_json.get("facts", {}).get(taxonomy, {}).items():
            label = body.get("label") or ""
            for unit, rows in body.get("units", {}).items():
                for r in rows:
                    form = r.get("form", "")
                    if form not in ANNUAL_FORMS and form not in QUARTERLY_FORMS:
                        continue
                    end = date.fromisoformat(r["end"])
                    start = date.fromisoformat(r["start"]) if r.get("start") else None
                    report, filing_fy, filing_fp = reports.get(r["accn"], (end, r.get("fy"), r.get("fp")))
                    offset = _years_before(report, end)
                    fiscal_year = (
                        filing_fy - offset if (filing_fy is not None and offset is not None) else None
                    )
                    fiscal_period = _period_label(start, end, filing_fp) if offset is not None else None
                    records.append(
                        FactRecord(
                            cik=cik,
                            ticker=ticker.upper(),
                            taxonomy=taxonomy,
                            concept=concept,
                            label=label,
                            unit=unit,
                            value=float(r["val"]),
                            fiscal_year=fiscal_year,
                            fiscal_period=fiscal_period,
                            form=form,
                            period_start=start,
                            period_end=end,
                            accession=r["accn"],
                            filed_at=date.fromisoformat(r["filed"]),
                            frame=r.get("frame"),
                        )
                    )
    return records
