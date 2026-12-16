"""Runs the whole LangGraph agent with a scripted LLM and an in memory repository."""

from datetime import date

from finrag.agent.schemas import Claim, FinAnswer, Plan, Quote, SubQuestion
from finrag.agent.service import FinRAGAgent
from finrag.config import Settings
from finrag.db.repository import FactRow, SearchHit
from finrag.ingest.embeddings import HashingEmbedder
from finrag.tools.registry import ToolRunner
from tests.fakes import MemoryRepository, ScriptedLLM, text, tool_use

CONCEPT = "RevenueFromContractWithCustomerExcludingAssessedTax"


def repo():
    hit = SearchHit(
        chunk_id=42,
        text="The decrease in net sales during 2023 was driven by lower net sales of Mac and iPhone.",
        context="Apple Inc. (AAPL) 10-K FY2023 | Item 7: MD&A",
        section="7",
        section_title="MD&A",
        kind="text",
        ticker="AAPL",
        form="10-K",
        fiscal_year=2023,
        fiscal_period="FY",
        accession="0000320193-23-000106",
        url="https://www.sec.gov/x",
    )
    facts = [
        FactRow(
            1,
            "0000320193",
            "AAPL",
            CONCEPT,
            "Revenue",
            "USD",
            383285e6,
            2023,
            "FY",
            "10-K",
            date(2022, 9, 25),
            date(2023, 9, 30),
            "0000320193-23-000106",
            date(2023, 11, 3),
        ),
        FactRow(
            2,
            "0000320193",
            "AAPL",
            CONCEPT,
            "Revenue",
            "USD",
            394328e6,
            2022,
            "FY",
            "10-K",
            date(2021, 9, 26),
            date(2022, 9, 24),
            "0000320193-23-000106",
            date(2023, 11, 3),
        ),
    ]
    return MemoryRepository([hit], facts)


PLAN = Plan(
    subquestions=[
        SubQuestion(
            question="Apple revenue change FY22 to FY23",
            tickers=["AAPL"],
            fiscal_years=[2022, 2023],
            needs_calculation=True,
        )
    ],
    answerable_from_filings=True,
    notes="",
)

TURNS = [
    [
        {"type": "thinking", "thinking": "", "signature": "sig1"},
        tool_use("t1", "get_xbrl_fact", ticker="AAPL", concept=CONCEPT, fiscal_year=2023, fiscal_period="FY"),
        tool_use("t2", "get_xbrl_fact", ticker="AAPL", concept=CONCEPT, fiscal_year=2022, fiscal_period="FY"),
        tool_use(
            "t3",
            "search_filings",
            query="net sales decrease drivers",
            ticker="AAPL",
            form="10-K",
            fiscal_year=2023,
            section="7",
        ),
    ],
    [
        tool_use(
            "t4",
            "calculate",
            expression="pct_change(a, b)",
            variables=[
                {"name": "a", "value": 394328e6, "evidence_id": "F2"},
                {"name": "b", "value": 383285e6, "evidence_id": "F1"},
            ],
        )
    ],
    [text("F1 and F2 give revenue, K1 the change, C42 the drivers.")],
]

GOOD = FinAnswer(
    answer="Apple's revenue fell 2.8% [K1] to $383.3 billion in FY2023 [F1] from $394.3 billion in FY2022 [F2], "
    "driven by lower Mac and iPhone sales [C42].",
    claims=[
        Claim(
            text="Revenue fell 2.8% to $383.3 billion from $394.3 billion", evidence_ids=["K1", "F1", "F2"]
        ),
        Claim(text="The decline came from lower Mac and iPhone sales", evidence_ids=["C42"]),
    ],
    quotes=[Quote(evidence_id="C42", quote="driven by lower net sales of Mac and iPhone")],
    insufficient_evidence=False,
    confidence="high",
)
BAD = GOOD.model_copy(
    update={
        "answer": GOOD.answer.replace("2.8%", "3.4%"),
        "claims": [Claim(text="Revenue fell 3.4%", evidence_ids=["K1"])] + GOOD.claims[1:],
    }
)


def make_agent(writer_outputs):
    outputs = list(writer_outputs)
    llm = ScriptedLLM(
        [list(t) for t in TURNS], {"Plan": lambda m: PLAN, "FinAnswer": lambda m: outputs.pop(0)}
    )
    settings = Settings(
        max_agent_iterations=6, max_synthesis_attempts=2, langfuse_public_key="", langfuse_secret_key=""
    )
    return FinRAGAgent(llm, ToolRunner(repo(), HashingEmbedder(64)), settings), llm


