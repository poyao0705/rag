#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_ROOT="$(cd "$ROOT_DIR/.." && pwd)"
cd "$ROOT_DIR"

STATIC_ONLY=0
if [[ "${1:-}" == "--static-only" ]]; then
  STATIC_ONLY=1
elif [[ $# -gt 0 ]]; then
  echo "Usage: $0 [--static-only]" >&2
  exit 2
fi

uv run ruff check .
uv run ruff format --check .
uv run mypy packages services jobs migrations tests
uv run tach check

if command -v ast-grep >/dev/null 2>&1; then
  AST_GREP=(ast-grep)
elif [[ -x "$REPO_ROOT/frontend/node_modules/.bin/ast-grep" ]]; then
  AST_GREP=("$REPO_ROOT/frontend/node_modules/.bin/ast-grep")
else
  AST_GREP=(uvx --from ast-grep-cli ast-grep)
fi

"${AST_GREP[@]}" scan -r rules/ast-grep-rules/rules/poteto-python.yaml packages/ services/ jobs/ migrations/ tests/

if [[ "$STATIC_ONLY" -eq 0 ]]; then
  "${AST_GREP[@]}" test -c rules/ast-grep-rules/.sgconfig.yaml --skip-snapshot-tests
  uv run pytest
fi
