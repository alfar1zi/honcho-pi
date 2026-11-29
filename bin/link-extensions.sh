#!/bin/sh
# Link this repo's omp extensions into the profile the host loads them from.
#
# Why symlinks: omp discovers extensions in <profile>/agent/extensions, and it
# follows symlinks there (verified: it loads the target and reports the repo
# path). Keeping the real files in the repo means one source of truth and no
# copy to drift; a rebuilt profile only needs this script re-run.
#
# OMP_EXT_DIR overrides the destination so the script is testable.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DEST="${OMP_EXT_DIR:-$HOME/.omp/profiles/${OMP_PROFILE:-max}/agent/extensions}"
FORCE="${1:-}"

mkdir -p "$DEST"
status=0
for src in "$ROOT"/extensions/*.ts; do
    [ -f "$src" ] || continue
    name="$(basename "$src")"
    target="$DEST/$name"
    if [ -L "$target" ]; then
        current="$(readlink "$target")"
        if [ "$current" = "$src" ]; then
            printf 'ok       %s\n' "$name"
            continue
        fi
        ln -sfn "$src" "$target"
        printf 'relinked %s -> %s\n' "$name" "$src"
        continue
    fi
    if [ -e "$target" ]; then
        if [ "$FORCE" = "--force" ]; then
            cp -a "$target" "$target.bak.$(date +%Y%m%dT%H%M%S)"
            ln -sfn "$src" "$target"
            printf 'replaced %s (real file backed up)\n' "$name"
        else
            printf 'REFUSED  %s exists as a real file; pass --force to replace\n' "$name" >&2
            status=1
        fi
        continue
    fi
    ln -sfn "$src" "$target"
    printf 'linked   %s -> %s\n' "$name" "$src"
done
exit "$status"
