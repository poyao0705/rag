# ADR-004: Standalone FastMCP Server over Streamable HTTP with Shared Data Modules

## Context and Problem Statement

The system must expose EU AI Act search and exact provision lookup through a custom Model Context Protocol (MCP) server with strictly typed schemas, and connect the Pydantic AI agent to it dynamically via an MCP client. FastAPI handles concurrent web chat requests and needs a clean process boundary without duplicating database models or breaking under concurrent callers.

How should we package, deploy, and connect the MCP server to the FastAPI application?

## Considered Options

- **Standalone FastMCP server over Streamable HTTP (`:8001/mcp`) sharing `core/` and `documents/` modules** — Run `api/mcp_server/server.py` as its own process (via `python -m mcp_server.server --host/--port/--path` or `fastmcp run -m mcp_server.server -t http -p 8001`, with bind defaults configurable via `MCP_HOST`/`MCP_PORT`/`MCP_PATH`) and connect FastAPI via `MCPToolset(settings.mcp_server_url)` entered once in FastAPI's `AsyncExitStack` lifespan.
- **Stdio MCP subprocess (`StdioTransport`)** — Spawn the MCP server as a child process over stdin/stdout from FastAPI.
- **In-process FastMCP (`MCPToolset(mcp)`)** — Run the FastMCP server in memory inside the FastAPI process.
- **Separate repository / duplicated package for the MCP server** — Copy SQLModel models, config, and retrieval queries into an independent Python project.

## Decision Outcome

Chosen option: **"Standalone FastMCP server over Streamable HTTP (`:8001/mcp`) sharing `core/` and `documents/` modules"**, because it provides a real MCP client/server runtime boundary safe for concurrent FastAPI requests while keeping one source of truth for database schemas and retrieval code.

### Rationale

- **Concurrency safety:** Unlike a shared `stdio` subprocess (which cannot cleanly multiplex concurrent callers), Streamable HTTP handles concurrent FastAPI requests cleanly.
- **Independent runtime, zero schema drift:** FastAPI never imports `documents.retrieval` at runtime (all live retrieval goes through MCP), while `mcp_server/server.py` reuses `core.db`, `core.embeddings`, `documents.models`, and `documents.retrieval` directly — and offline scripts (`ingest.py`, evals) can call the retrieval layer directly.
- **Shared pool, per-call session:** The MCP server lifespan (`server_lifespan`) initializes one `AsyncEngine` / `sessionmaker`, one `AsyncOpenAI` client, and a `CorpusCatalog` loaded from Postgres inside a typed `ServerState` dataclass, opening a fresh `AsyncSession` per tool call so parallel LLM tool calls are safe. FastAPI's lifespan holds only the `MCPToolset` (no direct DB or OpenAI clients), and `GET /health` probes `mcp_toolset.client.list_tools()` directly (returning `503` when MCP is unreachable).
- **Dynamic schema discovery & lazy catalog reload:** On startup, `server_lifespan` injects live `document_version` and `chapter_number` enums and chapter TOC descriptions into `search_ai_act` and `get_provision` tool schemas; FastAPI's `MCPToolset` discovers them dynamically at runtime. If the MCP server starts before `scripts.ingest` populates the database, `_ensure_catalog` lazily reloads the catalog under an `asyncio.Lock` and replaces the registered tools in place (`on_duplicate="replace"`), avoiding both startup failure and an MCP restart after ingestion.
- **Testability:** The same `FastMCP` instance can still be passed in-process (`MCPToolset(mcp)`) in `pytest` without binding ports.

### Consequences

- Good, because FastAPI, MCP Inspector, and external MCP clients can all connect to the same `http://127.0.0.1:8001/mcp` endpoint.
- Good, because entering `MCPToolset` once in `api/lifespan.py` reuses connections and caches tool schemas across chat requests.
- Good, because `get_provision` remains a direct SQL lookup on `provisions` joined with `acts` rather than being forced into the `Retriever` protocol.
- Bad, because local development requires running two processes (`fastapi dev` on `:8000` and `python -m mcp_server.server` / `fastmcp run` on `:8001`), and FastAPI startup fails fast if the MCP server is not yet listening.

### Revisit Triggers

Re-evaluate this design if:

- The MCP server needs independent release cycles, a different language runtime, or separate team ownership (extract into its own repository/package).
- Multi-user authentication or per-user authorization headers are required on MCP calls (switch to per-request headers/auth callbacks on `MCPToolset`).
