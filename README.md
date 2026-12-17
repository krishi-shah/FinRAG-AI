# FinRAG v3: an agent that answers questions about SEC filings, does the math with tools, and cites every number

Ask "How did Apple's net margin change from FY2022 to FY2023, and what drove it?" and FinRAG plans the question, searches 10-K and 10-Q filings in Postgres (pgvector plus full text), pulls exact figures from XBRL, computes the margin with a calculator tool instead of in its head, writes a structured answer where every claim points at evidence, and then checks that answer deterministically before you see it. If the filings do not say, it declines.

Stack: **LangGraph**, **Claude on Amazon Bedrock** (structured outputs, strict tool use, prompt caching, refusal fallback), **Postgres 16 + pgvector**, **Titan Text Embeddings V2**, **RAGAS plus a calibrated LLM judge**, **Langfuse** tracing, **FastAPI** with streaming, **Terraform** for **ECS Fargate + RDS** on AWS, GitHub Actions with an eval quality gate.

> The previous version (LangChain, FAISS, FinBERT) lives in [`legacy/`](legacy/) for comparison.

## Demo

[![FinRAG working out Microsoft's fiscal 2023 revenue growth, with its calculation and sources](docs/demo/finrag-demo.gif)](docs/demo/finrag-demo.mp4)

[Watch the video](docs/demo/finrag-demo.mp4) (38 seconds). It is a recording of the real app answering from Microsoft's SEC filings with the [free local model](#free-local-models) on a laptop with a 4 GB GPU. The answer took 2 minutes 50 seconds, so the waiting time is sped up 12x. Other questions can take longer, and the small model gets some of them wrong.

There is no hosted version, because each answer needs a running model and database. To try it yourself, follow the [quick start](#quick-start-local).

## How it works

```mermaid
flowchart LR
    Q([question]) --> P[plan<br/>structured output]
    P -->|needs data| A[agent<br/>Claude + tools]
    P -->|out of scope| S
    A -->|tool calls| T[tools]
    T --> A
    A -->|done or budget spent| S[synthesize<br/>FinAnswer schema]
    S --> V{verify<br/>deterministic}
    V -->|problems, one retry| S
    V --> R([answer + citations + calculations])
```

| Node | What it does |
|---|---|
| `plan` | Breaks the question into sub questions with company, fiscal period and the kind of evidence needed (text, XBRL fact, calculation). Flags questions outside the corpus early. |
| `agent` | Claude chooses tools until it has the evidence. Strict JSON schemas on every tool; an iteration budget caps the loop. |
| `tools` | `search_filings` (hybrid search with filters), `find_xbrl_concepts`, `get_xbrl_fact`, `calculate`, `list_filings`. Every result gets an evidence id: `C#` for a chunk, `F#` for an XBRL fact, `K#` for a calculation. |
| `synthesize` | Writes a `FinAnswer` with Pydantic validated structured output: claims, each with evidence ids and verbatim quotes. |
| `verify` | No LLM. Checks that every cited id exists, every quote is a real substring of its source, and every number in the answer is supported by cited evidence (with rounding and scale tolerance: $383.3 billion matches 383,285,000,000). Failures go back to `synthesize` once, with the list of problems. |

The calculator is why the numbers can be trusted: `calculate` takes named inputs that each cite an `F#`, `C#` or earlier `K#` value (inputs that do not match their evidence are rejected), evaluates with `simpleeval`, and returns a `K#` id that the answer must cite. Percent change, CAGR, margins and ratios have named helpers so the model does not improvise formulas.

### Retrieval

Filings come from SEC EDGAR (submissions API plus the primary HTML document). The parser understands 10-K Items and 10-Q Part and Item numbering, drops hidden inline XBRL headers, HTML comments and tables of contents, and turns tables into Markdown so they survive chunking. Chunks are about 700 tokens, packed on paragraph boundaries, with tables kept whole when possible (split by rows with the header repeated when not), and each chunk carries a context header (`Apple Inc. | 10-K FY2023 | Item 7. MD&A`).

Search is one SQL query: an HNSW cosine search and a `tsvector` search, fused with reciprocal rank fusion keyed by chunk id, with metadata filters (ticker, form, fiscal year, section) applied inside both branches. `hnsw.iterative_scan` keeps filtered vector search from returning too few rows. Cohere Rerank 3.5 on Bedrock is optional.

XBRL facts come from the companyfacts API into their own table, so "what was revenue" is a lookup, not a reading comprehension problem. The fiscal year of each value is derived from its filing's report date rather than trusted from the frames field.

### Models

These are the defaults. To run without any paid service, see [Free local models](#free-local-models).

| Role | Default (Bedrock) | Why |
|---|---|---|
| Agent and synthesis | `anthropic.claude-opus-5-5`, effort `high` | Strong tool use and long context reading. Effort is set explicitly because this model defaults to `medium`. |
| Planner | same model, effort `medium` | Short structured output; less thinking needed. |
| Refusal fallback | `anthropic.claude-opus-4-8` | Bedrock does not support server side fallbacks, so the SDK's `BetaRefusalFallbackMiddleware` retries a declined request client side. |
| Judge | `anthropic.claude-sonnet-5-5` | A different model from the one being judged, at lower cost. |

Every model ID is a setting (`FINRAG_AGENT_MODEL` and friends). `FINRAG_LLM_PROVIDER=anthropic` switches to the first party Claude API.

**Model access:** on Bedrock, Claude Opus 5.5 and Sonnet 5.5 need access requested in the console before the first call. Claude on Bedrock is served through the Mantle endpoint, whose IAM action is `bedrock-mantle:CreateInference`; the Terraform task role grants it.

## Quick start (local)

Requires Python 3.11+, [uv](https://docs.astral.sh/uv/), Docker, and AWS credentials with Bedrock model access.

```bash
cp .env.example .env            # set FINRAG_SEC_USER_AGENT to your real name and email (the SEC requires it)
make install
docker compose up -d db && make migrate
make ingest TICKERS="AAPL MSFT"  # downloads recent 10-K and 10-Q filings plus XBRL facts
make api                         # http://localhost:8000/docs
make ui                          # http://localhost:8501
```

Or everything in containers: `docker compose up --build`.

No AWS yet? `make demo` ingests a small Apple 10-K excerpt from the test fixtures with offline hashing embeddings, so you can exercise the database and search. Answering questions still needs a model; `FINRAG_LLM_PROVIDER=anthropic` with `ant auth login` (or `ANTHROPIC_API_KEY`) works too.

```bash
curl -s localhost:8000/ask -H 'content-type: application/json' \
  -d '{"question": "What was Apple total net sales in fiscal 2023?"}' | jq .
```

`POST /ask/stream` streams graph progress as server sent events (plan, each tool call, then the answer). `POST /feedback` records a thumbs up or down as a score on the run's Langfuse trace.

### Free local models

[Ollama](https://ollama.com) can replace both Claude and Titan, so no AWS account or API key is needed:

```bash
ollama pull qwen3:4b-instruct
ollama pull qwen3-embedding:0.6b
```

Then set these in `.env` before ingesting:

```bash
FINRAG_LLM_PROVIDER=ollama
FINRAG_AGENT_MODEL=qwen3:4b-instruct
FINRAG_JUDGE_MODEL=qwen3:4b-instruct
FINRAG_EMBEDDING_PROVIDER=ollama
FINRAG_EMBEDDING_MODEL=qwen3-embedding:0.6b
FINRAG_SEARCH_TOP_K=4
FINRAG_MAX_EVIDENCE_CHARS=24000
```

Expect slower and weaker answers than with Claude. Run evals with `--concurrency 1`. When the judge is the same small model as the agent, its scores are not independent; rely on the deterministic metrics. Vectors from different embedding models cannot be mixed, so start from an empty database when switching.

## Evaluation

This README reports no scores on purpose: run the suite against your own corpus and deployment. Results land in `evals/results/<timestamp>_<tag>/report.md`.

| Dataset | Size | Ground truth |
|---|---|---|
| `smoke.jsonl` | 5 | Apple FY2023 figures checked against the 10-K, including a computed net margin and a year over year change. Runs in CI. |
| `golden.jsonl` | 23 | Converted from v1. Items marked `needs_review` are skipped until a human confirms them (`--include-unreviewed` to force). |
| `unanswerable.jsonl` | 15 | Questions the corpus cannot answer (future periods, companies not ingested, opinions). The right answer is a refusal. |
| `xbrl_generated.jsonl` | generated | `python -m evals.build_xbrl_questions` builds calculation questions whose answers come straight from XBRL, so they are exact. |
| FinanceBench | external | `python -m evals.financebench` converts the open source FinanceBench sample for the companies you have ingested. |

Metrics:

* **Deterministic:** numeric recall (expected numbers appear in the answer, with rounding tolerance), refusal accuracy, verifier pass rate, citation count, latency p50 and p95, tokens and estimated cost per answer.
* **LLM judge** ([rubric](evals/rubric.md)): correctness, completeness and citation support, 1 to 5 each, with reasons. Before trusting it, label 30 to 50 answers yourself and run `python -m evals.calibration score`, which reports Cohen's kappa between you and the judge.
* **RAGAS** (`--ragas`): faithfulness, response relevancy, context precision and context recall, computed with the same Bedrock judge through a small adapter.
* **Retrieval only:** `python -m evals.retrieval_bench --k 5 10` gives recall@k and MRR for hybrid vs dense vs sparse.

Ablations are one flag away, so design choices can be defended with data:

```bash
finrag-eval --suite full --tag baseline
finrag-eval --suite full --tag dense_only --set search_mode=dense
finrag-eval --suite full --tag no_calc    --set disabled_tools='["calculate"]'
finrag-eval --suite full --tag no_xbrl    --set disabled_tools='["get_xbrl_fact","find_xbrl_concepts"]'
finrag-eval --suite full --tag effort_med --set agent_effort=medium
```

`evals/thresholds.yaml` defines the gate: the run exits non zero if a metric falls outside its bounds. Raise the floors once a baseline exists; never lower one to get green.

## Observability

With Langfuse keys set, every request is one trace: the graph run, each LLM call with tokens, cache reads and estimated cost, each tool call with inputs and outputs, and the verifier result. Prompts can be managed in Langfuse (fetched by label, falling back to the versions in code). Eval runs tag their traces and attach every score to them, and user feedback from the UI becomes a score too. Without keys, tracing is a no op.

## Deploying to AWS

`infra/terraform` creates:

* a VPC across two AZs (only the load balancer and NAT gateway are public),
* RDS PostgreSQL 16 with a password managed in Secrets Manager,
* ECR repositories and an ECS Fargate cluster running the API and UI behind an ALB (UI by default, API paths routed to FastAPI, 300 second idle timeout for streaming, CPU autoscaling for the API),
* one off migration and ingestion task definitions, plus a daily EventBridge Scheduler run that ingests new filings,
* least privilege IAM roles, a GitHub OIDC deploy role, a Secrets Manager secret for Langfuse keys, and an optional AWS Budgets alert.

```bash
cd infra/terraform
cp terraform.tfvars.example terraform.tfvars   # set sec_user_agent, budget_email, optionally a certificate
terraform init && terraform apply
```

Then set repository variables from `terraform output` (`AWS_DEPLOY_ROLE_ARN` and `AWS_EVAL_ROLE_ARN` both take `github_deploy_role_arn`; also `ECS_CLUSTER`, `ECS_SUBNETS`, `ECS_SECURITY_GROUP`, `AWS_REGION`, `SEC_USER_AGENT`) and run the Deploy workflow. It builds both images, runs migrations as an ECS task, and rolls the services. Put the Langfuse keys in the `finrag/langfuse` secret when you want tracing. The defaults (one NAT gateway, `db.t4g.small`, one task per service) are sized for a demo.

## Repository layout

```
finrag/
  agent/          LangGraph graph, nodes, prompts, schemas, deterministic verifier, service
  tools/          tool schemas and runner, calculator, evidence store, number matching, reranker
  ingest/         EDGAR client, section parser, chunker, embeddings, XBRL, pipeline CLI
  db/             SQLAlchemy models, hybrid search SQL, Alembic migrations
  llm/            Claude client (Bedrock or first party), cost estimates, refusal fallback
  observability/  Langfuse helpers
  api/            FastAPI app
ui/               Streamlit client
evals/            runner, metrics, judge, RAGAS adapter, calibration, datasets
infra/terraform/  AWS
docs/adr/         design decisions
legacy/           v1
```

## Development

```bash
make lint typecheck
make test       # unit tests; database tests are skipped without a test database
make test-db    # also runs the pgvector tests against a local Postgres
```

Tests call no model and no SEC endpoint: a scripted fake LLM drives the graph, an in memory repository stands in for Postgres, and EDGAR responses are recorded fixtures. CI runs lint, mypy, the tests against a pgvector service container, and (once AWS is configured) the smoke eval with its quality gate.

## Design decisions

* [ADR 0001: LangGraph state machine with a deterministic verifier](docs/adr/0001-langgraph-agent-with-verifier.md)
* [ADR 0002: Postgres with pgvector and hybrid search in one query](docs/adr/0002-pgvector-hybrid-search.md)
* [ADR 0003: Numbers come from XBRL and a calculator tool](docs/adr/0003-xbrl-and-calculator.md)
* [ADR 0004: Claude on Bedrock with client side refusal fallback](docs/adr/0004-claude-on-bedrock.md)

## Limitations

* The corpus is whatever you ingest; the agent declines questions outside it rather than answering from memory.
* XBRL coverage varies by company and concept; some values exist only in text and are cited from chunks.
* The golden set is small and partly unreviewed. Treat scores from it as directional until it is reviewed and extended.
* Not investment advice.

## License

MIT
