<!--VITE PLUS START-->

# Using Vite+, the Unified Toolchain for the Web

This project is using Vite+, a unified toolchain built on top of Vite, Rolldown, Vitest, tsdown, Oxlint, Oxfmt, and Vite Task. Vite+ wraps runtime management, package management, and frontend tooling in a single global CLI called `vp`. Vite+ is distinct from Vite, and it invokes Vite through `vp dev` and `vp build`. Run `vp help` to print a list of commands and `vp <command> --help` for information about a specific command.

Docs are local at `node_modules/vite-plus/docs` or online at https://viteplus.dev/guide/.

## Built-in Commands vs Scripts

`vp <name>` runs a built-in command. `vp run <name>` runs a `package.json` script or a `vite.config.ts` task. Scripts cannot overwrite built-ins, so `vp dev` and `vp run dev` may do different things. Check `package.json` and `vite.config.ts` first, and run `vp run <name>` when the project defines a script or task with that name.

## Running Scripts

Run TypeScript and JavaScript files with `vpx <file>`, for example `vpx ./scripts/seed.ts --dry-run`. It handles enums, decorators, JSX, and tsconfig `paths`, so do not add `tsx` or `ts-node` to run scripts. `vpx --watch <file>` reruns the file when a file it uses changes, in place of `tsx watch`. `vp node <file>` runs plain Node.js.

## Tool Versions

Run `vp toolchain` to show versions and relationships in the active Vite+
release. Add a tool name to select part of the graph. For example, run
`vp toolchain vite`. Use `--global` to ignore the local `vite-plus` package. Use
`vp why <package>` to show the package-manager dependency graph.

## Review Checklist

- [ ] Run `vp install` after pulling remote changes and before getting started.
- [ ] Run `vp check` and `vp test` to format, lint, type check and test changes.
- [ ] Check if there are `vite.config.ts` tasks or `package.json` scripts necessary for validation, run via `vp run <script>`.
- [ ] If setup, runtime, or package-manager behavior looks wrong, run `vp env doctor` and include its output when asking for help.

<!--VITE PLUS END-->

# Working Rules

- Name core data shapes and Zod boundary schemas before writing UI logic; make illegal states unrepresentable at API and env boundaries (`src/lib/api/`, `src/env.ts`).
- Subtract dead code and one-caller wrappers before adding new layers.
- Never silence linter, compiler, or diagnostic errors (`oxlint-disable`, `@ts-ignore`, `@ts-expect-error`) without explicit user approval and an inline `-- reason`.
- If a fix fails the same gate twice, stop patching symptoms and test the underlying premise first.
- Before finishing any task, run `./scripts/check.sh` from `frontend/` (or `./scripts/check.sh` at the repo root) and confirm zero errors.
- Add Shadcn UI components via `pnpm dlx shadcn@latest add <component>` from `frontend/`.

## Rule Enforcement Map

| Rule                                                                                          | Enforced By                                                                    |
| --------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------ |
| Formatting, lint, type-aware checks, TypeScript strictness                                    | `vp check` ([vite.config.ts](vite.config.ts), [tsconfig.json](tsconfig.json))  |
| Layer boundaries & no circular imports                                                        | `depcruise` ([.dependency-cruiser.mjs](.dependency-cruiser.mjs))               |
| No narrative comments, direct env reads, raw `useEffect`, ad-hoc timers, or raw `fetch` in UI | `ast-grep` ([rules/ast-grep-rules/](rules/ast-grep-rules/.sgconfig.yaml))      |
| Full static + rule tests + unit tests + production build                                      | [scripts/check.sh](scripts/check.sh) & [ci.yaml](../.github/workflows/ci.yaml) |
