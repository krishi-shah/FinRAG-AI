"""Generate calculation questions whose ground truth comes straight from XBRL, so it is exact.

    python -m evals.build_xbrl_questions --tickers AAPL MSFT NVDA --years 2022 2023 2024

Writes evals/datasets/xbrl_generated.jsonl. Run it after ingestion; it reads the facts table.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from finrag.db.repository import PgRepository
from finrag.db.session import get_engine
from finrag.tools.calculator import margin, pct_change

REVENUE_CONCEPTS = [
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "Revenues",
    "SalesRevenueNet",
    "RevenueFromContractWithCustomerIncludingAssessedTax",
]


def _annual(repo: PgRepository, ticker: str, concepts: list[str], year: int) -> tuple[str, float] | None:
    for concept in concepts:
        rows = [r for r in repo.get_facts(ticker, concept, year, "FY") if r.unit == "USD"]
        if rows:
            return concept, rows[0].value
    return None


def _billions(v: float) -> str:
    return f"${v / 1e9:,.1f} billion"


def build(tickers: list[str], years: list[int]) -> list[dict]:
    repo = PgRepository(get_engine())
    items: list[dict] = []
    for t in tickers:
        for y in years:
            rev = _annual(repo, t, REVENUE_CONCEPTS, y)
            prev = _annual(repo, t, REVENUE_CONCEPTS, y - 1)
            ni = _annual(repo, t, ["NetIncomeLoss"], y)
            op = _annual(repo, t, ["OperatingIncomeLoss"], y)
            src = "XBRL companyfacts (exact)"
            if rev and prev:
                change = pct_change(prev[1], rev[1])
                items.append(
                    {
                        "id": f"xbrl-{t}-{y}-revenue-growth",
                        "category": "calculation",
                        "tickers": [t],
                        "answerable": True,
                        "question": f"By what percent did {t}'s revenue change from fiscal {y - 1} to fiscal {y}?",
                        "reference": f"Revenue went from {_billions(prev[1])} in fiscal {y - 1} to {_billions(rev[1])} in "
                        f"fiscal {y}, a change of {change:.1f}%.",
                        "expected_numbers": [change, rev[1], prev[1]],
                        "source": src,
                    }
                )
            if rev and ni:
                m = margin(ni[1], rev[1])
                items.append(
                    {
                        "id": f"xbrl-{t}-{y}-net-margin",
                        "category": "calculation",
                        "tickers": [t],
                        "answerable": True,
                        "question": f"What was {t}'s net profit margin in fiscal {y}?",
                        "reference": f"Net income of {_billions(ni[1])} on revenue of {_billions(rev[1])} is a net margin "
                        f"of {m:.1f}%.",
                        "expected_numbers": [m],
                        "source": src,
                    }
                )
            if rev and op:
                m = margin(op[1], rev[1])
                items.append(
                    {
                        "id": f"xbrl-{t}-{y}-operating-margin",
                        "category": "calculation",
                        "tickers": [t],
                        "answerable": True,
                        "question": f"What was {t}'s operating margin in fiscal {y}?",
                        "reference": f"Operating income of {_billions(op[1])} on revenue of {_billions(rev[1])} is an "
                        f"operating margin of {m:.1f}%.",
                        "expected_numbers": [m],
                        "source": src,
                    }
                )
            if ni:
                items.append(
                    {
                        "id": f"xbrl-{t}-{y}-net-income",
                        "category": "lookup",
                        "tickers": [t],
                        "answerable": True,
                        "question": f"What was {t}'s net income in fiscal {y}?",
                        "reference": f"Net income was {_billions(ni[1])} in fiscal {y}.",
                        "expected_numbers": [ni[1]],
                        "source": src,
                    }
                )
    return items


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--tickers", nargs="+", required=True)
    p.add_argument("--years", nargs="+", type=int, required=True)
    p.add_argument("--out", default=str(Path(__file__).parent / "datasets" / "xbrl_generated.jsonl"))
    args = p.parse_args()
    items = build([t.upper() for t in args.tickers], args.years)
    Path(args.out).write_text("".join(json.dumps(i) + "\n" for i in items), encoding="utf-8")
    print(f"wrote {len(items)} questions to {args.out}")


if __name__ == "__main__":
    main()
