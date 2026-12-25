# EU AI Act Regulatory RAG & Agent Stack

Hybrid BM25 + pgvector RAG, streaming citation-verified agent, and TanStack Start web UI over the EU AI Act (`original` and `consolidated` EUR-Lex texts), built with ParadeDB, FastMCP, PydanticAI, FastAPI, and Vite+.

## Workspace Layout

- [`backend/`](backend): Python `uv` workspace
  - [`backend/packages/rag-core`](backend/packages/rag-core): shared config, logging, schemas (`rag-core`), and DB/retrieval layer (`rag-core[db]`).
  - [`backend/services/web-api`](backend/services/web-api): FastAPI + PydanticAI agent (uses `rag-core[db]` for direct provision reads and DB health checks, while keeping retrieval/embeddings isolated in `mcp-server`).
  - [`backend/services/mcp-server`](backend/services/mcp-server): standalone FastMCP server over Streamable HTTP (depends on `rag-core[db]`).
  - [`backend/jobs/ingest`](backend/jobs/ingest): EUR-Lex corpus ingestion job (depends on `rag-core[db]`).
  - [`backend/migrations`](backend/migrations): Alembic database migrations (depends on `rag-core[db]`).
- [`frontend/`](frontend): TanStack Start + Vite+ web frontend (Tailwind CSS v4, Shadcn, TanStack Query, T3Env, and deterministic guardrails).
- [`docs/`](docs): System requirements and architecture decision records.

## Quick Start

1. **Configure environment and start ParadeDB:**

   ```bash
   cp .env.example .env
   docker compose up -d
   ```

   Set `OPENAI_API_KEY` and matching `POSTGRES_*` credentials in `.env`.

2. **Install backend dependencies, run migrations, and ingest the EU AI Act:**

   ```bash
   uv --directory backend sync
   uv --directory backend/migrations run alembic upgrade head
   uv --directory backend run python -m ingest.ingest
   ```

3. **Run the servers locally (three terminals):**

   ```bash
   uv --directory backend run python -m mcp_server.server
   ```

   ```bash
   uv --directory backend run uvicorn web_api.main:app --reload
   ```

   ```bash
   cd frontend && vp install && vp run dev
   ```

   - FastMCP Streamable HTTP endpoint: `http://127.0.0.1:8001/mcp`
   - FastAPI HTTP & SSE server: `http://127.0.0.1:8000` (`GET /health`, `POST /api/chats`, `GET /api/provisions/{provision_id}`)
   - Frontend dev server: `http://127.0.0.1:3000`

4. **Per-service backend production installs (e.g. separate Docker images):**

   ```bash
   uv --directory backend sync --frozen --no-dev --package web-api
   uv --directory backend sync --frozen --no-dev --package mcp-server
   uv --directory backend sync --frozen --no-dev --package ingest
   uv --directory backend sync --frozen --no-dev --package migrations
   ```

## Verification & Guardrails

- **Canonical QA gate** (Backend: Ruff, format check, Mypy strict, Tach, `ast-grep`, Pytest + Hypothesis; Frontend: `vp check`, `dependency-cruiser`, TS/TSX `ast-grep`, Vitest, production build):

  ```bash
  ./scripts/check.sh
  ```

  Run a single stack or static-only checks with `./scripts/check.sh [--static-only] [--backend-only | --frontend-only]`.

- **Architecture decisions:** see [`docs/decisions/`](docs/decisions/).
