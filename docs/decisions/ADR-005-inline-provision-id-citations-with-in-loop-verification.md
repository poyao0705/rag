# ADR-005: Inline Provision-ID Citations with In-Loop Verification

## Context and Problem Statement

Every factual claim in the assistant's response must cite an exact EU AI Act provision and document version, and every cited provision must be verified to exist in the context retrieved for that conversation. At the same time, the chat endpoint streams responses to a web UI via `VercelAIAdapter` and needs clickable citations that map deterministically to structured provision metadata without relying on fragile prose parsing or expensive per-turn LLM judges.

How should citations be represented across the MCP/API/UI boundary and verified during generation?

## Considered Options

- **Inline `[cite:<provision_id>]` markers + `ToolReturnPart` history inspection + `@agent.output_validator` (`ModelRetry`)** — Tools return structured `Citation` objects keyed by `provisions.id`; the LLM cites `[cite:<provision_id>]`; `@agent.output_validator` extracts retrieved provision IDs from `ToolReturnPart` messages in conversation history and rejects unretrieved or malformed tags inside the agent loop.
- **Free-form legal prose parsing** — Let the LLM write arbitrary text like "Article 5(1) consolidated" and regex-parse it back to database rows.
- **Structured JSON-only `output_type` without text streaming** — Force non-streaming JSON responses `{answer, cited_provision_ids}` on the chat endpoint.
- **LLM-as-a-judge verification on every live turn** — Run a second LLM call per chat message to verify citations.

## Decision Outcome

Chosen option: **"Inline `[cite:<provision_id>]` markers + `ToolReturnPart` history inspection + `@agent.output_validator` (`ModelRetry`)"**, because it makes citation verification deterministic and near-zero cost inside the agent loop, works across multi-turn conversations, and lets the UI resolve canonical provisions on demand without letting the LLM fabricate URLs or titles.

### Rationale

- **Provision-level identity (`provision_id`, not `chunk_id`):** Legal citations identify a provision and its `document_version`, not an internal chunk index. Keying citations by `provision_id` lets `search_ai_act` and `get_provision` share one `Citation` contract and deduplicate multiple chunks from the same article automatically.
- **Deterministic in-loop self-correction (Agentic RAG):** Validating `[cite:<id>]` markers against retrieved IDs (combining current-turn tool results and prior-turn `ToolReturnPart` history) catches hallucinated or malformed citations immediately and uses `ModelRetry` to let the model self-correct within bounded usage limits.
- **Canonical on-demand lookup without URL or text hallucination:** The LLM only emits integer `[cite:<provision_id>]` markers rather than URLs or titles. The frontend renders `[cite:<id>]` inline via `<cite-ref>` and fetches canonical provision metadata and full legal text on demand from `GET /api/provisions/{provision_id}` (ADR-010), rather than streaming duplicated `Citation` payloads alongside text deltas.

### Consequences

- Good, because citation grounding checks run deterministically at zero extra LLM cost and prevent fabricated URLs, titles, or unretrieved article IDs.
- Good, because multi-turn follow-up questions citing provisions from earlier turns pass verification automatically via conversation history.
- Bad, because raw text streaming flushes tokens before `@agent.output_validator` runs; if a `ModelRetry` occurs on a streamed turn, a correction pass follows and the frontend must discard text prior to `data-model-response-rejected` (and any unretrieved `[cite:<id>]` clicked mid-stream resolves via `GET /api/provisions/{provision_id}` rather than client-side stream gating).
- Bad, because ID checking proves a cited provision was retrieved, not that its text semantically entails the claim (faithfulness still belongs in offline evaluation).

### Revisit Triggers

Re-evaluate this design if:

- Streaming UX cannot tolerate a retry step after an invalid streamed citation (buffer `[cite:...]` tokens at the stream boundary or move to a structured non-streaming response).
- Online claim-level faithfulness verification becomes required (add asynchronous LLM-judge evaluation on sampled traces).
