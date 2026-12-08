#!/usr/bin/env bash
# Build the web UI and deploy it to $OMP_MEMORY_WEB_DIR (default ~/.omp/memory/web)
# and into src/omp_memory/web/dist for local packaging/wheel builds.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEST="${OMP_MEMORY_WEB_DIR:-$HOME/.omp/memory/web}"

npm --prefix "$ROOT/web" run build
mkdir -p "$DEST"
# Same directory (OMP_MEMORY_WEB_DIR pointing at the checkout): build output
# is already in place; rm+cp would delete the source before copying it.
if [ "$(cd "$ROOT/web" && pwd)" != "$(cd "$DEST" && pwd)" ]; then
  rm -rf "$DEST/dist.new"
  cp -r "$ROOT/web/dist" "$DEST/dist.new"
  rm -rf "$DEST/dist"
  mv "$DEST/dist.new" "$DEST/dist"
fi
# Keep the packaged src/omp_memory/web/dist copy in sync so wheel builds and
# local `omp-memory overview` never serve a stale bundle.
PKG_WEB="$ROOT/src/omp_memory/web"
mkdir -p "$PKG_WEB"
rm -rf "$PKG_WEB/dist.new"
cp -r "$ROOT/web/dist" "$PKG_WEB/dist.new"
rm -rf "$PKG_WEB/dist"
mv "$PKG_WEB/dist.new" "$PKG_WEB/dist"
# Seed the graph cache: without it the first GET rebuilds from the store.
if [ ! -f "$DEST/data/graph.json" ] && [ -f "$ROOT/web/data/graph.json" ]; then
  mkdir -p "$DEST/data"
  cp "$ROOT/web/data/graph.json" "$DEST/data/graph.json"
fi
echo "[web-deploy] dist -> $DEST/dist (and $PKG_WEB/dist)"
