# EU AI Act Regulatory RAG & Agent API

Hybrid BM25 + pgvector RAG and streaming citation-verified agent over the EU AI Act (`original` and `consolidated` EUR-Lex texts), built with ParadeDB, FastMCP, PydanticAI, and FastAPI in a `uv` workspace.

## Workspace Layout

- [`packages/rag-core`](packages/rag-core): shared config, logging, schemas (`rag-core`), and DB/retrieval layer (`rag-core[db]`).
- [`services/web-api`](services/web-api): FastAPI + PydanticAI agent (depends on `rag-core` only—no ParadeDB/SQLAlchemy dependencies).
- [`services/mcp-server`](services/mcp-server): standalone FastMCP server over Streamable HTTP (depends on `rag-core[db]`).
- [`jobs/ingest`](jobs/ingest): EUR-Lex corpus ingestion job (depends on `rag-core[db]`).
- [`migrations`](migrations): Alembic database migrations (depends on `rag-core[db]`).

## Quick Start

1. **Configure environment and start ParadeDB:**

   ```bash
   cp .env.example .env
   docker compose up -d
   ```

   Set `OPENAI_API_KEY` and matching `POSTGRES_*` credentials in `.env`.

2. **Install dependencies, run migrations, and ingest the EU AI Act:**

   ```bash
   uv sync
   uv --directory migrations run alembic upgrade head
   uv run python -m ingest.ingest
   ```

3. **Run the servers locally (two terminals):**

   ```bash
   uv run python -m mcp_server.server
   ```

   ```bash
   uv run uvicorn web_api.main:app --reload
   ```

   - FastMCP Streamable HTTP endpoint: `http://127.0.0.1:8001/mcp`
   - FastAPI HTTP & SSE server: `http://127.0.0.1:8000` (`GET /health`, `POST /api/chats`)

4. **Per-service production installs (e.g. separate Docker images):**

   ```bash
   uv sync --frozen --no-dev --package web-api
   uv sync --frozen --no-dev --package mcp-server
   uv sync --frozen --no-dev --package ingest
   uv sync --frozen --no-dev --package migrations
   ```

## Verification & Guardrails

- **Canonical QA gate** (Ruff, format check, Mypy strict, Tach module boundaries, `ast-grep` rules & rule tests, and Pytest + Hypothesis):

  ```bash
  ./scripts/check.sh
  ```

- **Architecture decisions:** see [`docs/decisions/`](docs/decisions/).
