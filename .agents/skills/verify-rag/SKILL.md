---
name: verify-rag
description: "Drive and verify the EU AI Act Regulatory RAG & Agent stack end to end: isolated FastAPI HTTP/SSE endpoints (GET /health, GET /api/provisions/{provision_id}, POST /api/chats), FastMCP Streamable HTTP tools (search_ai_act, get_provision, classify_ai_risk), and the EUR-Lex corpus ingestion CLI (python -m ingest.ingest) against ParadeDB. Use when proving API, MCP, retrieval, risk classification, citation, or ingestion behavior."
---

# Verify EU AI Act RAG

Drive a live, checkout-matched instance of the EU AI Act Regulatory RAG & Agent stack (`FastMCP` over Streamable HTTP + `FastAPI` over HTTP/SSE + `ParadeDB` PostgreSQL) and capture JSON proof artifacts that survive teardown.

Read [`features/README.md`](features/README.md) first, then open the feature file matching the behavior under test.

## Launch

### Cold database bootstrap (empty ParadeDB volume)

Run these once when starting from an empty database volume or fresh checkout:

```bash
cp -n .env.example .env
# Ensure OPENAI_API_KEY and POSTGRES_* are set in .env
docker compose up -d paradedb
uv --directory backend sync
uv --directory backend/migrations run alembic upgrade head
uv --directory backend run python -m ingest.ingest
```

`ready` means ParadeDB is healthy on `127.0.0.1:5432`, `alembic_version` is at head, `acts` holds both `consolidated` and `original`, and `chunks` is populated (`655` chunks across `439` provisions). A passing `pg_isready` container health check alone is not usable readiness.

### Start an isolated verification run

Pick a unique `RUN_ID` (for example `run-1` or `pr-42`) and launch isolated `FastMCP` and `FastAPI` child processes on ephemeral localhost ports:

```bash
export RUN_ID="verify-$(date +%s)"
.agents/skills/verify-rag/scripts/control_rag.py launch --run-id "$RUN_ID"
```

`launch` refuses to double-start an active `RUN_ID`, verifies ParadeDB + Alembic head + seeded corpus before spawning, binds two free `127.0.0.1` ports (`mcp_port`, `api_port`), starts `python -m mcp_server.server` and `uvicorn web_api.main:app` (`MCP_SERVER_URL=http://127.0.0.1:<mcp_port>/mcp`), and returns only after FastMCP answers `list_tools()` and FastAPI `GET /health` returns HTTP `200` with `mcp_ok: true` and `db_ok: true` (for example `{"status": "ok", "mcp_ok": true, "db_ok": true, "mcp_tools": 3}`). If startup fails partway, `launch` terminates whatever it started and removes its scratch directory.

**Isolation boundary:** Each `RUN_ID` gets its own TCP ports, child PIDs, scratch directory (`~/.cache/rag-verify/runs/<run_id>/`), and artifact directory (`~/.cache/rag-verify/artifacts/<run_id>/`), so multiple read-only verification runs can execute concurrently without colliding with each other or with a developer's `:8000`/`:8001` servers. All local runs share the local `paradedb-rag` PostgreSQL database configured in `.env`; do not run destructive database resets or concurrent `ingest.ingest` mutations while another verification run is active.

Teardown command (always run when finished or after a failed drive):

```bash
.agents/skills/verify-rag/scripts/control_rag.py cleanup --run-id "$RUN_ID"
```

## Doctor

Run `doctor` before driving any feature and immediately whenever a response looks unexpected:

```bash
.agents/skills/verify-rag/scripts/control_rag.py doctor \
  --run-id "$RUN_ID" \
  --artifact doctor/baseline.json
```

`doctor` is strictly read-only and exits `0` only when all of the following hold:

