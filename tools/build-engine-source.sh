#!/usr/bin/env bash
# The complete source of the embedded engine (GPL-3.0), for the release page: dist/omaamp-engine-source-VERSION.tar.xz
#
#   tools/build-package.sh && tools/build-engine-source.sh       it takes the sources that package was built from
set -euo pipefail
umask 022 # others must be able to read what is packed here
repo="$(git -C "$(dirname "$(readlink -f "$0")")/.." rev-parse --show-toplevel)"
ver="$(sed -n 's/^pkgver=//p' "$repo/packaging/arch/PKGBUILD")"
cliamp="$(sed -n 's/^_cliamp_ver=//p' "$repo/packaging/arch/PKGBUILD")"
src="$repo/dist/build/src"
[[ -d "$src/cliamp-$cliamp" && -d "$src/omaamp-$ver" ]] || { echo "Build the package first: tools/build-package.sh" >&2; exit 1; }
if ! command -v go >/dev/null || ! go version >/dev/null 2>&1; then
  PATH="$(ls -d "$HOME"/.local/share/mise/installs/go/*/bin | sort -V | tail -1):$PATH"
fi
work="$(mktemp -d)"
trap 'chmod -R u+w "$work"; rm -rf "$work"' EXIT
top="$work/omaamp-engine-source-$ver"
mkdir "$top"
cp -r "$src/cliamp-$cliamp" "$top/cliamp"
rm -f "$top/cliamp/cliamp"
cp "$repo/packaging/arch/cliamp-mpris-env.patch" "$repo/packaging/arch/PKGBUILD" "$top/"
(cd "$top/cliamp" && GOPATH="$src/gopath" GOFLAGS=-mod=mod GOPROXY=off go mod vendor)
cat >"$top/README" <<TXT
The source of lib/omaamp/cliamp in Omaamp $ver: cliamp $cliamp with cliamp-mpris-env.patch already applied, and in vendor/
every module it is built from. The program as a whole is under the GPL-3.0 (go-librespot). To build it, with Go and the
development files of alsa, flac, vorbis, ogg and mpg123:

    cd cliamp && go build -mod=vendor -o cliamp .
TXT
grep -q "GNU GENERAL PUBLIC LICENSE" "$top"/cliamp/vendor/github.com/devgianlu/go-librespot/LICENSE
tar -C "$work" --owner=0 --group=0 --sort=name -cf - "$(basename "$top")" | xz -T0 -6 >"$repo/dist/omaamp-engine-source-$ver.tar.xz"
du -h "$repo/dist/omaamp-engine-source-$ver.tar.xz"
