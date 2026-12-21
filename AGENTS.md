# Working Rules

- Name core data shapes and types before writing logic; make illegal states unrepresentable at validation boundaries.
- Subtract dead code and one-caller wrappers before adding new layers.
- Never silence linter/diagnostic errors (e.g., `noqa`, `type: ignore`, `pi-lens-ignore`, or `lens_diagnostic_mark`) without explicit user approval.
- If a fix fails the same gate twice, stop patching symptoms and test the underlying premise first.
- Before finishing any task, run `./scripts/check.sh` (and if your harness provides LSP/diagnostic tools such as `lens_diagnostics`, confirm zero errors).
