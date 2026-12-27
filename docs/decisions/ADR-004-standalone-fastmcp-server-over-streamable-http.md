# ADR-004: Standalone FastMCP Server over Streamable HTTP with TTL-Cached Tool Discovery

## Context and Problem Statement

The system must expose EU AI Act hybrid search and exact provision lookup through a custom Model Context Protocol (MCP) server with strictly typed schemas, and connect the Pydantic AI agent to it dynamically via an MCP client. FastAPI handles concurrent web chat requests and needs a clean process boundary without duplicating database models, breaking under concurrent callers, or serving permanently stale tool contracts after MCP server updates.

How should we deploy, connect, and refresh tool contracts between the MCP server and the FastAPI application?

## Considered Options

- **Standalone FastMCP server over Streamable HTTP (`:8001/mcp`) + server-driven TTL tool caching (`FastMCPClient(cache=True)`)** — Run `services/mcp-server` as an independent HTTP process sharing `rag_core[db]`, enter a single `MCPToolset` in FastAPI's lifespan with `cache_tools=False`, and delegate tool-list caching to FastMCP's MCP `2026-07-28` response cache (`cache_ttl`).
- **Stdio MCP subprocess (`StdioTransport`)** — Spawn the MCP server as a child process over stdin/stdout from FastAPI.
- **In-process FastMCP (`MCPToolset(mcp)`)** — Run the FastMCP server in memory inside the FastAPI process.
- **Push-only `subscriptions/listen` stream for tool refresh** — Hold a persistent server-to-client subscription stream from every FastAPI worker to push tool changes in real time.

## Decision Outcome

Chosen option: **"Standalone FastMCP server over Streamable HTTP (`:8001/mcp`) + server-driven TTL tool caching (`FastMCPClient(cache=True)`)"**, because it provides a concurrency-safe runtime boundary with zero schema drift while refreshing MCP tool contracts automatically across MCP server redeploys without long-lived push streams.

### Rationale

- **Concurrency-safe process boundary:** Streamable HTTP multiplexes concurrent FastAPI chat requests cleanly (unlike a shared `stdio` subprocess), while keeping hybrid retrieval and embeddings isolated inside `services/mcp-server` (ADR-007).
- **Shared pool, per-call session:** The MCP server initializes one DB pool, OpenAI embedder client, decision model client, and live `CorpusCatalog` on startup and opens a fresh `AsyncSession` per tool call so parallel LLM tool calls are safe. FastAPI manages its own DB pool (for direct CRUD reads such as `GET /api/provisions/{provision_id}`), agent OpenAI client, and MCP client in lifespan, probing both `list_tools(cache_mode="bypass")` and `SELECT 1` in `GET /health`.
- **Upstream vs. recoverable MCP error boundary:** `mcp-server` runs `UpstreamErrorMiddleware` to translate upstream API failures (`ModelAPIError`, `APIError`) into JSON-RPC `MCPError(INTERNAL_ERROR)` instead of standard tool errors, while `web-api` configures `MCPToolset(..., tool_error_behavior="error")` and selectively converts `ToolError` into `ModelRetry` in `process_mcp_tool_call`. LLM-correctable tool errors retry inside the agent loop, while upstream infrastructure failures abort the run immediately rather than burning retries or producing ungrounded fallbacks.
- **Bounded tool-contract freshness without push-stream fragility:** `MCPToolset`'s default `cache_tools=True` cache never expires while held open in FastAPI's lifespan (and `MCPToolset` does not subscribe to `subscriptions/listen`). Delegating caching to FastMCP's SEP-2549 response cache (`FastMCP(..., cache_ttl=...)` + `FastMCPClient(..., cache=True)` + `MCPToolset(..., cache_tools=False)`) keeps `tools/list` in RAM within the TTL window, picks up updated schemas/descriptions automatically after MCP server redeploys, and avoids proxy/load-balancer timeouts and multi-replica fanout issues inherent to persistent `subscriptions/listen` streams.
- **Startup catalog binding:** On startup, the MCP server injects live `document_version` and `chapter_number` enums and chapter TOC descriptions from Postgres into tool schemas, failing fast if the corpus has not been ingested yet.
- **Testability:** The same `FastMCP` instance can still be passed in-process to `create_mcp_toolset` in tests without binding network ports.

### Consequences

- Good, because FastAPI, MCP Inspector, and external MCP clients all connect to the same Streamable HTTP endpoint.
- Good, because FastAPI reuses HTTP connections across requests while bounding tool-contract staleness to `MCP_TOOLS_CACHE_TTL` across MCP server redeploys (no FastAPI restart required).
- Good, because `get_provision` remains a direct SQL lookup on `provisions` joined with `acts` rather than being forced through the `Retriever` protocol.
- Bad, because local development requires running two processes (`web-api` on `:8000` and `mcp-server` on `:8001`), and FastAPI startup fails fast if the MCP server is unreachable.
- Bad, because warm corpus updates (adding new versions/chapters after the MCP server already loaded a non-empty catalog) still require restarting `mcp-server` unless server-side catalog TTL refresh is added.

### Revisit Triggers

Re-evaluate this design if:

- Multi-user authentication or per-user authorization headers are required on MCP calls (switch away from a pre-built `FastMCPClient` to per-run `MCPToolset` auth/headers callbacks with a custom caching wrapper).
- Corpus ingestion must update tool enums live on already-populated MCP servers without restarting `mcp-server` (add a server-side catalog TTL refresh middleware).
- MCP server deployments need strict intra-run tool-schema freezing across rolling deploys (wrap `MCPToolset` in a per-run snapshot `WrapperToolset`).
