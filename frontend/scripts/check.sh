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

if [[ -x "./node_modules/.bin/vp" ]]; then
  VP=(./node_modules/.bin/vp)
elif command -v vp >/dev/null 2>&1; then
  VP=(vp)
else
  echo "error: vp not found (run vp install first)" >&2
  exit 1
fi

if [[ -x "./node_modules/.bin/ast-grep" ]]; then
  AST_GREP=(./node_modules/.bin/ast-grep)
elif command -v ast-grep >/dev/null 2>&1; then
  AST_GREP=(ast-grep)
else
  echo "error: ast-grep not found (run vp install first)" >&2
  exit 1
fi

if [[ -x "./node_modules/.bin/depcruise" ]]; then
  DEPCRUISE=(./node_modules/.bin/depcruise)
else
  echo "error: depcruise not found (run vp install first)" >&2
  exit 1
fi

"${VP[@]}" check
"${DEPCRUISE[@]}" src --config .dependency-cruiser.mjs
"${AST_GREP[@]}" scan -c rules/ast-grep-rules/.sgconfig.yaml src/

if [[ "$STATIC_ONLY" -eq 0 ]]; then
  "${AST_GREP[@]}" test -c rules/ast-grep-rules/.sgconfig.yaml --skip-snapshot-tests
  "${VP[@]}" test --run --passWithNoTests
  "${VP[@]}" build
fi
