#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ ! -f plypath/web/workbench/index.html ]; then
  ./scripts/build-frontend.sh
fi
if command -v uv >/dev/null 2>&1; then
  exec uv run plypath serve "$@"
fi
exec python3 -m plypath serve "$@"
