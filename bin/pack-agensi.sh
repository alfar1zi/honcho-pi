#!/bin/sh
# Build the Agensi skill archive: SKILL.md at the zip root, references beside it.
# Python's zipfile rather than the zip binary, so the output is the same on any
# machine and no extra package is needed.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${1:-$ROOT/dist/agensi-local-agent-memory.zip}"
mkdir -p "$(dirname "$OUT")"
rm -f "$OUT"
exec python3 - "$ROOT/agensi" "$OUT" <<'PY'
import pathlib, sys, zipfile
src = pathlib.Path(sys.argv[1])
out = pathlib.Path(sys.argv[2])
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for path in sorted(src.rglob("*")):
        if path.is_file():
            z.write(path, path.relative_to(src).as_posix())
print(f"wrote {out}")
PY
