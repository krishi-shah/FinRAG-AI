# ADR 0001: LangGraph state machine with a deterministic verifier

Status: accepted

## Context

v1 was a fixed retrieve then generate chain. Financial questions often need several lookups (two fiscal years, two companies), a calculation, and a refusal when the filings do not contain the answer. A single prompt cannot do that reliably, and an unconstrained agent loop is hard to test, trace and bound in cost.

## Decision

Model the agent as an explicit LangGraph `StateGraph`: `plan` (structured output) then an `agent` and `tools` loop with an iteration budget, then `synthesize` (structured `FinAnswer`), then `verify`. The verifier uses no LLM: cited evidence ids must exist, quotes must be exact substrings of their sources, and every number in the answer must be supported by cited evidence within rounding and scale tolerance. On failure the graph returns to `synthesize` once with the list of problems; after that the answer is returned with `verified: false`.

## Consequences

* Each node is a plain function over typed state, so the graph is tested end to end with a scripted fake LLM and no network.
* Cost and latency are bounded by `max_agent_iterations` and `max_synthesis_attempts`.
* Hallucinated numbers and invented quotes are caught mechanically, and the verifier pass rate is an eval metric.
* The verifier checks support, not truth: a number copied correctly from the wrong period still passes. The LLM judge and numeric recall cover that.
* An optional Postgres checkpointer stores every run for inspection and resumption.
