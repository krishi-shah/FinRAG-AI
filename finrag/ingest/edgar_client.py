"""Small, polite SEC EDGAR client: identifies itself, rate limits, retries, and caches raw responses on disk."""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import httpx
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

log = logging.getLogger(__name__)

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
COMPANYFACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik_int}/{accession_nodash}/{document}"


class EdgarError(RuntimeError):
    pass


@dataclass(frozen=True)
class FilingRef:
    cik: str
    ticker: str
    company_name: str
    form: str
    accession: str
    filed_at: date
    report_date: date | None
    primary_document: str

    @property
    def url(self) -> str:
        return ARCHIVE_URL.format(
            cik_int=int(self.cik),
            accession_nodash=self.accession.replace("-", ""),
            document=self.primary_document,
        )


class _RateLimiter:
    def __init__(self, per_second: float):
        self.interval = 1.0 / per_second
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            if now < self._next:
                time.sleep(self._next - now)
            self._next = max(now, self._next) + self.interval


def _retryable(exc: BaseException) -> bool:
    if isinstance(exc, httpx.TransportError):
        return True
    return isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (429, 500, 502, 503, 504)


class EdgarClient:
    def __init__(
        self,
        user_agent: str,
        cache_dir: str | Path = "data/raw",
        requests_per_second: float = 8.0,
        transport: httpx.BaseTransport | None = None,
    ):
        if not user_agent or "@" not in user_agent or "example.com" in user_agent:
            raise EdgarError(
                "SEC EDGAR requires a real contact in the User Agent. Set FINRAG_SEC_USER_AGENT, "
                "for example 'Jane Doe jane.doe@yourdomain.com'."
            )
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._limiter = _RateLimiter(requests_per_second)
        self._http = httpx.Client(
            headers={"User-Agent": user_agent, "Accept-Encoding": "gzip, deflate"},
            timeout=httpx.Timeout(30.0, connect=10.0),
            follow_redirects=True,
            transport=transport,
        )
        self._tickers: dict[str, dict[str, Any]] | None = None

    def close(self) -> None:
        self._http.close()

    # Low level

    @retry(
        retry=retry_if_exception(_retryable), wait=wait_exponential(min=1, max=30), stop=stop_after_attempt(5)
    )
    def _fetch(self, url: str) -> bytes:
        self._limiter.wait()
        resp = self._http.get(url)
        resp.raise_for_status()
        return resp.content

    def get_bytes(self, url: str, *, cache: bool = True) -> bytes:
        path = self.cache_dir / hashlib.sha256(url.encode()).hexdigest()[:32]
        if cache and path.exists():
            return path.read_bytes()
        content = self._fetch(url)
        if cache:
            path.write_bytes(content)
        return content

    def get_json(self, url: str, *, cache: bool = True) -> Any:
        return json.loads(self.get_bytes(url, cache=cache))

    # EDGAR endpoints

    def resolve_ticker(self, ticker: str) -> tuple[str, str]:
        """Return (10 digit CIK, company name) for a ticker."""
        if self._tickers is None:
            data = self.get_json(TICKERS_URL)
            self._tickers = {row["ticker"].upper(): row for row in data.values()}
        row = self._tickers.get(ticker.upper())
        if row is None:
            raise EdgarError(f"Unknown ticker: {ticker}")
        return str(row["cik_str"]).zfill(10), row["title"]

    def list_filings(
        self,
        ticker: str,
        forms: tuple[str, ...] = ("10-K", "10-Q"),
        limit: int = 8,
        report_years: set[int] | None = None,
    ) -> list[FilingRef]:
        """Newest first. `report_years` keeps only filings whose period of report ends in those calendar years."""
        cik, name = self.resolve_ticker(ticker)
        # Submissions change daily, so they are not cached.
        data = self.get_json(SUBMISSIONS_URL.format(cik=cik), cache=False)
        recent = data["filings"]["recent"]
        refs: list[FilingRef] = []
        for i, form in enumerate(recent["form"]):
            if form not in forms:
                continue
            report = recent.get("reportDate", [""] * len(recent["form"]))[i]
            if report_years and (not report or int(report[:4]) not in report_years):
                continue
            refs.append(
                FilingRef(
                    cik=cik,
                    ticker=ticker.upper(),
                    company_name=data.get("name") or name,
                    form=form,
                    accession=recent["accessionNumber"][i],
                    filed_at=date.fromisoformat(recent["filingDate"][i]),
                    report_date=date.fromisoformat(report) if report else None,
                    primary_document=recent["primaryDocument"][i],
                )
            )
            if len(refs) >= limit:
                break
        return refs

    def filing_html(self, ref: FilingRef) -> str:
        return self.get_bytes(ref.url).decode("utf-8", errors="replace")

    def company_facts(self, cik: str) -> dict[str, Any]:
        return self.get_json(COMPANYFACTS_URL.format(cik=cik.zfill(10)), cache=False)
