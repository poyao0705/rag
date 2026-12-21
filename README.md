# EU AI Act Regulatory RAG & Agent API

Hybrid BM25 + pgvector RAG and streaming citation-verified agent over the EU AI Act (`original` and `consolidated` EUR-Lex texts), built with ParadeDB, FastMCP, PydanticAI, and FastAPI.

## Quick Start

1. **Configure environment and start ParadeDB:**

   ```bash
   cp .env.example .env
   docker compose up -d
   ```

   Set `OPENAI_API_KEY` and matching `POSTGRES_*` credentials in `.env`.

2. **Install dependencies, run migrations, and ingest the EU AI Act:**

   ```bash
   uv --directory api sync
   uv --directory api run alembic upgrade head
   uv --directory api run python -m scripts.ingest
   ```

3. **Run the servers locally (two terminals):**

   ```bash
   uv --directory api run python -m mcp_server.server
   ```

   ```bash
   uv --directory api run fastapi dev
   ```

   - FastMCP Streamable HTTP endpoint: `http://127.0.0.1:8001/mcp`
   - FastAPI HTTP & SSE server: `http://127.0.0.1:8000` (`GET /health`, `POST /api/chats`)

## Verification & Guardrails

- **Canonical QA gate** (Ruff, format check, Mypy strict, Tach module boundaries, `ast-grep` rules & rule tests, and Pytest + Hypothesis):

  ```bash
  ./scripts/check.sh
  ```

- **Architecture decisions:** see [`docs/decisions/`](docs/decisions/).
