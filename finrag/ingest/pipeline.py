"""Ingestion: EDGAR -> sections -> chunks -> embeddings -> Postgres, plus XBRL facts.

finrag-ingest edgar --tickers AAPL MSFT NVDA --forms 10-K 10-Q --limit 6
finrag-ingest local --html path/to/aapl-10k.htm --ticker AAPL --form 10-K --fiscal-year 2023
"""

from __future__ import annotations

import argparse
import logging
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from sqlalchemy import Engine, select
from sqlalchemy.dialects.postgresql import insert

from finrag.config import get_settings
from finrag.db.models import Chunk, Fact, Filing
from finrag.db.session import get_engine, session_scope
from finrag.ingest.chunker import chunk_sections, context_header
from finrag.ingest.edgar_client import EdgarClient, FilingRef
from finrag.ingest.embeddings import Embedder, build_embedder
from finrag.ingest.section_parser import parse_filing_html
from finrag.ingest.xbrl import filing_report_dates, parse_company_facts

log = logging.getLogger("finrag.ingest")

FACT_BATCH = 2000  # 15 columns per row, and Postgres allows 65,535 parameters per statement


@dataclass
class FilingMeta:
    accession: str
    cik: str
    ticker: str
    company_name: str
    form: str
    fiscal_year: int | None
    fiscal_period: str | None
    period_of_report: date | None
    filed_at: date
    primary_document: str
    url: str


def ingest_document(engine: Engine, embedder: Embedder, meta: FilingMeta, html: str) -> int:
    """Parse, chunk, embed and store one filing. Returns the number of chunks written (0 if already ingested)."""
    with session_scope(engine) as s:
        if s.scalar(select(Filing.id).where(Filing.accession == meta.accession)):
            log.info("skip %s %s (already ingested)", meta.ticker, meta.accession)
            return 0

    sections = parse_filing_html(html, meta.form)
    drafts = chunk_sections(sections)
    contexts = [
        context_header(
            meta.company_name,
            meta.ticker,
            meta.form,
            meta.fiscal_year,
            meta.fiscal_period,
            d.section,
            d.section_title,
        )
        for d in drafts
    ]
    vectors = embedder.embed_documents([f"{c}\n{d.text}" for c, d in zip(contexts, drafts, strict=True)])

    with session_scope(engine) as s:
        filing = Filing(**meta.__dict__)
        s.add(filing)
        s.flush()
        s.add_all(
            Chunk(
                filing_id=filing.id,
                ordinal=i,
                section=d.section,
                section_title=d.section_title[:300],
                kind=d.kind,
                text=d.text,
                context=c,
                token_count=d.token_count,
                embedding=v,
            )
            for i, (d, c, v) in enumerate(zip(drafts, contexts, vectors, strict=True))
        )
    log.info(
        "ingested %s %s FY%s %s: %d sections, %d chunks",
        meta.ticker,
        meta.form,
        meta.fiscal_year,
        meta.fiscal_period or "",
        len(sections),
        len(drafts),
    )
    return len(drafts)


def load_facts(engine: Engine, facts_json: dict, ticker: str) -> int:
    records = parse_company_facts(facts_json, ticker)
    if not records:
        return 0
    rows = [r.__dict__ for r in records]
    with session_scope(engine) as s:
        for i in range(0, len(rows), FACT_BATCH):
            s.execute(
                insert(Fact)
                .values(rows[i : i + FACT_BATCH])
                .on_conflict_do_nothing(constraint="uq_facts_identity")
            )
    log.info("loaded %d XBRL facts for %s", len(rows), ticker)
    return len(rows)


def ingest_from_edgar(
    tickers: list[str],
    forms: tuple[str, ...],
    limit: int,
    engine: Engine | None = None,
    report_years: set[int] | None = None,
) -> None:
    settings = get_settings()
    engine = engine or get_engine()
    embedder = build_embedder(settings)
    client = EdgarClient(settings.sec_user_agent, settings.raw_cache_dir, settings.sec_requests_per_second)
    try:
        for ticker in tickers:
            refs: list[FilingRef] = client.list_filings(
                ticker, forms=forms, limit=limit, report_years=report_years
            )
            if not refs:
                log.warning("no %s filings found for %s", forms, ticker)
                continue
            facts_json = client.company_facts(refs[0].cik)
            load_facts(engine, facts_json, ticker)
            periods = filing_report_dates(facts_json)
            for ref in refs:
                _, fy, fp = periods.get(ref.accession, (None, None, None))
                meta = FilingMeta(
                    accession=ref.accession,
                    cik=ref.cik,
                    ticker=ref.ticker,
                    company_name=ref.company_name,
                    form=ref.form,
                    fiscal_year=fy,
                    fiscal_period=fp,
                    period_of_report=ref.report_date,
                    filed_at=ref.filed_at,
                    primary_document=ref.primary_document,
                    url=ref.url,
                )
                ingest_document(engine, embedder, meta, client.filing_html(ref))
    finally:
        client.close()


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(prog="finrag-ingest")
    sub = parser.add_subparsers(dest="cmd", required=True)

    e = sub.add_parser("edgar", help="download filings and XBRL facts from SEC EDGAR")
    e.add_argument("--tickers", nargs="+", required=True)
    e.add_argument("--forms", nargs="+", default=["10-K", "10-Q"])
    e.add_argument("--limit", type=int, default=6, help="filings per ticker, newest first")
    e.add_argument(
        "--report-years", nargs="*", type=int, help="only filings whose report period ends in these years"
    )

    loc = sub.add_parser("local", help="ingest a filing HTML file from disk (offline demo)")
    loc.add_argument("--html", required=True)
    loc.add_argument("--ticker", required=True)
    loc.add_argument("--company", default=None)
    loc.add_argument("--form", default="10-K")
    loc.add_argument("--fiscal-year", type=int, required=True)
    loc.add_argument("--fiscal-period", default="FY")
    loc.add_argument("--accession", default=None)

    args = parser.parse_args(argv)
    if args.cmd == "edgar":
        ingest_from_edgar(
            [t.upper() for t in args.tickers],
            tuple(args.forms),
            args.limit,
            report_years=set(args.report_years) if args.report_years else None,
        )
    else:
        path = Path(args.html)
        meta = FilingMeta(
            accession=args.accession or f"local-{path.stem}"[:25],
            cik="0000000000",
            ticker=args.ticker.upper(),
            company_name=args.company or args.ticker.upper(),
            form=args.form,
            fiscal_year=args.fiscal_year,
            fiscal_period=args.fiscal_period,
            period_of_report=None,
            filed_at=date.today(),
            primary_document=path.name,
            url=path.resolve().as_uri(),
        )
        ingest_document(
            get_engine(), build_embedder(), meta, path.read_text(encoding="utf-8", errors="replace")
        )


if __name__ == "__main__":
    main()