def test_full_run_produces_verified_cited_answer():
    agent, llm = make_agent([GOOD])
    payload = agent.ask("How did Apple's revenue change from FY2022 to FY2023?")
    assert payload.verified, payload.verification_errors
    assert payload.tool_calls == 4
    assert [c.evidence_id for c in payload.citations] == ["F1", "F2", "C42"]
    assert payload.calculations[0].expression == "pct_change(a, b)"
    assert round(payload.calculations[0].result, 3) == -2.8
    assert payload.citations[2].quote == "driven by lower net sales of Mac and iPhone"
    assert payload.cost_usd > 0 and payload.retrieved_contexts

    # Thinking blocks and tool results went back to the model unchanged, all results of a turn in one message.
    second_call_messages = [m for name, m in llm.calls if name == "agent"][1]
    assert second_call_messages[1]["content"][0] == {"type": "thinking", "thinking": "", "signature": "sig1"}
    results = second_call_messages[2]["content"]
    assert [r["tool_use_id"] for r in results] == ["t1", "t2", "t3"]


def test_failed_verification_gets_one_rewrite():
    agent, llm = make_agent([BAD, GOOD])
    payload = agent.ask("How did Apple's revenue change?")
    assert payload.verified
    writer_calls = [m for name, m in llm.calls if name == "synthesize"]
    assert len(writer_calls) == 2
    assert "failed verification" in writer_calls[1][0]["content"]


def test_unverifiable_answer_is_flagged_not_hidden():
    agent, _ = make_agent([BAD, BAD])
    payload = agent.ask("How did Apple's revenue change?")
    assert not payload.verified
    assert any("3.4%" in e for e in payload.verification_errors)


def test_unanswerable_question_skips_research():
    refusal = FinAnswer(
        answer="Filings cannot predict future stock prices.",
        claims=[],
        quotes=[],
        insufficient_evidence=True,
        confidence="high",
    )
    plan = PLAN.model_copy(update={"answerable_from_filings": False})
    llm = ScriptedLLM([], {"Plan": lambda m: plan, "FinAnswer": lambda m: refusal})
    agent = FinRAGAgent(llm, ToolRunner(repo(), HashingEmbedder(64)), Settings(langfuse_public_key=""))
    payload = agent.ask("What will Apple's stock price be next year?")
    assert payload.insufficient_evidence and payload.verified and payload.tool_calls == 0
    assert [name for name, _ in llm.calls] == ["plan", "synthesize"]


def test_iteration_cap_stops_the_loop():
    looping = [[tool_use(f"t{i}", "list_filings", ticker="AAPL", form=None)] for i in range(20)]
    answer = FinAnswer(
        answer="Not enough information.", claims=[], quotes=[], insufficient_evidence=True, confidence="low"
    )
    llm = ScriptedLLM(looping, {"Plan": lambda m: PLAN, "FinAnswer": lambda m: answer})
    agent = FinRAGAgent(
        llm, ToolRunner(repo(), HashingEmbedder(64)), Settings(max_agent_iterations=3, langfuse_public_key="")
    )
    payload = agent.ask("Loop forever?")
    assert payload.tool_calls == 2  # third agent turn hits the cap, so its tool calls never run
    assert sum(1 for name, _ in llm.calls if name == "agent") == 3


def test_stream_emits_node_events_then_answer():
    agent, _ = make_agent([GOOD])
    events = list(agent.stream("How did Apple's revenue change?"))
    nodes = [e["node"] for e in events if e["event"] == "node"]
    assert nodes[:3] == ["plan", "agent", "tools"] and nodes[-2:] == ["synthesize", "verify"]
    assert events[-1]["event"] == "answer" and events[-1]["payload"]["verified"]


def test_tool_errors_reach_the_model():
    runner = ToolRunner(repo(), HashingEmbedder(64))
    store = {}
    out = runner.run(
        "calculate",
        {"expression": "a", "variables": [{"name": "a", "value": 1.0, "evidence_id": "F9"}]},
        store,
    )
    assert out.is_error and "does not exist" in out.content
    assert runner.run("nope", {}, store).is_error
