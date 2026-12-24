# ADR-009: Symmetric `backend/` + `frontend/` Polyglot Layout and Deterministic Frontend Guardrails

## Status

Accepted

## Context and Problem Statement

The EU AI Act Regulatory RAG stack exposes a FastAPI Vercel AI SDK v7 SSE endpoint (`POST /api/chats`) and needs a web frontend built with TanStack Start and Vite+ (sourced from `poyao0705/rag-ui` and `poyao0705/tanstack-start-template`). Leaving Python's `pyproject.toml`, `uv.lock`, `tach.toml`, `tests/`, and `rules/` at the repository root while nesting `frontend/` alongside them makes the repository root Python-centric and asymmetric.

How should we structure this polyglot monorepo so backend and frontend are symmetric peers, while integrating deterministic frontend guardrails without colliding with `uv` or git hooks?

## Decision Outcome

Adopt a language-neutral repository root with symmetric top-level `backend/` and `frontend/` directories:

1. **Symmetric Stack Roots:**
   - `backend/` owns the Python `uv` workspace (`pyproject.toml`, `uv.lock`, `.python-version`, `tach.toml`, `packages/`, `services/`, `jobs/`, `migrations/`, `tests/`, `rules/ast-grep-rules/`, `scripts/check.sh`, `AGENTS.md`).
   - `frontend/` owns the TanStack Start + Vite+ app (`package.json`, `pnpm-lock.yaml`, `pnpm-workspace.yaml`, `vite.config.ts`, `tsconfig.json`, `.dependency-cruiser.mjs`, `src/`, `rules/ast-grep-rules/`, `scripts/check.sh`, `AGENTS.md`).
   - Repository root holds only system-wide glue (`compose.yaml`, `.env.example`, `.env.testing`, `docs/`, `scripts/check.sh`, `.pre-commit-config.yaml`, `.github/workflows/ci.yaml`, `AGENTS.md`, `README.md`).
2. **Strict TypeScript + Boundary Parsing:** Enforce `noUncheckedIndexedAccess`, `exactOptionalPropertyTypes`, and `noImplicitOverride` in `frontend/tsconfig.json`, validate environment variables in `frontend/src/env.ts` (T3Env), and validate external RAG API / SSE payloads with Zod in `frontend/src/lib/api/`.
3. **Module Boundaries (`dependency-cruiser`):** Enforce acyclic, one-way layering (`src/routes` -> `src/features` -> `src/components` / `src/lib`) and block server-only or Node core imports from UI layers via `frontend/.dependency-cruiser.mjs`.
4. **AST Guardrails (`ast-grep` + rule tests):** Ban narrative/workaround comments and bare suppressions, direct `import.meta.env`/`process.env` reads outside `src/env.ts`, raw `useEffect` and timer patches outside `src/lib/hooks/` and `src/integrations/`, and raw `fetch`/`EventSource` outside `src/lib/api/` and `src/server/` via `frontend/rules/ast-grep-rules/`.
5. **Single Canonical QA Gate & Unified Pre-Commit:** Keep root `.pre-commit-config.yaml` as the single git hook (removing `prepare: vp config` and `.vite-hooks` from `frontend/`), delegate from root `./scripts/check.sh` to `./backend/scripts/check.sh` and `./frontend/scripts/check.sh` (supporting `--static-only`, `--backend-only`, and `--frontend-only`), and run parallel `backend` and `frontend` jobs in `.github/workflows/ci.yaml`.

## Consequences

- Good, because neither stack owns the repository root—both `backend/` and `frontend/` mirror each other with self-contained dependencies, boundary rules, AST rules, `scripts/check.sh`, and `AGENTS.md`.
- Good, because API/SSE schema changes and UI changes land atomically in one PR under one canonical `./scripts/check.sh` command.
- Good, because `backend` and `frontend` CI jobs run in parallel without installing each other's toolchains.
- Bad, because Python commands run via `uv --directory backend ...` (or from `backend/`), matching how frontend commands run from `frontend/`.
