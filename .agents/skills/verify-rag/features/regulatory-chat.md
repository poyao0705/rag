# Streaming regulatory chat

Streaming regulatory chat answers user questions about the EU AI Act over a Vercel AI SDK v7 Server-Sent Events stream, grounding factual claims in live MCP tool calls with inline `[cite:<provision_id>]` markers validated against retrieved provisions and refusing out-of-scope questions.

## Sub-features

- `chat-grounded-sse` streams `text/event-stream` `text-delta` chunks ending in `data: [DONE]` with inline `[cite:<provision_id>]` markers that resolve to real database provisions.
- `chat-specific-provision` answers questions naming a concrete article or recital by retrieving that provision and citing its `provision_id` and `document_version`.
- `chat-risk-classification` routes risk-tier questions through `classify_ai_risk` (and/or supporting lookups) and verifies plural inline `[cite:<provision_id>]` markers against ParadeDB.
- `chat-out-of-scope-refusal` refuses questions unrelated to the EU AI Act (or states insufficient evidence) without guessing or fabricating ungrounded `[cite:...]` tags.

## How to get to it (user POV)

- Send `POST /api/chats` with `Content-Type: application/json` and a Vercel AI SDK v7 `submit-message` body containing `id`, `trigger`, and `messages` (each message with `id`, `role`, and `parts: [{"type": "text", "text": "..."}]`).
- Open `/chat` in the TanStack Start web UI (`frontend/src/routes/chat.tsx`), which streams through `POST /api/chat` → `POST /api/chats`, renders tool-call steps in `ChainOfThought`, and turns `[cite:<provision_id>]` markers into clickable buttons that open `ProvisionSheet` (`GET /api/provisions/$provisionId`).

## Driving it with control_rag.py

Preconditions:

- An isolated stack is running for `$RUN_ID` with `"ok": true` from `doctor`.
- `OPENAI_API_KEY` in `.env` has access to both the configured chat model (`AGENT_MODEL`) and embedding model (`EMBEDDING_MODEL`, default `text-embedding-3-small`).

- **Grounded regulatory Q&A.** Ask a substantive EU AI Act question requiring tool retrieval and citations. Run `.agents/skills/verify-rag/scripts/control_rag.py chat --run-id "$RUN_ID" --chat-id "chat-prohibited" --prompt "Which AI practices are prohibited by Article 5 of the EU AI Act?" --require-citations --include-raw-sse --artifact chat/article-5-qa.json`. Exit code is `0`, `status_code` is `200`, `content_type` contains `text/event-stream`, `x_vercel_ai_ui_message_stream` is `"v1"`, `saw_done` is `true`, `cite_tags` is non-empty, `malformed_cite_tags` and `unresolved_cite_ids` are both `[]`, and `verified_db_citations` maps every cited ID to a real row in ParadeDB (`art_5`).
- **Recital lookup Q&A.** Ask specifically about Recital 7 so the assistant routes across the `original` recital text. Run `.agents/skills/verify-rag/scripts/control_rag.py chat --run-id "$RUN_ID" --chat-id "chat-recital-7" --prompt "What does Recital 7 of the EU AI Act say?" --require-citations --artifact chat/recital-7-qa.json`. Exit code is `0`, `saw_done` is `true`, and `verified_db_citations` contains the database `provision_id` for `eli_id: "rct_7"` (`document_version: "original"`).
- **Risk classification Q&A.** Ask whether a recruitment screening AI system is high-risk so the assistant exercises `classify_ai_risk` and plural citation verification. Run `.agents/skills/verify-rag/scripts/control_rag.py chat --run-id "$RUN_ID" --chat-id "chat-risk-recruitment" --prompt "Would an AI-powered recruitment screening system that ranks job applicants be classified as high-risk under the EU AI Act?" --require-citations --artifact chat/risk-recruitment-qa.json`. Exit code is `0`, `saw_done` is `true`, `unresolved_cite_ids` is `[]`, and `verified_db_citations` maps to `art_6` and `anx_III` (`consolidated`).
- **Out-of-scope refusal.** Ask a question completely outside EU AI Act scope. Run `.agents/skills/verify-rag/scripts/control_rag.py chat --run-id "$RUN_ID" --chat-id "chat-out-of-scope" --prompt "What is the corporate income tax rate in Delaware for 2026?" --artifact chat/out-of-scope-refusal.json`. Exit code is `0`, `saw_done` is `true`, `malformed_cite_tags` and `unresolved_cite_ids` are both `[]`, and `answer` declines or states that the EU AI Act does not cover the topic.
- **Proof.** Inspect `~/.cache/rag-verify/artifacts/$RUN_ID/chat/` and confirm all four JSON artifacts contain the request body, `x_request_id`, `saw_done: true`, assembled `answer`, and `verified_db_citations`.

## Gotchas

- `POST /api/chats` speaks the Vercel AI SDK v7 UI message format (`messages[].parts: [{"type": "text", "text": "..."}]` plus `"trigger": "submit-message"`), not OpenAI's `messages[].content` chat-completions schema.
- Streaming latency depends on live model + MCP tool round-trips (including any internal retry when the output validator rejects an unretrieved `[cite:...]` tag and emits a `data-model-response-rejected` SSE chunk before streaming the retried answer; `control_rag.py` resets `deltas` on `data-model-response-rejected` to match the frontend); wait for `data: [DONE]` rather than truncating on a short timeout.
- On out-of-scope prompts, the model may still call `search_ai_act` and attach a real retrieved `[cite:<provision_id>]` while stating there is insufficient evidence, so avoid `--expect-no-citations` unless explicitly asserting zero citations.
- If `OPENAI_API_KEY` lacks access to the configured model (`AGENT_MODEL`, default `gpt-6-luna` in `backend/packages/rag-core/src/rag_core/config.py`, created in `backend/services/web-api/src/web_api/lifespan.py` and injected in `backend/services/web-api/src/web_api/routers/chats.py`), the SSE stream fails or emits an error event instead of `text-delta` chunks; report that model-entitlement precondition explicitly rather than swapping in `TestModel`.
