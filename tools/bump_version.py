#!/usr/bin/env python3
"""Set Omaamp's version in the three places that carry it, and check the changelog.

    tools/bump_version.py 0.7.5          # rewrite the files
    tools/bump_version.py --check 0.7.5  # exit 1 unless CHANGELOG.md has "## 0.7.5"
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
PKGBUILD = "packaging/arch/PKGBUILD"
INIT = "omaamp/__init__.py"
MANIFEST = "data/shell-plugin/manifest.json"


def bump(repo: Path, version: str) -> list[Path]:
    if not VERSION_RE.match(version):
        raise ValueError(f"not a version like 1.2.3: {version!r}")
    pkgbuild, init, manifest = repo / PKGBUILD, repo / INIT, repo / MANIFEST
    text = pkgbuild.read_text()
    text = re.sub(r"(?m)^pkgver=.*$", f"pkgver={version}", text)
    text = re.sub(r"(?m)^pkgrel=.*$", "pkgrel=1", text)
    init_text = re.sub(r'(?m)^__version__ = ".*"$', f'__version__ = "{version}"', init.read_text())
    manifest_text = re.sub(r'("version"\s*:\s*)"[^"]*"', rf'\g<1>"{version}"', manifest.read_text(), count=1)
    if json.loads(manifest_text).get("version") != version:  # keep its formatting, but prove the edit
        raise ValueError(f"no version field in {MANIFEST}")
    pkgbuild.write_text(text)
    init.write_text(init_text)
    manifest.write_text(manifest_text)
    return [pkgbuild, init, manifest]


def has_changelog(repo: Path, version: str) -> bool:
    try:
        text = (repo / "CHANGELOG.md").read_text()
    except OSError:
        return False
    return re.search(rf"(?m)^## {re.escape(version)}(\s|$)", text) is not None


def main(argv: list[str]) -> int:
    repo = Path(__file__).resolve().parents[1]
    if argv[:1] == ["--check"] and len(argv) == 2:
        return 0 if has_changelog(repo, argv[1]) else 1
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    for path in bump(repo, argv[0]):
        print(f"set {argv[0]} in {path.relative_to(repo)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
