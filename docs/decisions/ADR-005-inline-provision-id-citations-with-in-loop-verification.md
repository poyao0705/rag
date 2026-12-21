# ADR-005: Inline Provision-ID Citations with In-Loop Verification and Tool Tracing

## Context and Problem Statement

Every factual claim in the assistant's response must cite an exact EU AI Act provision and document version, and every cited provision must be verified to exist in the context retrieved for that conversation. At the same time, the chat endpoint streams responses to a web UI via `VercelAIAdapter`, needs clickable citations even when a source is rendered in an in-app panel rather than an external link, and must log structured latency/status traces for every MCP tool invocation.

How should citations be represented, mapped to UI components, and verified without relying on fragile prose parsing or expensive per-turn LLM judges?

## Considered Options

- **Inline `[cite:<provision_id>]` markers + `process_tool_call` capture + `@agent.output_validator` (`ModelRetry`)** — Tools return structured `Citation` objects keyed by `provisions.id`; the LLM cites `[cite:<provision_id>]`; `process_mcp_tool_call` records retrieved citations and `ToolTrace` metrics into per-request `AgentDeps`; `@agent.output_validator` rejects unretrieved IDs inside the agent loop.
- **Free-form legal prose parsing** — Let the LLM write arbitrary text like "Article 5(1) consolidated" and regex-parse it back to database rows.
- **Structured JSON-only `output_type` without text streaming** — Force non-streaming JSON responses `{answer, cited_provision_ids}` on the chat endpoint.
- **LLM-as-a-judge verification on every live turn** — Run a second LLM call per chat message to verify citations.

## Decision Outcome

Chosen option: **"Inline `[cite:<provision_id>]` markers + `process_tool_call` capture + `@agent.output_validator` (`ModelRetry`)"**, because it makes citation verification deterministic and near-zero cost inside the agent loop, supports multi-turn history, enables streaming clickable UI pills, and unifies citation tracking with structured MCP tool tracing.

### Rationale

- **Provision-level identity (`provision_id`, not `chunk_id`):** Legal citations identify a provision (and its `document_version`), not an internal chunk index. Keeping `chunk_id` on `RetrievedChunk` and `provision_id` on `Citation` ensures `search_ai_act` and `get_provision` share one `Citation` schema and deduplicate multiple chunks from the same article automatically.
- **In-loop self-correction (Agentic RAG):** `@agent.output_validator` (`verify_citations` in `api/agents/agent.py`) matches all `[cite:...]` tags (`r"\[cite:([^\]]*)\]"`) and verifies every tag matches an exact integer `provision_id` in `valid_ids` (combining current-turn `deps.retrieved_citations` and prior-turn `ToolReturnPart` history in `ctx.messages`), rejecting unretrieved, empty, or malformed tags (e.g. `[cite:art_5]`, `[cite:42, 99]`, `[cite:]`). On invalid tags, raising `ModelRetry` keeps recovery inside the agent loop, bounded by env-configurable `UsageLimits(tool_calls_limit=settings.agent_tool_calls_limit)` (default `8`) and bounded OpenAI client timeout/retries (`AGENT_OPENAI_TIMEOUT`, `AGENT_OPENAI_MAX_RETRIES`).
- **Single interception point for tracing + citations:** `MCPToolset(..., process_tool_call=process_mcp_tool_call, tool_error_behavior="retry", max_retries=settings.mcp_max_retries)` (default `2`) records `ToolTrace(tool_name, args, status, latency_ms, output_summary)` and logs via `structlog` alongside capturing every returned `Citation`.
- **UI-ready mapping without LLM URL hallucination:** `VercelAIAdapter` streams tool outputs (`tool-output-available`) containing ground-truth `Citation` metadata and text (`[cite:312]`). The frontend maps `provision_id -> Citation` in O(1) to render clickable pills that open an in-app side panel (and strips any unretrieved ID).

### Consequences

- Good, because citation verification runs in microseconds at $0 cost and prevents the model from fabricating URLs, titles, or unretrieved article IDs.
- Good, because follow-up turns citing provisions retrieved earlier in the same conversation pass verification automatically via `ctx.messages`.
- Good, because every MCP tool call (including failures) produces structured latency and status traces in `AgentDeps.traces` and `structlog`.
- Bad, because under `VercelAIAdapter` raw text streaming, text deltas flush to the client before `@agent.output_validator` runs; if a `ModelRetry` occurs on a streamed turn, a correction step follows, so the frontend must still ignore/strip any `[cite:<id>]` absent from streamed tool outputs.
- Bad, because deterministic ID checking proves a cited provision was retrieved, not that the passage semantically entails the claim (faithfulness still belongs in offline evaluation).

### Revisit Triggers

Re-evaluate this design if:

- Streaming UX cannot tolerate a retry step after an invalid streamed citation (switch to buffering `[cite:...]` tokens at the stream boundary or use a non-streaming structured `RagAnswer` endpoint).
- Claim-level entailment checks become required online (add asynchronous background LLM-judge sampling on traces).
