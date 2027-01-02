#!/usr/bin/env bash
# Wrap the built pacman package in one installer file: dist/omaamp-VERSION-omarchy.sh
#
#   tools/build-package.sh && tools/build-omarchy-installer.sh
set -euo pipefail
umask 022 # others must be able to read what is packed here
repo="$(git -C "$(dirname "$(readlink -f "$0")")/.." rev-parse --show-toplevel)"
ver="$(sed -n 's/^pkgver=//p' "$repo/packaging/arch/PKGBUILD")"
rel="$(sed -n 's/^pkgrel=//p' "$repo/packaging/arch/PKGBUILD")"
pkg="$repo/dist/omaamp-$ver-$rel-x86_64.pkg.tar.zst"
[[ -f "$pkg" ]] || { echo "Build the package first: tools/build-package.sh" >&2; exit 1; }
out="$repo/dist/omaamp-$ver-omarchy.sh"
sum="$(sha256sum "$pkg" | cut -d' ' -f1)"
sed -e "s/@VERSION@/$ver/g; s/@PACKAGE@/$(basename "$pkg")/; s/@SHA256@/$sum/" "$repo/packaging/omarchy/installer.sh" >"$out.tmp"
cat "$pkg" >>"$out.tmp"
chmod 755 "$out.tmp"
mv -f "$out.tmp" "$out"
# What a user would run first: does it hold together?
check="$(mktemp -d)"
trap 'rm -rf "$check"' EXIT
cmp -s "$("$out" --extract "$check")" "$pkg" || { echo "the package inside $out is not the one that went in" >&2; exit 1; }
echo "Built $out"
