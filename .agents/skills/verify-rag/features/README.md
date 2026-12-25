# EU AI Act RAG verification map

This directory is the maintained source for verifying the user-facing behavior of the EU AI Act Regulatory RAG & Agent stack (`FastAPI`, `FastMCP`, and `ingest.ingest`). Read this index before driving the stack, then use the matching feature file as the verification recipe.

## Baseline preconditions

- `paradedb-rag` is running on `127.0.0.1:5432` (`docker compose up -d paradedb`) with Alembic migrations at head and both `consolidated` and `original` EUR-Lex acts ingested.
- `.env` defines valid `POSTGRES_*` credentials and a working `OPENAI_API_KEY` (required by `search_ai_act` query embeddings, `POST /api/chats` responses, and `ingest.ingest`).
- Pick a unique `RUN_ID` (for example `export RUN_ID="verify-$(date +%s)"`) and start an isolated stack with `.agents/skills/verify-rag/scripts/control_rag.py launch --run-id "$RUN_ID"`.
- Run `.agents/skills/verify-rag/scripts/control_rag.py doctor --run-id "$RUN_ID"` and require `"ok": true` before driving any feature.
- Never drive an instance that was not started by the current verification run.

## Driving conventions

- Start every recipe from a clean `doctor` state unless its preconditions say otherwise.
- Drive HTTP and SSE endpoints (`GET /health`, `GET /api/provisions/{provision_id}`, `POST /api/chats`) and MCP Streamable HTTP tools (`search_ai_act`, `get_provision`, `classify_ai_risk`) through `.agents/skills/verify-rag/scripts/control_rag.py`.
- Treat every command, route path, tool name, and parameter value as literal.
- After any step that intentionally stops `FastMCP` (`stop-mcp`), restore it with `start-mcp` and `restart-api`, then re-run `doctor` before continuing to another feature.
- Always run `.agents/skills/verify-rag/scripts/control_rag.py cleanup --run-id "$RUN_ID"` at the end of the session (and after any aborted attempt). Never delete `~/.cache/rag-verify/artifacts/$RUN_ID/` during cleanup.

## Proof and skip reporting

- Pass `--artifact <feature>/<step>.json` on every proof-bearing step so request inputs and observable outputs are written under `~/.cache/rag-verify/artifacts/$RUN_ID/`.
- HTTP/SSE proof includes status code, `content-type`, `x-request-id`, response payload or assembled SSE stream, and `saw_done` for streams.
- MCP proof includes the tool name, literal input arguments, structured return payload (or `ToolError` message when testing error paths), and result counts.
- Citation and ingestion proof includes a read-only database check (`verified_db_citations` on `chat` and `classify-risk`, `db-corpus` on `corpus-ingestion`).
- Report any unreachable path (for example missing `OPENAI_API_KEY` or offline EUR-Lex Cellar endpoint) with the attempted command and the exact unmet precondition. Do not substitute mocked models or unit tests as live proof.

## Feature entry contract

Each feature file starts with an H1 title and one paragraph describing the user-visible behavior. It then uses exactly four H2 sections in this order.

1. `Sub-features` lists short IDs with one line for each behavior.
2. `How to get to it (user POV)` lists every user or client entry point.
3. `Driving it with control_rag.py` starts with `Preconditions:` and uses labeled bullets that pair each user action with an exact command and observable result.
4. `Gotchas` lists traps that can waste or invalidate a verification run.

Keep implementation details out of the map. Name only user paths, stable handles, required state, commands, and observable proof.

## Features

- [Health and MCP readiness](./health-readiness.md) covers `GET /health` live FastMCP + Postgres `SELECT 1` probing (`mcp_ok`, `db_ok`), HTTP `503` degraded reporting when MCP is down, and recovery to HTTP `200`.
- [EU AI Act hybrid search](./hybrid-search.md) covers `search_ai_act` schema discovery, effective-corpus hybrid search, version/section/chapter filtering, and invalid-filter errors.
- [Exact provision lookup](./exact-provision.md) covers both MCP `get_provision` (identifier normalization, automatic recital routing to `original`, cross-version hints, and invalid-identifier errors) and HTTP `GET /api/provisions/{provision_id}` (`200`, `404`, and `422` bounds validation).
- [EU AI Act risk classification](./risk-classification.md) covers `classify_ai_risk` tier classification (`prohibited`, `high_risk`, `limited_risk`, `minimal_risk`), database-verified citations, and blank-input validation errors.
- [Streaming regulatory chat](./regulatory-chat.md) covers `POST /api/chats` Vercel AI SDK v7 SSE streaming, database-verified `[cite:<provision_id>]` inline citations, specific provision and risk-classification questions, and out-of-scope refusals.
- [Idempotent corpus ingestion](./corpus-ingestion.md) covers `python -m ingest.ingest` unchanged-document skipping and read-only ParadeDB corpus verification.

*(Note: The TanStack Start web UI in `frontend/src/routes/chat.tsx` — including `/api/chat` and `/api/provisions/$provisionId` server proxies, `ChainOfThought`, and `ProvisionSheet` — sits above these FastAPI endpoints and is outside `control_rag.py`'s backend-stack scope.)*
