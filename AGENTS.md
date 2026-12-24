# Working Rules

- Name core data shapes and boundary schemas before writing logic; make illegal states unrepresentable at validation boundaries.
- Subtract dead code and one-caller wrappers before adding new layers.
- Never silence linter, compiler, or diagnostic errors (`noqa`, `type: ignore`, `oxlint-disable`, `@ts-ignore`, `@ts-expect-error`, `pi-lens-ignore`, `lens_diagnostic_mark`) without explicit user approval and an inline `-- reason`.
- If a fix fails the same gate twice, stop patching symptoms and test the underlying premise first.
- Before finishing any task, run `./scripts/check.sh` (and if your harness provides LSP/diagnostic tools such as `lens_diagnostics`, confirm zero errors).

## Stack-Specific Guides

- **Backend (Python / `uv` workspace):** [backend/AGENTS.md](backend/AGENTS.md) (`ruff`, `mypy`, `tach`, `ast-grep`, `pytest`)
- **Frontend (TanStack Start / Vite+):** [frontend/AGENTS.md](frontend/AGENTS.md) (`vp check`, `depcruise`, `ast-grep`, `vp test`, `vp build`)
