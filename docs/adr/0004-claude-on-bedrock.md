# ADR 0004: Claude on Bedrock with client side refusal fallback

Status: accepted

## Context

The project targets AWS. The agent needs strict tool use, structured outputs and long context reading of filings; the judge should be a different, cheaper model. Bedrock serves Claude through the Mantle endpoint with the Messages API, but does not support the first party server side `fallbacks` parameter.

## Decision

Use the Anthropic Python SDK's `AnthropicBedrockMantle` client. The agent runs on Claude Opus 5.5 with adaptive thinking and an explicit effort (`high` for the agent, `medium` for the planner), strict tool schemas with `tool_choice` auto (forced tool choice is not accepted on this model), structured outputs through `messages.parse`, and prompt caching on the system prompt and tools. Refusals are retried on Claude Opus 4.8 by the SDK's `BetaRefusalFallbackMiddleware`. The judge runs on Claude Sonnet 5.5. A setting switches to the first party API, where the server side fallback is used instead. Titan Text Embeddings V2 and Cohere Rerank also run on Bedrock, so one IAM role covers every model call.

## Consequences

* No API keys in the deployment: ECS tasks and CI authenticate with IAM roles (`bedrock-mantle:CreateInference`, `bedrock:InvokeModel`).
* Model access for Opus 5.5 and Sonnet 5.5 must be requested in the Bedrock console before first use.
* Thinking blocks are passed back unchanged within a run; the fallback model runs without them, which the middleware handles.
* Model IDs are settings, so an eval run can compare models or effort levels without code changes.
