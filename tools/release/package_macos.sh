#!/bin/bash
# Builds dist/IDEmu-macos-arm64.zip: the committed files plus the binaries of BIN_DIR (default: bin/). Checks the result for firmware-derived data.
# Usage: tools/release/package_macos.sh [BIN_DIR]
set -euo pipefail
cd "$(dirname "$0")/../.."
BIN=${1:-bin}; NAME=IDEmu-macos-arm64; ST=dist/$NAME
[ -z "$(git status --porcelain --untracked-files=no)" ] || { echo "commit your changes first: the package is made from HEAD" >&2; exit 1; }
rm -rf "$ST" "dist/$NAME.zip"; mkdir -p "$ST/bin"
git archive HEAD | tar x -C "$ST"
rm -rf "$ST/.github" "$ST/docs/screenshots"
for f in glhost glhost7 qemu-system-arm qemu-system-sh4 qemu-system-x86_64; do
  [ -f "$BIN/$f" ] || { echo "missing $BIN/$f" >&2; exit 1; }
  [ "$(lipo -archs "$BIN/$f")" = arm64 ] || { echo "$f is not arm64" >&2; exit 1; }
  cp "$BIN/$f" "$ST/bin/"
done
cp -R "$BIN/qemu-share" "$ST/bin/"
find "$ST" \( -name __pycache__ -o -name .DS_Store \) -prune -exec rm -rf {} +
(cd dist && zip -qry -X "$NAME.zip" "$NAME")
python3 tools/release/check_release_zip.py "dist/$NAME.zip"
ls -l "dist/$NAME.zip"
