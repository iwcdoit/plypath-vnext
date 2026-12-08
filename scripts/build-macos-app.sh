#!/bin/bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [ "$(uname -s)" != "Darwin" ]; then
  echo "Plypath 桌面版需要在 macOS 上构建。" >&2
  exit 1
fi
if ! command -v uv >/dev/null 2>&1; then
  echo "请先安装 uv，再构建 Plypath 桌面版。" >&2
  exit 1
fi

"$ROOT/scripts/build-frontend.sh"

BUILD_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/plypath-app-build.XXXXXX")"
trap 'rm -rf "$BUILD_ROOT"' EXIT
APP="$BUILD_ROOT/Plypath.app"
RESOURCES="$APP/Contents/Resources"
mkdir -p "$APP/Contents/MacOS" "$RESOURCES" "$ROOT/dist"

uv run --with 'pyinstaller==6.22.3' pyinstaller \
  --noconfirm --clean --onedir --name plypath-backend \
  --paths "$ROOT" --add-data "$ROOT/plypath/web:plypath/web" \
  --hidden-import uvicorn.loops.auto --hidden-import uvicorn.loops.asyncio \
  --hidden-import uvicorn.protocols.http.auto --hidden-import uvicorn.protocols.http.h11_impl \
  --hidden-import uvicorn.protocols.websockets.auto --hidden-import uvicorn.protocols.websockets.wsproto_impl \
  --hidden-import uvicorn.lifespan.on \
  --distpath "$BUILD_ROOT/backend-dist" --workpath "$BUILD_ROOT/backend-work" \
  --specpath "$BUILD_ROOT" "$ROOT/desktop/backend.py"

/usr/bin/ditto "$BUILD_ROOT/backend-dist/plypath-backend" "$RESOURCES/backend"
/usr/bin/swiftc -O -target "$(uname -m)-apple-macosx13.0" \
  "$ROOT/desktop/Plypath.swift" -o "$APP/Contents/MacOS/Plypath"
/usr/bin/swiftc -O -target "$(uname -m)-apple-macosx13.0" \
  -parse-as-library "$ROOT/desktop/MediaPreview.swift" -o "$RESOURCES/plypath-media"
/usr/bin/swift "$ROOT/desktop/icon.swift" "$BUILD_ROOT/icon.png"
ICONSET="$BUILD_ROOT/AppIcon.iconset"
mkdir -p "$ICONSET"
for size in 16 32 128 256 512; do
  /usr/bin/sips -z "$size" "$size" "$BUILD_ROOT/icon.png" --out "$ICONSET/icon_${size}x${size}.png" >/dev/null
  double=$((size * 2))
  /usr/bin/sips -z "$double" "$double" "$BUILD_ROOT/icon.png" --out "$ICONSET/icon_${size}x${size}@2x.png" >/dev/null
done
/usr/bin/iconutil -c icns "$ICONSET" -o "$RESOURCES/AppIcon.icns"
/usr/bin/ditto "$ROOT/desktop/Info.plist" "$APP/Contents/Info.plist"
/usr/bin/plutil -lint "$APP/Contents/Info.plist"
/usr/bin/codesign --force --deep --sign - "$APP"
/usr/bin/codesign --verify --deep --strict "$APP"

DESTINATION="$ROOT/dist/Plypath.app"
if [ -e "$DESTINATION" ]; then
  EXISTING_ID=$(/usr/libexec/PlistBuddy -c 'Print CFBundleIdentifier' "$DESTINATION/Contents/Info.plist" 2>/dev/null || true)
  if [ "$EXISTING_ID" != "local.plypath.desktop" ]; then
    echo "已有同名文件，请先移动它：$DESTINATION" >&2
    exit 1
  fi
  mv "$DESTINATION" "$BUILD_ROOT/previous.app"
fi
mv "$APP" "$DESTINATION"
echo "已构建 $DESTINATION"
