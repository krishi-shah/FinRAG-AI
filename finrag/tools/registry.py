"""The agent's tools: JSON schemas for Claude (strict mode) and the Python that runs them.

Every tool that returns information registers it as evidence with an id the final answer must cite.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

from finrag.db.repository import Repository, SearchFilters
from finrag.ingest.embeddings import Embedder
from finrag.tools.calculator import CalculationError, run_calculation
from finrag.tools.evidence import EvidenceStore, add_evidence
from finrag.tools.rerank import NoopReranker, Reranker

log = logging.getLogger(__name__)

FORMS = ["10-K", "10-Q"]


def _nullable(schema: dict[str, Any]) -> dict[str, Any]:
    t = schema["type"]
    out = {**schema, "type": [t, "null"]}
    if "enum" in schema:
        out["enum"] = [*schema["enum"], None]
    return out


TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "search_filings",
        "description": (
            "Hybrid semantic and keyword search over the text and tables of ingested SEC 10-K and 10-Q filings. "
            "Use it for narrative facts, segment and product breakdowns, guidance, risks and anything not in XBRL. "
            "Filter by ticker, form, fiscal_year and section (10-K Items such as '7' for MD&A, '1A' for risk factors, "
            "'8' for financial statements; 10-Q Items such as 'I.2') whenever the question names them. "
            "Each result starts with its evidence id, for example [C1234]."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "What to look for, phrased like the filing would phrase it.",
                },
                "ticker": _nullable({"type": "string", "description": "Stock ticker, for example AAPL."}),
                "form": _nullable({"type": "string", "enum": FORMS}),
                "fiscal_year": _nullable({"type": "integer", "description": "Fiscal year of the filing."}),
                "section": _nullable(
                    {"type": "string", "description": "Item number, for example '7' or '1A'."}
                ),
            },
            "required": ["query", "ticker", "form", "fiscal_year", "section"],
            "additionalProperties": False,
        },
    },
    {
        "name": "find_xbrl_concepts",
        "description": (
            "Find XBRL concept names a company reports, by keyword (for example 'revenue', 'operating income', "
            "'research'). Use it before get_xbrl_fact when you are not sure of the exact concept name."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"ticker": {"type": "string"}, "keyword": {"type": "string"}},
            "required": ["ticker", "keyword"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_xbrl_fact",
        "description": (
            "Exact reported values from the company's XBRL financial data, for a us-gaap concept such as "
            "'RevenueFromContractWithCustomerExcludingAssessedTax', 'NetIncomeLoss', 'OperatingIncomeLoss' or "
            "'GrossProfit'. Prefer this over reading numbers out of text. fiscal_period is FY for annual values, "
            "Q1 to Q3 for quarters (Q4 is not reported on its own; derive it as FY minus the nine month value). "
            "Each value starts with its evidence id, for example [F981]."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "ticker": {"type": "string"},
                "concept": {"type": "string"},
                "fiscal_year": _nullable({"type": "integer"}),
                "fiscal_period": _nullable({"type": "string", "enum": ["FY", "Q1", "Q2", "Q3", "H1", "9M"]}),
            },
            "required": ["ticker", "concept", "fiscal_year", "fiscal_period"],
            "additionalProperties": False,
        },
    },
    {
        "name": "calculate",
        "description": (
            "Evaluate arithmetic on numbers taken from evidence. Never compute in your head. Every variable must "
            "give the evidence id it came from, and its value must match a number in that evidence (scaling by "
            "thousands, millions or billions is allowed). Results of earlier calculations can be reused by their "
            "K id. Available functions: pct_change(old, new) and cagr(start, end, years) and margin(part, whole) "
            "return percent; ratio(a, b); abs, round, min, max, sum, sqrt. Returns a new evidence id [K#]."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "expression": {
                    "type": "string",
                    "description": "For example: pct_change(rev_2022, rev_2023)",
                },
                "variables": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "value": {"type": "number"},
                            "evidence_id": {"type": "string"},
                        },
                        "required": ["name", "value", "evidence_id"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["expression", "variables"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_filings",
        "description": "List the filings ingested for a ticker (form, fiscal year and period, filing date). Use it to see what periods are available.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "ticker": {"type": "string"},
                "form": _nullable({"type": "string", "enum": FORMS}),
            },
            "required": ["ticker", "form"],
            "additionalProperties": False,
        },
    },
]


@dataclass
class ToolOutcome:
    content: str
    is_error: bool = False
    evidence_ids: list[str] | None = None


class ToolRunner:
    def __init__(
        self,
        repo: Repository,
        embedder: Embedder,
        reranker: Reranker | None = None,
        *,
        candidates: int = 40,
        top_k: int = 8,
        rrf_k: int = 60,
        search_mode: str = "hybrid",
        disabled_tools: list[str] | None = None,
    ):
        self.repo = repo
        self.search_mode = search_mode
        self.disabled_tools = set(disabled_tools or [])
        self.embedder = embedder
        self.reranker = reranker or NoopReranker()
        self.candidates = candidates
        self.top_k = top_k
        self.rrf_k = rrf_k

    def run(self, name: str, args: dict[str, Any], store: EvidenceStore) -> ToolOutcome:
        handler = getattr(self, f"_tool_{name}", None)
        if handler is None or name in self.disabled_tools:
            return ToolOutcome(f"unknown tool {name}", is_error=True)
        try:
            return handler(store, **args)
        except CalculationError as e:
            return ToolOutcome(str(e), is_error=True)
        except TypeError as e:
            return ToolOutcome(f"bad arguments for {name}: {e}", is_error=True)
        except Exception as e:  # the agent sees the failure and can try something else
            log.exception("tool %s failed", name)
            return ToolOutcome(f"{name} failed: {type(e).__name__}: {e}", is_error=True)

    # Tools

    def _tool_search_filings(
        self,
        store: EvidenceStore,
        query: str,
        ticker: str | None = None,
        form: str | None = None,
        fiscal_year: int | None = None,
        section: str | None = None,
    ) -> ToolOutcome:
        filters = SearchFilters(ticker=ticker, form=form, fiscal_year=fiscal_year, section=section)
        hits = self.repo.hybrid_search(
            query,
            self.embedder.embed_query(query),
            filters,
            candidates=self.candidates,
            top_k=self.candidates if self._reranks else self.top_k,
            rrf_k=self.rrf_k,
            mode=self.search_mode,
        )
        hits = self.reranker.rerank(query, hits, self.top_k)
        if not hits:
            return ToolOutcome(
                f"No results for {query!r} with filters {filters}. Try fewer filters or other words, "
                "or check list_filings for what is ingested."
            )
        parts, ids = [], []
        for h in hits:
            ev_id = f"C{h.chunk_id}"
            add_evidence(
                store,
                ev_id,
                "chunk",
                f"{h.context}\n{h.text}",
                {
                    "ticker": h.ticker,
                    "form": h.form,
                    "fiscal_year": h.fiscal_year,
                    "fiscal_period": h.fiscal_period,
                    "section": h.section,
                    "section_title": h.section_title,
                    "accession": h.accession,
                    "url": h.url,
                    "kind": h.kind,
                    "ranks": h.ranks,
                },
            )
            ids.append(ev_id)
            parts.append(f"[{ev_id}] {h.context}\n{h.text}")
        return ToolOutcome("\n\n".join(parts), evidence_ids=ids)

    @property
    def schemas(self) -> list[dict[str, Any]]:
        return [t for t in TOOL_SCHEMAS if t["name"] not in self.disabled_tools]

    @property
    def _reranks(self) -> bool:
        return not isinstance(self.reranker, NoopReranker)

    def _tool_find_xbrl_concepts(self, store: EvidenceStore, ticker: str, keyword: str) -> ToolOutcome:
        rows = self.repo.find_concepts(ticker, keyword)
        if not rows:
            return ToolOutcome(f"No XBRL concepts for {ticker} matching {keyword!r}. Try a broader keyword.")
        return ToolOutcome("\n".join(f"{c} | {label} | unit {unit}" for c, label, unit in rows))

    def _tool_get_xbrl_fact(
        self,
        store: EvidenceStore,
        ticker: str,
        concept: str,
        fiscal_year: int | None = None,
        fiscal_period: str | None = None,
    ) -> ToolOutcome:
        rows = self.repo.get_facts(ticker, concept, fiscal_year, fiscal_period)
        if not rows:
            return ToolOutcome(
                f"No values for {ticker} {concept} FY{fiscal_year or 'any'} {fiscal_period or ''}. "
                "Check the concept name with find_xbrl_concepts or drop the period filters."
            )
        rows = sorted(rows, key=lambda r: (r.period_end, r.period_start or r.period_end), reverse=True)[:12]
        parts, ids = [], []
        for r in rows:
            ev_id = f"F{r.id}"
            period = f"{r.period_start} to {r.period_end}" if r.period_start else f"as of {r.period_end}"
            text = (
                f"{r.ticker} {r.concept} ({r.label}) fiscal year {r.fiscal_year} {r.fiscal_period or ''}, "
                f"{period}: {r.value:,.0f} {r.unit}"
                if abs(r.value) >= 1000
                else f"{r.ticker} {r.concept} ({r.label}) fiscal year {r.fiscal_year} {r.fiscal_period or ''}, {period}: {r.value} {r.unit}"
            )
            text += f" (reported in {r.form}, accession {r.accession}, filed {r.filed_at})"
            add_evidence(
                store,
                ev_id,
                "fact",
                text,
                {
                    "ticker": r.ticker,
                    "concept": r.concept,
                    "value": r.value,
                    "unit": r.unit,
                    "fiscal_year": r.fiscal_year,
                    "fiscal_period": r.fiscal_period,
                    "accession": r.accession,
                    "form": r.form,
                    "url": f"https://www.sec.gov/Archives/edgar/data/{int(r.cik)}/{r.accession.replace('-', '')}/",
                },
            )
            ids.append(ev_id)
            parts.append(f"[{ev_id}] {text}")
        return ToolOutcome("\n".join(parts), evidence_ids=ids)

    def _tool_calculate(
        self, store: EvidenceStore, expression: str, variables: list[dict[str, Any]]
    ) -> ToolOutcome:
        calc_id, result = run_calculation(store, expression, variables)
        return ToolOutcome(f"[{calc_id}] {store[calc_id]['text']}", evidence_ids=[calc_id])

    def _tool_list_filings(self, store: EvidenceStore, ticker: str, form: str | None = None) -> ToolOutcome:
        filings = self.repo.list_filings(ticker, form)
        if not filings:
            return ToolOutcome(f"No filings ingested for {ticker}.")
        return ToolOutcome(
            json.dumps(
                [
                    {
                        "form": f.form,
                        "fiscal_year": f.fiscal_year,
                        "fiscal_period": f.fiscal_period,
                        "period_of_report": str(f.period_of_report),
                        "filed_at": str(f.filed_at),
                        "chunks": f.chunk_count,
                    }
                    for f in filings
                ],
                indent=1,
            )
        )
