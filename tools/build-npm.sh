#!/usr/bin/env bash
# Make the npm packages in dist/npm from what is in dist/, signed with the update key.
#
#   tools/build-npm.sh [linux] [mac]       both, unless named; needs dist/omaamp-VERSION-1-x86_64.pkg.tar.zst (build-package.sh)
#                                          and dist/omaamp-VERSION-mac.tar.xz (build-mac.sh)
#
# OMAAMP_KEY is the Ed25519 key (default ~/Documents/private/omaamp/update-key.pem). Its public half is in
# omaamp/update.py and npm/omaamp/bin/omaamp.js; without it no installed Omaamp takes the package.
set -euo pipefail
umask 022 # others must be able to read what is packed here
repo="$(git -C "$(dirname "$(readlink -f "$0")")/.." rev-parse --show-toplevel)"
cd "$repo"
key="${OMAAMP_KEY:-$HOME/Documents/private/omaamp/update-key.pem}"
ver="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' omaamp/__init__.py)"
out="$repo/dist/npm"
kinds=("$@")
((${#kinds[@]})) || kinds=(linux mac)
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
mkdir -p "$out"

public="$(openssl pkey -in "$key" -pubout -outform DER | tail -c 32 | base64 -w0)"
grep -qF "\"$public\"" omaamp/update.py && grep -qF "\"$public\"" npm/omaamp/bin/omaamp.js ||
  { echo "this key is not the one Omaamp trusts" >&2; exit 1; }

wrap() { # wrap PACKAGE OS CPU ARCHIVE REQUIRES-JSON
  local dir="$work/$1"
  mkdir -p "$dir"
  cp "$4" "$dir/omaamp.tar.xz"
  cp LICENSE THIRD-PARTY.md "$dir/"
  /usr/bin/python3 -I - "$1" "$ver" "$2" "$3" "$5" "$dir" <<'PY'
import hashlib, json, pathlib, sys
name, version, system, cpu, requires, d = sys.argv[1:]
d = pathlib.Path(d)
data = (d / "omaamp.tar.xz").read_bytes()
note = dict(package=name, version=version, sha256=hashlib.sha256(data).hexdigest(), size=len(data), requires=json.loads(requires))
(d / "release.json").write_text(json.dumps(note, indent=1) + "\n")
(d / "package.json").write_text(json.dumps(dict(
    name=name, version=version, description=f"Omaamp for {system} {cpu}, as `omaamp` installs it. Install `omaamp` instead.",
    os=[system], cpu=[cpu], license="SEE LICENSE IN THIRD-PARTY.md", files=["omaamp.tar.xz", "release.json", "release.json.sig", "LICENSE", "THIRD-PARTY.md"],
    homepage="https://github.com/chllming/omaamp#readme",
    repository=dict(type="git", url="git+https://github.com/chllming/omaamp.git")), indent=2) + "\n")
(d / "README.md").write_text(f"The app itself, for {system} {cpu}. Install [omaamp](https://www.npmjs.com/package/omaamp): it fetches this.\n")
PY
  openssl pkeyutl -sign -rawin -inkey "$key" -in "$dir/release.json" | base64 -w0 >"$dir/release.json.sig"
  (cd "$dir" && npm pack --silent --pack-destination "$out" >/dev/null)
  echo "Built $out/$1-$ver.tgz ($(du -h "$out/$1-$ver.tgz" | cut -f1))"
}

for kind in "${kinds[@]}"; do
  case "$kind" in
    linux)
      tar --zstd -xf "dist/omaamp-$ver-1-x86_64.pkg.tar.zst" -C "$work" usr
      t="$work/usr"
      install -m755 packaging/npm/omaamp "$t/bin/omaamp"
      rm -rf "$t/lib/systemd" "$t/share/applications" "$t/share/icons" "$t/share/doc"
      sed -i 's|readonly property string program: "/usr/bin/omaamp".*|readonly property string program: Quickshell.env("HOME") + "/.local/bin/omaamp"|' "$t/share/omaamp/shell-plugin/BarWidget.qml"
      ! grep -q '"/usr/bin/omaamp"' "$t/share/omaamp/shell-plugin/BarWidget.qml"
      tar -C "$t" --owner=0 --group=0 --sort=name -cf - bin lib share | xz -T0 -6 >"$work/linux.tar.xz"
      requires="$(bash -c 'source packaging/arch/PKGBUILD; printf "%s\n" "${depends[@]}"' | /usr/bin/python3 -I -c 'import json,sys; print(json.dumps(sys.stdin.read().split()))')"
      wrap omaamp-linux-x64 linux x64 "$work/linux.tar.xz" "$requires"
      ;;
    mac) wrap omaamp-darwin-arm64 darwin arm64 "dist/omaamp-$ver-mac.tar.xz" '[]' ;;
    *) echo "linux or mac, not $kind" >&2; exit 2 ;;
  esac
done

cp -r npm/omaamp "$work/launcher"
cp LICENSE THIRD-PARTY.md "$work/launcher/"
sed -i "s/\"version\": \"0.0.0\"/\"version\": \"$ver\"/" "$work/launcher/package.json"
(cd "$work/launcher" && npm pack --silent --pack-destination "$out" >/dev/null)
echo "Built $out/omaamp-$ver.tgz"
