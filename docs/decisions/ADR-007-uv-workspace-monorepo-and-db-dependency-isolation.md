# ADR-007: `uv` Workspace Monorepo with `rag-core[db]` Dependency Isolation and `tach` Boundaries

## Context and Problem Statement

Initially, the FastAPI web service, standalone FastMCP server, ingestion scripts, Alembic migrations, and shared data modules all lived inside a single `api/` Python package with one `pyproject.toml`. As a result, `web-api` installed ingestion and migration dependencies (`alembic`, `beautifulsoup4`, `langchain-text-splitters`) it never uses at runtime, and nothing structurally prevented `web-api` from importing hybrid retrieval or embedding modules that belong behind the MCP boundary (ADR-004).

How should we package the services, shared library, and ingestion job so each runtime only installs what it needs while preserving a single source of truth for schemas and config?

## Considered Options

- **Single `backend/` `uv` workspace (`packages/rag-core`, `services/web-api`, `services/mcp-server`, `jobs/ingest`) + `rag-core[db]` optional extra + `tach` boundary enforcement** — Split runtime units into workspace members sharing one `backend/uv.lock`; keep pure Pydantic schemas, config, and logging in base `rag-core`, gate DB/ParadeDB/embedding dependencies behind `rag-core[db]`, and enforce allowed module imports in `backend/tach.toml`.
- **Keep the flat `api/` single-package layout** — Maintain one `pyproject.toml` where every runtime installs all DB, ingestion, and web dependencies.
- **Separate Git repositories / independently published packages** — Extract `rag-core`, `web-api`, `mcp-server`, and `ingest` into separate repos with versioned releases.
- **Two separate shared workspace packages (`rag-core` + `rag-db`)** — Split shared code into two packages instead of using a single `rag-core` package with an optional `[db]` extra.

## Decision Outcome

Chosen option: **"Single `backend/` `uv` workspace (`packages/rag-core`, `services/web-api`, `services/mcp-server`, `jobs/ingest`) + `rag-core[db]` optional extra + `tach` boundary enforcement"**, because it isolates runtime dependencies and enforces architectural boundaries without adding multi-repo release overhead or proliferating micro-packages.

### Rationale

- **Scoped DB access for `web-api`:** `services/web-api` depends on `rag-core[db]` for direct CRUD/provision reads (`GET /api/provisions/{provision_id}` and future chat history persistence) while `backend/tach.toml` forbids `web_api` from importing `rag_core.documents.retrieval` or `rag_core.embeddings`, keeping hybrid search and embedding logic isolated in `mcp-server`.
- **Single lockfile, atomic refactors:** Sharing one `backend/uv.lock` lets cross-cutting schema changes (`Citation`, `Settings`) land in one PR and stay verified by a single `./scripts/check.sh` and CI pipeline.
- **Enforced architectural boundary:** `backend/tach.toml` statically forbids `web_api` from importing `rag_core.embeddings` or `rag_core.documents.retrieval`, preserving the ADR-004 retrieval boundary as a build-time invariant.
- **Simpler than two shared packages:** Using `rag-core[db]` keeps shared config, schemas, models, and retrieval discoverable under one `rag_core` namespace, letting pure-schema consumers depend on base `rag-core` while DB-backed services (`web-api`, `mcp-server`, `ingest`) opt into `rag-core[db]` under `tach`-enforced submodule boundaries.

### Consequences

- Good, because `web-api` can perform direct primary-key/CRUD queries (such as fetching full provisions for citation drawers or persisting chat history) without adding extra MCP round trips, while hybrid retrieval and embeddings remain isolated in `mcp-server`.
- Good, because `mcp-server`, `web-api`, and `ingest` have explicit, minimal dependency graphs (`pyproject.toml` per unit) while sharing one lockfile.
- Good, because `tach check` prevents accidental coupling back into `web-api`.
- Bad, because `rag-core[db]` bundles ORM/driver dependencies alongside `pgvector`/`sqlalchemy-paradedb`—`web-api` still installs those DB extras even though `tach` forbids importing retrieval modules, and any future non-DB consumer of base `rag-core` relies on `tach` discipline to avoid runtime `ModuleNotFoundError`.
- Bad, because dev commands and CI must target the `backend/` workspace rather than a single flat `api/` directory (ADR-009).

### Revisit Triggers

Re-evaluate this design if:

- Services require independent release lifecycles, different Python versions, or separate team ownership (extract into separate repositories or independently versioned packages).
- `rag-core`'s optional `[db]` split becomes error-prone for external consumers (split into separate `rag-schemas` and `rag-db` packages).
