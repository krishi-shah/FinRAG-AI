import json

import httpx
import pytest

from finrag.ingest.edgar_client import EdgarClient, EdgarError

SUBMISSIONS = {
    "name": "Apple Inc.",
    "filings": {
        "recent": {
            "form": ["8-K", "10-Q", "10-K", "4"],
            "accessionNumber": ["a-1", "0000320193-24-000069", "0000320193-23-000106", "a-4"],
            "filingDate": ["2024-05-02", "2024-05-03", "2023-11-03", "2024-01-01"],
            "reportDate": ["", "2024-03-30", "2023-09-30", ""],
            "primaryDocument": ["x.htm", "aapl-20240330.htm", "aapl-20230930.htm", "y.xml"],
        }
    },
}


def handler(request: httpx.Request) -> httpx.Response:
    assert "jane@corp.test" in request.headers["user-agent"]
    if request.url.path == "/files/company_tickers.json":
        return httpx.Response(200, json={"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."}})
    if request.url.path == "/submissions/CIK0000320193.json":
        return httpx.Response(200, json=SUBMISSIONS)
    return httpx.Response(404)


def make(tmp_path):
    return EdgarClient("Jane Doe jane@corp.test", tmp_path, 1000, transport=httpx.MockTransport(handler))


def test_requires_a_real_user_agent(tmp_path):
    for ua in ["", "FinRAG research@example.com", "no email here"]:
        with pytest.raises(EdgarError):
            EdgarClient(ua, tmp_path)


def test_lists_only_requested_forms(tmp_path):
    refs = make(tmp_path).list_filings("aapl")
    assert [r.form for r in refs] == ["10-Q", "10-K"]
    assert (
        refs[1].url == "https://www.sec.gov/Archives/edgar/data/320193/000032019323000106/aapl-20230930.htm"
    )
    assert refs[0].report_date.isoformat() == "2024-03-30"


def test_report_year_filter(tmp_path):
    refs = make(tmp_path).list_filings("AAPL", report_years={2023})
    assert [r.accession for r in refs] == ["0000320193-23-000106"]


def test_caches_archive_documents(tmp_path):
    calls = {"n": 0}

    def counting(request):
        calls["n"] += 1
        return httpx.Response(200, content=b"<html>doc</html>")

    c = EdgarClient("Jane Doe jane@corp.test", tmp_path, 1000, transport=httpx.MockTransport(counting))
    url = "https://www.sec.gov/Archives/edgar/data/1/2/doc.htm"
    assert c.get_bytes(url) == c.get_bytes(url) == b"<html>doc</html>"
    assert calls["n"] == 1


def test_unknown_ticker(tmp_path):
    with pytest.raises(EdgarError):
        make(tmp_path).resolve_ticker("ZZZZ")


def test_retries_server_errors(tmp_path):
    seq = iter([httpx.Response(503), httpx.Response(200, content=json.dumps({"ok": 1}).encode())])
    c = EdgarClient(
        "Jane Doe jane@corp.test", tmp_path, 1000, transport=httpx.MockTransport(lambda r: next(seq))
    )
    c._fetch.retry.wait = lambda *a, **k: 0  # no sleeping in tests
    assert c.get_json("https://data.sec.gov/x.json", cache=False) == {"ok": 1}
