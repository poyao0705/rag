#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

STATIC_ONLY=0
RUN_BACKEND=1
RUN_FRONTEND=1

while [[ $# -gt 0 ]]; do
  case "$1" in
    --static-only)
      STATIC_ONLY=1
      ;;
    --backend-only)
      RUN_FRONTEND=0
      ;;
    --frontend-only)
      RUN_BACKEND=0
      ;;
    *)
      echo "Usage: $0 [--static-only] [--backend-only | --frontend-only]" >&2
      exit 2
      ;;
  esac
  shift
done

if [[ "$RUN_BACKEND" -eq 0 && "$RUN_FRONTEND" -eq 0 ]]; then
  echo "Usage: $0 [--static-only] [--backend-only | --frontend-only]" >&2
  exit 2
fi

if [[ "$RUN_BACKEND" -eq 1 ]]; then
  if [[ "$STATIC_ONLY" -eq 1 ]]; then
    ./backend/scripts/check.sh --static-only
  else
    ./backend/scripts/check.sh
  fi
fi

if [[ "$RUN_FRONTEND" -eq 1 ]]; then
  if [[ "$STATIC_ONLY" -eq 1 ]]; then
    ./frontend/scripts/check.sh --static-only
  else
    ./frontend/scripts/check.sh
  fi
fi
