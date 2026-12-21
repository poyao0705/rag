#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

STATIC_ONLY=0
if [[ "${1:-}" == "--static-only" ]]; then
  STATIC_ONLY=1
elif [[ $# -gt 0 ]]; then
  echo "Usage: $0 [--static-only]" >&2
  exit 2
fi

uv --directory api run ruff check .
uv --directory api run ruff format --check .
uv --directory api run mypy .
uv --directory api run tach check

if command -v ast-grep >/dev/null 2>&1; then
  AST_GREP=(ast-grep)
else
  AST_GREP=(uvx --from ast-grep-cli ast-grep)
fi

"${AST_GREP[@]}" scan -r rules/ast-grep-rules/rules/poteto-python.yaml api/

if [[ "$STATIC_ONLY" -eq 0 ]]; then
  "${AST_GREP[@]}" test -c rules/ast-grep-rules/.sgconfig.yaml --skip-snapshot-tests
  uv --directory api run pytest
fi
