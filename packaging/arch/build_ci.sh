#!/usr/bin/env bash
# Build the Arch package in CI from the Linux artifact (no network needed).
# Usage: build_ci.sh <binary> <version> <output-dir>
set -euo pipefail

BIN=${1:?usage: build_ci.sh <binary> <version> <output-dir>}
VERSION=${2:?usage: build_ci.sh <binary> <version> <output-dir>}
OUT=${3:?usage: build_ci.sh <binary> <version> <output-dir>}
HERE=$(cd "$(dirname "$0")" && pwd)

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
cp "$HERE/PKGBUILD.ci" "$HERE/tg-translate-sum.desktop" \
   "$HERE/tg-translate-sum.png" "$HERE/LICENSE" "$WORK/"
cp "$BIN" "$WORK/tg-translate-sum"
sed -i "s/@VERSION@/$VERSION/" "$WORK/PKGBUILD.ci"
mv "$WORK/PKGBUILD.ci" "$WORK/PKGBUILD"

(
    cd "$WORK"
    makepkg --noconfirm --nodeps
)
mkdir -p "$OUT"
shopt -s nullglob
for pkg in "$WORK"/tg-translate-sum-bin-"$VERSION"-*.pkg.tar.zst; do
    case "$pkg" in
        *-debug-*) continue ;;
    esac
    cp "$pkg" "$OUT/"
done
echo "Created $(ls "$OUT"/tg-translate-sum-bin-"$VERSION"-*.pkg.tar.zst | tail -1)"
