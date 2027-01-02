#!/bin/bash
# Build Omaamp.app for Apple Silicon: dist/omaamp-VERSION-mac.dmg, and dist/omaamp-VERSION-mac.tar.xz for npm.
#
#   tools/build-mac.sh                    on a Mac with Xcode's command line tools
#   tools/build-mac.sh --on USER@MAC      from anywhere: build this commit on that Mac over ssh, bring both back
#   ... --worktree                        with --on: what is in the working tree instead of the commit
#
# The Mac needs nothing installed and keeps nothing but the build folder (~/omaamp-build with --on). The runtime
# (Python, GTK) is packaging/mac/runtime.lock, the libraries packaging/vendor.txt and packaging/mac/vendor.txt; every
# download is checked against its sha256.
#
# Signing: ad hoc unless OMAAMP_SIGN names a "Developer ID Application: ..." identity in the Mac's keychain. With
# OMAAMP_NOTARY, a profile saved by `xcrun notarytool store-credentials`, the app and the .dmg are notarised too. (bash 3.2)
set -euo pipefail
umask 022 # others must be able to read what is packed here
root="$(cd "$(dirname "$0")/.." && pwd)"
ver="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$root/omaamp/__init__.py")"

if [[ "${1:-}" == --on ]]; then
  mac="${2:?--on needs USER@MAC}"
  if [[ "${3:-}" == --worktree ]]; then
    pack() { (cd "$root" && git ls-files -co --exclude-standard -z | tar --null -czf - -T -); }
  else
    pack() { git -C "$root" archive --format=tar.gz HEAD; }
  fi
  ssh -o BatchMode=yes "$mac" 'mkdir -p ~/omaamp-build && cd ~/omaamp-build && rm -rf src && mkdir src && tar -xzf - -C src' < <(pack)
  ssh -o BatchMode=yes "$mac" "cd ~/omaamp-build && OMAAMP_CACHE=~/omaamp-build/cache OMAAMP_SIGN='${OMAAMP_SIGN:-}' OMAAMP_NOTARY='${OMAAMP_NOTARY:-}' src/tools/build-mac.sh"
  mkdir -p "$root/dist"
  scp -q -o BatchMode=yes "$mac:omaamp-build/src/dist/omaamp-$ver-mac.dmg" "$mac:omaamp-build/src/dist/omaamp-$ver-mac.tar.xz" "$root/dist/"
  echo "Built $root/dist/omaamp-$ver-mac.dmg and .tar.xz"
  exit 0
fi

[[ "$(uname -sm)" == "Darwin arm64" ]] || { echo "Needs a Mac with Apple Silicon; from here: tools/build-mac.sh --on USER@MAC" >&2; exit 1; }
cache="${OMAAMP_CACHE:-$root/dist/mac-cache}"
app="$root/dist/mac/Omaamp.app"
res="$app/Contents/Resources"
run="$res/runtime"
rm -rf "$root/dist/mac"
mkdir -p "$cache" "$app/Contents/MacOS" "$res"

python="$run/bin/python3.13"

echo "== runtime"
mm="$cache/mm-2.10.0/micromamba"  # it insists on its name
mkdir -p "$(dirname "$mm")"
if [[ ! -x "$mm" ]]; then
  curl -fsSL -o "$mm.part" https://github.com/mamba-org/micromamba-releases/releases/download/2.10.0-0/micromamba-osx-arm64
  echo "ac64879196cd2dac613001da3ca6692d50a2ae1610abea22de054de24dae6476  $mm.part" | shasum -a 256 -c - >/dev/null
  chmod +x "$mm.part"
  mv "$mm.part" "$mm"
fi
kept="$cache/runtime-$(cat "$root/packaging/mac/runtime.lock" "$0" | shasum -a 256 | cut -c1-16)"  # made once
if [[ -d "$kept" ]]; then
  cp -Rc "$kept/runtime" "$kept/licenses" "$res/"
  cp -c "$kept/Omaamp.icns" "$res/"
