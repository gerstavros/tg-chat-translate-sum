#!/usr/bin/env bash
# Build a Debian/Ubuntu .deb package from the PyInstaller binary.
#
# Usage: build_deb.sh <binary> <version> [output-dir]
set -euo pipefail

BIN=${1:?usage: build_deb.sh <binary> <version> [output-dir]}
VERSION=${2:?usage: build_deb.sh <binary> <version> [output-dir]}
OUT=${3:-dist/release}
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$(dirname "$0")/../.." && pwd)

if ! command -v dpkg-deb >/dev/null 2>&1; then
    echo "dpkg-deb is required" >&2
    exit 1
fi
if [ ! -f "$BIN" ]; then
    echo "binary not found: $BIN" >&2
    exit 1
fi

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
PKG="$WORK/pkg"
NAME=tg-translate-sum

mkdir -p "$PKG/DEBIAN" \
         "$PKG/usr/bin" \
         "$PKG/usr/share/applications" \
         "$PKG/usr/share/pixmaps" \
         "$PKG/usr/share/doc/$NAME"

install -Dm755 "$BIN" "$PKG/usr/bin/$NAME"
install -Dm644 "$HERE/tg-translate-sum.desktop" \
    "$PKG/usr/share/applications/$NAME.desktop"
install -Dm644 "$ROOT/package/src/tg_translate/assets/logo.png" \
    "$PKG/usr/share/pixmaps/$NAME.png"
install -Dm644 "$ROOT/LICENSE" "$PKG/usr/share/doc/$NAME/copyright"

SIZE=$(du -sk "$PKG" | cut -f1)
cat > "$PKG/DEBIAN/control" <<EOF
Package: $NAME
Version: $VERSION
Section: utils
Priority: optional
Architecture: amd64
Maintainer: gerstavros <contact@gerstavros.com>
Installed-Size: $SIZE
Depends: libc6, xdg-utils
Recommends: vlc
Description: Chat translator and summarizer for Telegram
 Translate and summarize Telegram chats, channels and groups using
 OpenAI-compatible providers. Video playback uses the installed VLC
 when available, otherwise the system default player.
EOF

mkdir -p "$OUT"
dpkg-deb --root-owner-group --build "$PKG" \
    "$OUT/${NAME}_${VERSION}_amd64.deb"
echo "Created $OUT/${NAME}_${VERSION}_amd64.deb"
