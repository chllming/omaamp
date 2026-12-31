#!/usr/bin/env bash
# Put a release's npm packages on npm: the app for each system first, the launcher last, so it never points at nothing.
#
#   tools/publish-npm.sh FOLDER VERSION [--dry-run]      npm must be signed in (or be trusted: .github/workflows/publish.yml)
#
# Checks the signatures first, and skips what npm already has, so it can be run again after a failure.
set -euo pipefail
dir="$(cd "$1" && pwd)"
ver="$2"
cd "$(dirname "$0")/.."
for name in omaamp-linux-x64 omaamp-darwin-arm64; do
  python3 -P - "$dir/$name-$ver.tgz" "$name" "$ver" <<'PY'
import sys, tempfile
from pathlib import Path
sys.path.insert(0, ".")
from omaamp import update
tgz, name, version = sys.argv[1:]
update.package = lambda: name
with tempfile.TemporaryDirectory() as d:
    update.unwrap(Path(tgz), version, Path(d))
print(f"{name} {version}: signed")
PY
done
[[ -f "$dir/omaamp-$ver.tgz" ]]
for name in omaamp-linux-x64 omaamp-darwin-arm64 omaamp; do
  if [[ "$(npm view "$name@$ver" version 2>/dev/null)" == "$ver" ]]; then
    echo "$name $ver is on npm already"
  else
    npm publish "$dir/$name-$ver.tgz" --access public "${@:3}"
  fi
done