else
MAMBA_ROOT_PREFIX="$cache/mamba" "$mm" create -y -q --no-rc --always-copy -p "$run" --file "$root/packaging/mac/runtime.lock" \
  --relocate-prefix /Applications/Omaamp.app/Contents/Resources/runtime
echo "== icon"
mkdir "$cache/icon.iconset.$$"
for s in 16 32 128 256 512; do
  "$run/bin/rsvg-convert" -w $s -h $s "$root/data/omaamp.svg" -o "$cache/icon.iconset.$$/icon_${s}x$s.png"
  "$run/bin/rsvg-convert" -w $((s * 2)) -h $((s * 2)) "$root/data/omaamp.svg" -o "$cache/icon.iconset.$$/icon_${s}x$s@2x.png"
done
mv "$cache/icon.iconset.$$" "$root/dist/mac/Omaamp.iconset"
iconutil -c icns -o "$res/Omaamp.icns" "$root/dist/mac/Omaamp.iconset"

echo "== trim"
(
  cd "$run"
  mkdir -p "$res/licenses"
  for d in conda-meta/*.json; do  # who made what, before the package records go
    "$python" -I -c 'import json,sys; p=json.load(open(sys.argv[1])); print(p["name"], p["version"], p.get("license") or "?", p.get("url") or "", sep="\t")' "$d"
  done | grep -vE '^(readline|libgettextpo)	' >"$res/licenses/runtime.tsv"
  for d in conda-meta/*.json; do
    d="$(basename "$d" .json)"
    texts="$(find "$cache/mamba/pkgs" -type d -path "*/$d/info/licenses" | head -1)"
    if [[ -n "$texts" ]]; then cp -R "$texts" "$res/licenses/$d"; else [[ "$d" =~ ^lib(gcc|gfortran|gfortran5|sqlite)- ]] || { echo "no licence text for $d" >&2; exit 1; }; fi
  done
  rm -rf "$res"/licenses/{readline,libgettextpo}-*
  mv bin/python3.13 "$cache/python.$$"
  "$run/bin/glib-compile-schemas" share/glib-2.0/schemas
  rm -rf bin conda-meta include man share/{man,doc,gtk-doc,info,gir-1.0,aclocal,bash-completion,zsh,fish,gettext,pkgconfig,cmake,icu,terminfo,tabset,locale,gdb} \
    lib/{pkgconfig,cmake,tcl8*,tk8*,tcl8,itcl*,thread*,tdbc*,sqlite3*} lib/libtcl* lib/libtk* lib/terminfo lib/icu \
    lib/lib{readline,history,gettextpo}* lib/python3.13/lib-dynload/readline* `# GPL, and not needed` \
    share/gtk-4.0/gtk4builder* lib/python3.13/{test,idlelib,tkinter,turtledemo,ensurepip,lib2to3,config-3.13-darwin} \
    lib/python3.13/lib-dynload/_tkinter* lib/python3.13/turtle.py ssl/misc etc/conda etc/bash_completion.d
  mkdir bin
  mv "$cache/python.$$" bin/python3.13
  find . -name '*.a' -delete
  find . -name '*.la' -delete
  find lib/python3.13 -name __pycache__ -type d -prune -exec rm -rf {} +
  find lib/python3.13/site-packages -type d \( -name tests -o -name test \) -prune -exec rm -rf {} +
)
"$python" -I -m compileall -q -j 0 --invalidation-mode unchecked-hash "$run/lib/python3.13" || true
rm -rf "$cache"/runtime-*
mkdir "$kept"
cp -Rc "$run" "$res/licenses" "$res/Omaamp.icns" "$kept/"
fi

