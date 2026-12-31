"""tools/bump_version.py: one version string in three files, and a changelog entry to match."""

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import bump_version  # noqa: E402

FILES = ["packaging/arch/PKGBUILD", "omaamp/__init__.py", "data/shell-plugin/manifest.json"]


class BumpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name)
        for rel in FILES:
            (self.repo / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / rel, self.repo / rel)

    def read(self, rel):
        return (self.repo / rel).read_text()

    def test_bump_sets_all_three(self):
        changed = bump_version.bump(self.repo, "9.8.7")
        self.assertEqual(sorted(changed), sorted(self.repo / rel for rel in FILES))
        self.assertIn("\npkgver=9.8.7\n", self.read(FILES[0]))
        self.assertIn('__version__ = "9.8.7"', self.read(FILES[1]))
        manifest = self.read(FILES[2])
        self.assertEqual(json.loads(manifest)["version"], "9.8.7")
        original = (ROOT / FILES[2]).read_text()  # only the version line changes
        self.assertEqual([a for a, b in zip(original.splitlines(), manifest.splitlines()) if a != b],
                         [line for line in original.splitlines() if '"version"' in line])

    def test_bump_resets_pkgrel(self):
        pkgbuild = self.repo / FILES[0]
        pkgbuild.write_text(pkgbuild.read_text().replace("pkgrel=1", "pkgrel=2"))
        bump_version.bump(self.repo, "9.8.7")
        self.assertIn("\npkgrel=1\n", self.read(FILES[0]))

    def test_bump_rejects_bad_version(self):
        before = [self.read(rel) for rel in FILES]
        with self.assertRaises(ValueError):
            bump_version.bump(self.repo, "0.7")
        self.assertEqual([self.read(rel) for rel in FILES], before)

    def test_changelog_check(self):
        self.assertFalse(bump_version.has_changelog(self.repo, "9.8.7"))
        (self.repo / "CHANGELOG.md").write_text("# Changelog\n\n## 9.8.7 — 2026-12-12\n\n- Things.\n")
        self.assertTrue(bump_version.has_changelog(self.repo, "9.8.7"))
        self.assertFalse(bump_version.has_changelog(self.repo, "9.8"))


if __name__ == "__main__":
    unittest.main()
