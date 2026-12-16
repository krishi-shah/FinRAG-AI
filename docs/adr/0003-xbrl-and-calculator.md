# ADR 0003: Numbers come from XBRL and a calculator tool

Status: accepted

## Context

The most damaging error for a financial assistant is a wrong number stated confidently. LLMs misread tables, mix fiscal periods and do arithmetic badly. Every 10-K and 10-Q already ships machine readable XBRL with the reported values.

## Decision

Ingest XBRL companyfacts into a `facts` table keyed by concept, unit, period and accession, with the fiscal year derived from the filing's report date. The agent gets `find_xbrl_concepts` and `get_xbrl_fact` tools that return `F#` evidence ids, and a `calculate` tool that only accepts named inputs citing `F#`, `C#` or earlier `K#` evidence whose values match, evaluates safely with `simpleeval` (with helpers for percent change, CAGR, margin and ratio), and returns a `K#` id the answer must cite.

## Consequences

* Reported figures are exact and traceable to an accession number; derived figures are reproducible from their recorded inputs and formula.
* The UI and API show every calculation, so a reader can check the math.
* Concept naming differs across companies (for example `Revenues` vs `RevenueFromContractWithCustomerExcludingAssessedTax`); `find_xbrl_concepts` searches labels to handle that, but coverage is not complete and text evidence remains the fallback.
* `evals/build_xbrl_questions.py` uses the same table to generate questions with exact answers.
