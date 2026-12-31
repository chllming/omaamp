#!/bin/sh
# Download the pinned wheels in packaging/vendor.txt, check their sha256 and unpack them.
# Usage: tools/fetch-vendor.sh [DEST]   (default ./vendor). A checksum mismatch exits 1 and unpacks nothing.
# On a Mac the wheels with compiled code come from packaging/mac/vendor.txt instead.
set -eu
root=$(cd "$(dirname "$0")/.." && pwd)
dest=${1:-$root/vendor}
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
python=${PYTHON:-python3}
if [ "$(uname)" = Darwin ]; then
  { grep -v '^#' "$root/packaging/vendor.txt" | grep -- '-none-any\.whl '; cat "$root/packaging/mac/vendor.txt"; } >"$tmp/pins"
else
  cp "$root/packaging/vendor.txt" "$tmp/pins"
fi
sum="sha256sum"
command -v sha256sum >/dev/null || sum="shasum -a 256"
grep -v '^#' "$tmp/pins" | while read -r name version url sha; do
  [ -n "$name" ] || continue
  file="$tmp/$(basename "$url")"
  curl -fsSL -o "$file" "$url"
  echo "$sha  $file" | $sum -c - >/dev/null || { echo "checksum mismatch: $name $version" >&2; exit 1; }
done
mkdir -p "$dest"
for whl in "$tmp"/*.whl; do
  "$python" -I -m zipfile -e "$whl" "$dest"
done
echo "vendored into $dest:"; ls "$dest"
