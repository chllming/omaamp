#!/usr/bin/env bash
# Cut an Omaamp release: bump the version, test, commit, build what this computer can build.
#
#   tools/release.sh 1.5.0 "one line about it"
#
# Commit your work first, including a "## 1.5.0" entry in CHANGELOG.md. The
# release commit holds only the version bump; the package is built from it.
set -euo pipefail

if [[ $# -ne 2 ]]; then
  echo "usage: tools/release.sh VERSION \"one-line summary\"" >&2
  exit 2
fi
ver="$1"
summary="$2"
repo="$(git -C "$(dirname "$(readlink -f "$0")")/.." rev-parse --show-toplevel)"
cd "$repo"
files=(packaging/arch/PKGBUILD omaamp/__init__.py data/shell-plugin/manifest.json)

if [[ -n "$(git status --porcelain --untracked-files=no)" ]]; then
  echo "Commit or stash your changes first; the package is built from the release commit." >&2
  exit 1
fi
if ! /usr/bin/python3 tools/bump_version.py --check "$ver"; then
  echo "CHANGELOG.md has no \"## $ver\" entry yet. Add and commit it first." >&2
  exit 1
fi

/usr/bin/python3 tools/bump_version.py "$ver"
if ! tools/test.sh; then
  git checkout -- "${files[@]}"
  echo "Tests failed; the version bump was undone." >&2
  exit 1
fi
git commit -m "$ver: $summary" -- "${files[@]}"

tools/build-package.sh
tools/build-omarchy-installer.sh
tools/build-engine-source.sh
cat <<TXT

Next:
  tools/build-mac.sh --on USER@MAC        with OMAAMP_SIGN and OMAAMP_NOTARY, or it is refused the first time
  tools/build-npm.sh                      signs with the update key
  try it: pkexec /usr/bin/pacman -U --noconfirm $repo/dist/omaamp-$ver-1-x86_64.pkg.tar.zst; omaamp setup; omaamp doctor
  then a GitHub release v$ver with everything named $ver in dist/ and dist/npm/: npm follows (.github/workflows/publish.yml)
TXT
