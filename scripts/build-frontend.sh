#!/bin/sh
set -eu

cd "$(dirname "$0")/../frontend"
if ! command -v npm >/dev/null 2>&1; then
  echo "构建 Plypath 前端需要 Node.js 20.19+ 或 22.12+，以及 npm。" >&2
  exit 1
fi
if [ ! -d node_modules ] || ! cmp -s package-lock.json node_modules/.plypath-lock; then
  npm ci --no-fund
  cp package-lock.json node_modules/.plypath-lock
fi
npm run build
