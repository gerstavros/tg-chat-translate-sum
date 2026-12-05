#!/usr/bin/env bash
# Build a Fedora/RHEL/openSUSE .rpm package from the PyInstaller binary.
#
# Usage: build_rpm.sh <binary> <version> [output-dir]
set -euo pipefail

BIN=${1:?usage: build_rpm.sh <binary> <version> [output-dir]}
VERSION=${2:?usage: build_rpm.sh <binary> <version> [output-dir]}
OUT=${3:-dist/release}
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$(dirname "$0")/../.." && pwd)

if ! command -v rpmbuild >/dev/null 2>&1; then
    echo "rpmbuild is required" >&2
    exit 1
fi
if [ ! -f "$BIN" ]; then
    echo "binary not found: $BIN" >&2
    exit 1
fi

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
TOPDIR="$WORK/rpmbuild"
mkdir -p "$TOPDIR"/{BUILD,BUILDROOT,RPMS,SOURCES,SPECS,SRPMS}

install -m755 "$BIN" "$TOPDIR/SOURCES/tg-translate-sum"
install -m644 "$HERE/tg-translate-sum.desktop" "$TOPDIR/SOURCES/tg-translate-sum.desktop"
install -m644 "$ROOT/package/src/tg_translate/assets/logo.png" "$TOPDIR/SOURCES/tg-translate-sum.png"
install -m644 "$ROOT/LICENSE" "$TOPDIR/SOURCES/LICENSE"
install -m644 "$HERE/tg-translate-sum.spec" "$TOPDIR/SPECS/tg-translate-sum.spec"
sed -i "s/^Version:.*/Version:        $VERSION/" "$TOPDIR/SPECS/tg-translate-sum.spec"

rpmbuild -bb --define "_topdir $TOPDIR" "$TOPDIR/SPECS/tg-translate-sum.spec"

mkdir -p "$OUT"
cp "$TOPDIR"/RPMS/x86_64/*.rpm "$OUT/"
echo "Created $(ls "$OUT"/*.rpm | tail -1)"
