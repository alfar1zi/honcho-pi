#!/usr/bin/env bash
# recap-service.sh - session recap / auto-capture shim over the omp-memory CLI.
# Subcommand "auto-capture" delegates to omp_memory.watch --once (honouring
# --idle-minutes); anything else passes through to "omp-memory recap".
set -euo pipefail

SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SELF_DIR/.." && pwd)"
MEM_HOME="${OMP_MEMORY_HOME:-$HOME/.omp/memory}"

if [[ -n "${PYTHON:-}" ]]; then
  PY="$PYTHON"
elif [[ -x "$MEM_HOME/venv/bin/python3" ]]; then
  PY="$MEM_HOME/venv/bin/python3"
else
  PY="python3"
fi

if [[ -d "$ROOT_DIR/src/omp_memory" ]]; then
  export PYTHONPATH="$ROOT_DIR/src${PYTHONPATH:+:$PYTHONPATH}"
fi

if [[ "${1:-}" == "auto-capture" ]]; then
  shift
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --idle-minutes)
        if [[ $# -lt 2 ]]; then
          echo "error: --idle-minutes requires a value" >&2
          exit 2
        fi
        export OMP_MEMORY_IDLE_SECONDS=$(( $2 * 60 ))
        shift 2
        ;;
      --project)
        # Accepted for backward compatibility with older timer units.
        shift 2 || shift
        ;;
      *)
        shift
        ;;
    esac
  done
  exec "$PY" -m omp_memory.watch --once
fi

# recap passthrough
exec "$PY" -m omp_memory recap "$@"