- Recorded `git_head` and `code_fingerprint` (SHA-256 of non-test `backend/packages/`, `backend/services/`, `backend/jobs/` `*.py`) match the current checkout (no stale committed or uncommitted code running).
- Both recorded `mcp_pid` and `api_pid` are alive and their `ps` command lines still own `mcp_server.server` with `--port <mcp_port>` and `uvicorn` (`web_api.main:app`) with `--port <api_port>`.
- ParadeDB is reachable, `alembic_version` equals the current Alembic head, `acts` contains `["consolidated", "original"]`, and `chunks` is non-empty.
- FastMCP `list_tools()` exposes `["classify_ai_risk", "get_provision", "search_ai_act"]`.
- FastAPI `GET /health` returns HTTP `200` with `mcp_ok: true` and `db_ok: true`.

## Drive

Use `.agents/skills/verify-rag/scripts/control_rag.py` with real routes, MCP tool names, and parameters from this repo:

```bash
# HTTP GET /health (assert 200 healthy or 503 degraded)
.agents/skills/verify-rag/scripts/control_rag.py health \
  --run-id "$RUN_ID" \
  --expect-status 200 \
  --artifact health/ok.json

# Simulate MCP outage and recovery on this run's isolated port
.agents/skills/verify-rag/scripts/control_rag.py stop-mcp --run-id "$RUN_ID"
.agents/skills/verify-rag/scripts/control_rag.py health \
  --run-id "$RUN_ID" \
  --expect-status 503 \
  --artifact health/degraded-503.json
.agents/skills/verify-rag/scripts/control_rag.py start-mcp --run-id "$RUN_ID"
.agents/skills/verify-rag/scripts/control_rag.py restart-api --run-id "$RUN_ID"

# Inspect live FastMCP tool schemas & dynamic chapter table of contents
.agents/skills/verify-rag/scripts/control_rag.py mcp-tools \
  --run-id "$RUN_ID" \
  --artifact search/mcp-tools.json

# Drive MCP tool search_ai_act over Streamable HTTP
.agents/skills/verify-rag/scripts/control_rag.py search \
  --run-id "$RUN_ID" \
  --query "prohibited AI practices social scoring" \
  --artifact search/default-effective.json

# Drive MCP tool get_provision over Streamable HTTP
.agents/skills/verify-rag/scripts/control_rag.py provision \
  --run-id "$RUN_ID" \
  --section-type article \
  --number "Article 5" \
  --artifact provision/article-5.json

# Assert an expected MCP ToolError (non-error response fails the check)
.agents/skills/verify-rag/scripts/control_rag.py provision \
  --run-id "$RUN_ID" \
  --section-type recital \
  --number "7" \
  --document-version consolidated \
  --expect-error \
  --artifact provision/recital-consolidated-error.json

# Drive HTTP GET /api/provisions/{provision_id} (200 full document, 404 missing, 422 invalid;
# provision_id is an auto-increment PK—derive it from `provision` output after re-seeding)
.agents/skills/verify-rag/scripts/control_rag.py provision-http \
  --run-id "$RUN_ID" \
  --provision-id 312 \
  --expect-status 200 \
  --artifact provision/http-312.json

# Drive MCP tool classify_ai_risk over Streamable HTTP (with DB citation check)
.agents/skills/verify-rag/scripts/control_rag.py classify-risk \
  --run-id "$RUN_ID" \
  --use-case "An AI recruitment screening system that automatically filters and ranks job candidates for employment decisions" \
  --expect-category high_risk \
  --artifact risk/high-risk-recruitment.json

# Drive HTTP POST /api/chats (Vercel AI SDK v7 SSE stream + DB citation check)
.agents/skills/verify-rag/scripts/control_rag.py chat \
  --run-id "$RUN_ID" \
  --prompt "What AI practices are prohibited under Article 5?" \
  --require-citations \
  --include-raw-sse \
  --artifact chat/article-5-qa.json

# Read-only ParadeDB corpus inspection (second view for ingestion & citations)
.agents/skills/verify-rag/scripts/control_rag.py db-corpus \
  --run-id "$RUN_ID" \
  --artifact ingest/db-corpus.json
```