echo "== libraries and Omaamp"
PYTHON="$python" "$root/tools/fetch-vendor.sh" "$res/vendor" >/dev/null
mkdir -p "$res/app" "$res/share" "$res/fonts"
cp -R "$root/omaamp" "$res/app/"
cp "$root/data/engine-config.toml" "$root/data/omaamp.svg" "$res/share/"
cp "$root"/packaging/mac/fonts/* "$res/fonts/"
cp "$root/LICENSE" "$root/THIRD-PARTY.md" "$res/"
cp "$root"/packaging/mac/licenses/* "$res/licenses/"  # for libgcc and libgfortran, whose packages lack them
sed "s/@VERSION@/$ver/g" "$root/packaging/mac/Info.plist" >"$app/Contents/Info.plist"
clang -O2 -Wall -arch arm64 -mmacosx-version-min=13.0 -o "$app/Contents/MacOS/Omaamp" "$root/packaging/mac/launcher.c"
clang -O2 -Wall -Wextra -fobjc-arc -arch arm64 -mmacosx-version-min=13.0 -Wno-unguarded-availability-new -framework AppKit \
  -framework CoreAudio -framework IOBluetooth -o "$app/Contents/MacOS/omaamp-audio" "$root/packaging/mac/audio.m"

"$python" -I -m compileall -q -j 0 --invalidation-mode unchecked-hash "$res/vendor" "$res/app" || true

echo "== sign"
sign="${OMAAMP_SIGN:--}"
hard=()
[[ "$sign" == - ]] || hard=(--options runtime --timestamp --entitlements "$root/packaging/mac/entitlements.plist")
find "$res" -type f \( -name '*.dylib' -o -name '*.so' -o -perm +111 \) -print0 |
  while IFS= read -r -d '' f; do file -b "$f" | grep -q Mach-O && printf '%s\0' "$f"; done |
  xargs -0 -n 40 codesign --force --sign "$sign" ${hard[@]+"${hard[@]}"} 2>/dev/null
codesign --force --sign "$sign" ${hard[@]+"${hard[@]}"} "$app/Contents/MacOS/omaamp-audio"
codesign --force --sign "$sign" ${hard[@]+"${hard[@]}"} "$app"
codesign --verify --deep --strict "$app"

echo "== does it run"
got="$("$app/Contents/MacOS/Omaamp" --version)"
[[ "$got" == "omaamp $ver" ]] || { echo "the app says: $got" >&2; exit 1; }
"$app/Contents/MacOS/omaamp-audio" devices | grep -q '"outputs"'
"$root/packaging/mac/check.sh" "$app"
codesign --verify --deep --strict "$app"  # running it must not have written into it

echo "== disk image"
stage="$root/dist/mac/stage"
mkdir "$stage"
cp -R "$app" "$stage/"
ln -s /Applications "$stage/Applications"
cp "$root/packaging/mac/first-start.txt" "$stage/Read me first.txt"
dmg="$root/dist/omaamp-$ver-mac.dmg"
rm -f "$dmg"
hdiutil create -quiet -volname "Omaamp $ver" -srcfolder "$stage" -fs HFS+ -format ULMO "$dmg"
[[ "$sign" == - ]] || codesign --force --sign "$sign" --timestamp "$dmg"
if [[ -n "${OMAAMP_NOTARY:-}" ]]; then
  xcrun notarytool submit "$dmg" --keychain-profile "$OMAAMP_NOTARY" --wait
  xcrun stapler staple "$dmg"
  xcrun stapler staple "$app"
fi

echo "== archive for npm"
txz="$root/dist/omaamp-$ver-mac.tar.xz"
COPYFILE_DISABLE=1 tar --no-xattrs --no-mac-metadata --uid 0 --gid 0 -C "$(dirname "$app")" -cJf "$txz" Omaamp.app
mkdir "$root/dist/mac/unpacked"
tar -xJf "$txz" -C "$root/dist/mac/unpacked"
codesign --verify --deep --strict "$root/dist/mac/unpacked/Omaamp.app"
rm -rf "$root/dist/mac/unpacked"
du -sh "$app" "$dmg" "$txz"
