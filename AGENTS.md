# Working Rules

- Name core data shapes and types before writing logic.
- Subtract dead code and one-caller wrappers before adding new layers.
- Respect module boundaries in `api/tach.toml`; register any new top-level module under `api/` there.
- Never silence diagnostics with `# noqa`, `# type: ignore`, `# pi-lens-ignore`, or `lens_diagnostic_mark` without explicit user approval.
- If a fix fails the same gate twice, stop patching symptoms and re-examine the underlying premise.
- Before finishing any task, confirm `lens_diagnostics` has zero blockers and run:
  `uv --directory api run ruff check . && uv --directory api run mypy . && uv --directory api run tach check && uv --directory api run pytest`