For corpus ingestion (`corpus-ingestion.md`), run the real CLI directly and pair its structured stdout/stderr transcript with `db-corpus`:

```bash
uv --directory backend run python -m ingest.ingest
```

## Evidence

All proof artifacts write to `~/.cache/rag-verify/artifacts/<run_id>/` via `--artifact <feature>/<step>.json`.

Proof standards:

- **Exercise the real user boundary:** Drive FastAPI over HTTP/SSE (`GET /health`, `GET /api/provisions/{provision_id}`, `POST /api/chats`), FastMCP over Streamable HTTP (`Client("http://127.0.0.1:<mcp_port>/mcp")`), and ingestion via `python -m ingest.ingest`. Never use `httpx.ASGITransport`, FastAPI `dependency_overrides`, `TestModel`, or in-memory `FastMCP` instances as verification proof.
- **Capture both request and resulting state:** Every `--artifact` JSON file records the exact input URL/tool arguments alongside status codes, headers (`x-request-id`, `content-type`), structured tool payloads or SSE stream summary, and error details.
- **Verify database side effects with a read-only second view:** `chat` and `classify-risk` cross-check every cited `provision_id` against ParadeDB's `provisions` and `acts` tables (`verified_db_citations`), and `corpus-ingestion` confirms stored `acts`, `provisions`, `chunks`, and `embedded_chunk_count` via `db-corpus`.
- **Cover non-happy paths:** Exercise invalid filters, cross-version `recital` errors, MCP-down `503` readiness, and out-of-scope chat refusals listed in [`features/`](features/).

## Cleanup

Tear down the verification run with:

```bash
.agents/skills/verify-rag/scripts/control_rag.py cleanup --run-id "$RUN_ID"
```

- Never run `pkill` or `killall` on `uvicorn` or `python`. `cleanup` inspects `ps -p <pid> -o command=` and only sends `SIGTERM` (falling back to `SIGKILL` after 5s) when the PID still matches `mcp_server.server` with `--port <mcp_port>` or `uvicorn` with `--port <api_port>`.
- `cleanup` deletes only `~/.cache/rag-verify/runs/<run_id>/` (`state.json`, `mcp.log`, `api.log`).
- Proof artifacts in `~/.cache/rag-verify/artifacts/<run_id>/` survive `cleanup` (`"artifacts_preserved": true` and `"artifact_files": [...]` in the cleanup JSON output). Always confirm the artifact files exist on disk after `cleanup`.

## Helpers

Executable CLI shipped with this skill:

- `.agents/skills/verify-rag/scripts/control_rag.py` (`--help` lists all subcommands; every subcommand prints machine-readable JSON on stdout and exits `0` on pass, `1` on check failure).

Subcommands:

- `launch --run-id <id>`
- `doctor --run-id <id> [--artifact <relpath>]`
- `health --run-id <id> [--expect-status <code|200>] [--artifact <relpath>]`
- `stop-mcp --run-id <id>`
- `start-mcp --run-id <id>`
- `restart-api --run-id <id>`
- `mcp-tools --run-id <id> [--artifact <relpath>]`
- `search --run-id <id> --query <q> [--document-version <v>] [--section-type <t>] [--chapter-number <c>] [--expect-error] [--artifact <relpath>]`
- `provision --run-id <id> --section-type <t> --number <n> [--document-version <v>] [--expect-error] [--artifact <relpath>]`
- `provision-http --run-id <id> --provision-id <id> [--expect-status <code|200>] [--artifact <relpath>]`
- `classify-risk --run-id <id> --use-case <text> [--expect-category <cat>] [--expect-error] [--artifact <relpath>]`
- `chat --run-id <id> --prompt <text> [--chat-id <id>] [--require-citations] [--expect-no-citations] [--include-raw-sse] [--artifact <relpath>]`
- `db-corpus [--run-id <id>] [--artifact <relpath>]`
- `cleanup --run-id <id>`
