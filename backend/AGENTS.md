# Backend Working Rules (`uv` Workspace)

- Name core data shapes and types (Pydantic / SQLModel) before writing logic; make illegal states unrepresentable at validation boundaries (`rag_core.config`, schemas, models).
- Subtract dead code and one-caller wrappers before adding new layers.
- Never silence linter, compiler, or diagnostic errors (`noqa`, `type: ignore`, `pi-lens-ignore`, `lens_diagnostic_mark`) without explicit user approval and an inline `-- reason`.
- If a fix fails the same gate twice, stop patching symptoms and test the underlying premise first.
- Before finishing any task, run `./scripts/check.sh` from `backend/` (or `./scripts/check.sh` at the repo root) and confirm zero errors.

## Rule Enforcement Map

| Rule                                                              | Enforced By                                                                          |
| ----------------------------------------------------------------- | ------------------------------------------------------------------------------------ |
| Formatting, lint, banned APIs (`Any`, `cast`, raw `sleep`)        | `ruff` ([pyproject.toml](pyproject.toml))                                            |
| Strict static typing                                              | `mypy --strict` ([pyproject.toml](pyproject.toml))                                   |
| Workspace module boundaries & no circular imports                 | `tach` ([tach.toml](tach.toml))                                                      |
| No narrative comments, direct env reads, or `asyncio.run` in apps | `ast-grep` ([rules/ast-grep-rules/.sgconfig.yaml](rules/ast-grep-rules/.sgconfig.yaml)) |
| Full static + rule tests + Pytest + Hypothesis                    | [scripts/check.sh](scripts/check.sh) & [ci.yaml](../.github/workflows/ci.yaml)       |
