"""Convert the open source FinanceBench sample (Patronus AI, 150 questions over real 10-K/10-Q filings) into our
eval format.

    python -m evals.financebench --input financebench_open_source.jsonl --only-tickers AAPL MSFT AMZN

Download the JSONL from the PatronusAI/financebench dataset on Hugging Face first. Questions are kept only for
companies you have ingested, because the agent can only answer from its own corpus.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from finrag.tools.numbers import extract_numbers

# FinanceBench names companies, not tickers. Extend as you ingest more companies.
COMPANY_TICKERS = {
    "3M": "MMM",
    "Activision Blizzard": "ATVI",
    "Adobe": "ADBE",
    "AES Corporation": "AES",
    "Amazon": "AMZN",
    "AMD": "AMD",
    "American Express": "AXP",
    "American Water Works": "AWK",
    "Apple": "AAPL",
    "Best Buy": "BBY",
    "Block": "SQ",
    "Boeing": "BA",
    "Coca-Cola": "KO",
    "Corning": "GLW",
    "Costco": "COST",
    "CVS Health": "CVS",
    "General Mills": "GIS",
    "Johnson & Johnson": "JNJ",
    "JPMorgan": "JPM",
    "Kraft Heinz": "KHC",
    "Lockheed Martin": "LMT",
    "MGM Resorts": "MGM",
    "Microsoft": "MSFT",
    "Netflix": "NFLX",
    "Nike": "NKE",
    "PepsiCo": "PEP",
    "Pfizer": "PFE",
    "Ulta Beauty": "ULTA",
    "Verizon": "VZ",
    "Walmart": "WMT",
}

CATEGORY = {
    "metrics-generated": "calculation",
    "domain-relevant": "narrative",
    "novel-generated": "narrative",
}


def convert(rows: list[dict], only_tickers: set[str] | None) -> list[dict]:
    out: list[dict] = []
    for r in rows:
        ticker = COMPANY_TICKERS.get(r.get("company", ""))
        if only_tickers is not None and ticker not in only_tickers:
            continue
        answer = r.get("answer", "")
        out.append(
            {
                "id": f"fb-{r.get('financebench_id', len(out))}",
                "question": r["question"],
                "reference": answer,
                "category": CATEGORY.get(r.get("question_type", ""), "narrative"),
                "tickers": [ticker] if ticker else [],
                "expected_numbers": [n.value for n in extract_numbers(answer) if n.is_material],
                "answerable": True,
                "source": f"FinanceBench {r.get('doc_name', '')}",
            }
        )
    return out


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--input", required=True, help="FinanceBench JSONL file")
    p.add_argument("--only-tickers", nargs="*", help="keep only these tickers (the ones you ingested)")
    p.add_argument("--out", default=str(Path(__file__).parent / "datasets" / "financebench.jsonl"))
    args = p.parse_args()
    rows = [
        json.loads(line) for line in Path(args.input).read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    only = {t.upper() for t in args.only_tickers} if args.only_tickers else None
    items = convert(rows, only)
    Path(args.out).write_text("".join(json.dumps(i) + "\n" for i in items), encoding="utf-8")
    print(f"wrote {len(items)} of {len(rows)} FinanceBench questions to {args.out}")


if __name__ == "__main__":
    main()
