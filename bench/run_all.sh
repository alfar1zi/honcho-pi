#!/usr/bin/env bash
# Run the bench harness under every available interpreter, one JSON per version.
# Missing interpreters are recorded, not fatal: the point is a per-version table.
set -uo pipefail

BENCH_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="$BENCH_DIR/out"
mkdir -p "$OUT_DIR" "$BENCH_DIR/db"

# Each run gets its own fresh DB so leftover state cannot leak between runs.
status=0
for ver in 3.10 3.11 3.12 3.13; do
    name="python$ver"
    json="$OUT_DIR/run_$ver.json"
    log="$OUT_DIR/run_$ver.err"
    db_file="$BENCH_DIR/db/bench_$ver.db"
    if ! command -v "$name" >/dev/null 2>&1; then
        printf '%-10s TIDAK ADA\n' "$name" >&2
        continue
    fi
    rm -f "$db_file" "${db_file}-wal" "${db_file}-shm"
    OMP_MEMORY_DB="$db_file" \
        "$name" "$BENCH_DIR/harness.py" > "$json" 2> "$log"
    rc=$?
    if [ $rc -ne 0 ]; then
        printf '%-10s FAIL rc=%d (see %s)\n' "$name" "$rc" "$log" >&2
        status=1
        continue
    fi
    printf '%-10s ok -> %s\n' "$name" "$(basename "$json")" >&2
done

exit $status
