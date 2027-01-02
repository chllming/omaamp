#!/usr/bin/env bash
# Build the omaamp pacman package into dist/.
#
#   tools/build-package.sh            # then: sudo pacman -U dist/omaamp-*.pkg.tar.zst && omaamp setup
#
# Packages the committed tree (git archive HEAD). Needs git, makepkg and a Go
# toolchain: pacman's go, or the newest Go installed by mise.
set -euo pipefail
umask 022 # others must be able to read what is packed here

repo="$(git -C "$(dirname "$(readlink -f "$0")")/.." rev-parse --show-toplevel)"
ver="$(sed -n 's/^pkgver=//p' "$repo/packaging/arch/PKGBUILD")"
rel="$(sed -n 's/^pkgrel=//p' "$repo/packaging/arch/PKGBUILD")"
build="$repo/dist/build"

if [[ -n "$(git -C "$repo" status --porcelain)" ]]; then
  echo "note: uncommitted changes are not packaged (the build uses HEAD)" >&2
fi

rm -rf "$build"
mkdir -p "$build"
git -C "$repo" archive --format=tar.gz --prefix="omaamp-${ver}/" -o "$build/omaamp-${ver}.tar.gz" HEAD
cp "$repo"/packaging/arch/{PKGBUILD,omaamp.install,cliamp-mpris-env.patch} "$build/"

if ! pacman -Qq go >/dev/null 2>&1; then
  go_root="${GO_ROOT:-$(ls -d "$HOME"/.local/share/mise/installs/go/*/ 2>/dev/null | sort -V | tail -1)}"
  if [[ -z "$go_root" || ! -x "$go_root/bin/go" ]]; then
    echo "No Go toolchain: omarchy pkg add go, or mise install go" >&2
    exit 1
  fi
  export PATH="${go_root%/}/bin:$PATH"
fi
echo "Go: $(go version)"

# --nodeps: only Go is needed to build (checked above); the rest comes in when the package is installed.

(cd "$build" && makepkg -f --cleanbuild --nodeps "$@")
# makepkg records every package installed on the computer that built it; that is nobody's business.
for made in "$build"/omaamp-"${ver}"-"${rel}"-*.pkg.tar.zst; do
  bsdtar -cf - --exclude .BUILDINFO "@$made" | zstd -q -19 -T0 -f -o "$repo/dist/$(basename "$made")"
  rm "$made"
done
pkg="$(ls -1 "$repo"/dist/omaamp-"${ver}"-"${rel}"-*.pkg.tar.zst | tail -1)"
echo
echo "Built $pkg"
echo "Install:  sudo pacman -U $pkg && omaamp setup"
