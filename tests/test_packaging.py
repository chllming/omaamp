"""The vendored libraries (speakers and the 3D engine): packaging/vendor.txt and the PKGBUILD pin the same wheels."""

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def vendor_pins(file="vendor.txt"):
    for line in (ROOT / "packaging" / file).read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            name, version, url, sha = line.split()
            yield name, version, url, sha


def pkgbuild_array(text, name):
    text = re.sub(r"(^|\s)#[^\n]*", r"\1", text)  # comments may hold parentheses
    m = re.search(rf"^{name}=\((.*?)\)", text, re.S | re.M)
    return re.findall(r"[\"']([^\"']+)[\"']", m.group(1)) if m else []


class PackagingTests(unittest.TestCase):
    def test_vendor_pins_match_pkgbuild(self):
        text = (ROOT / "packaging" / "arch" / "PKGBUILD").read_text()
        sources, sums = pkgbuild_array(text, "source"), pkgbuild_array(text, "sha256sums")
        self.assertEqual(len(sources), len(sums))
        pins = list(vendor_pins())
        self.assertEqual({n for n, *_ in pins}, {"pykefcontrol", "soco", "pygfx", "wgpu", "rendercanvas", "pylinalg",
                                                 "freetype_py", "uharfbuzz"})
        for name, version, url, sha in pins:
            wheel = url.rsplit("/", 1)[1]
            idx = next((i for i, src in enumerate(sources) if src.endswith(url)), None)
            self.assertIsNotNone(idx, f"{name} {version} is not a PKGBUILD source")
            self.assertEqual(sums[idx], sha, f"{name}: the PKGBUILD checksum differs from vendor.txt")
            self.assertIn(wheel, pkgbuild_array(text, "noextract"), f"{name}: makepkg must not unpack the wheel")

    def test_speaker_dependencies_declared(self):
        depends = pkgbuild_array((ROOT / "packaging" / "arch" / "PKGBUILD").read_text(), "depends")
        for dep in ("python-aiohttp", "python-urllib3", "python-requests", "python-xmltodict", "python-ifaddr",
                    "python-appdirs", "python-lxml", "python-cffi", "python-hsluv", "python-jinja"):
            self.assertIn(dep, depends)


class MacTests(unittest.TestCase):
    def test_the_mac_wheels_are_the_same_versions(self):
        ours = {name: (version, url) for name, version, url, _sha in vendor_pins()}
        mac = {name: (version, url, sha) for name, version, url, sha in vendor_pins("mac/vendor.txt")}
        for name, (version, url) in ours.items():
            if not url.endswith("-none-any.whl"):
                self.assertEqual(mac[name][0], version, name)
        for name, (_version, url, sha) in mac.items():
            self.assertRegex(url, r"macosx_\d+_\d+_(arm64|universal2)\.whl$|-none-any\.whl$", name)
            self.assertRegex(sha, r"^[0-9a-f]{64}$", name)

    def test_the_runtime_is_pinned_by_checksum(self):
        lines = [x for x in (ROOT / "packaging/mac/runtime.lock").read_text().splitlines() if x and x[0] != "#"]
        self.assertEqual(lines[0], "@EXPLICIT")
        self.assertGreater(len(lines), 50)
        for line in lines[1:]:
            self.assertRegex(line, r"^https://conda\.anaconda\.org/conda-forge/(osx-arm64|noarch)/\S+#sha256:[0-9a-f]{64}$")

    def test_the_font_has_every_icon(self):
        import re

        used = set()
        for path in (ROOT / "omaamp").rglob("*.py"):
            text = path.read_text()
            used |= {ord(c) for c in text if ord(c) >= 0xF0000} | {int(x, 16) for x in re.findall(r"\\U000(F[0-9A-Fa-f]{4})", text)}
        for style in ("Regular", "Bold"):
            data = (ROOT / f"packaging/mac/fonts/JetBrainsMonoNerdFont-{style}.ttf").read_bytes()
            self.assertFalse({hex(c) for c in used - characters(data)}, style)


class NpmTests(unittest.TestCase):
    def test_the_launcher(self):
        import json

        d = json.loads((ROOT / "npm/omaamp/package.json").read_text())
        self.assertNotIn("scripts", d)  # npm runs none by default, so nothing may depend on one
        self.assertNotIn("dependencies", d)
        self.assertTrue((ROOT / "npm/omaamp" / d["bin"]["omaamp"]).is_file())
        self.assertEqual(d["version"], "0.0.0")  # tools/build-npm.sh puts the real one in

    def test_the_bar_finds_the_users_own_copy(self):
        """tools/build-npm.sh rewrites this line; without it the bar would start the pacman copy."""
        self.assertIn('  readonly property string program: "/usr/bin/omaamp"', (ROOT / "data/shell-plugin/BarWidget.qml").read_text())

    def test_every_copy_carries_the_licences(self):
        for script in ("tools/build-npm.sh", "tools/build-mac.sh", "packaging/arch/PKGBUILD"):
            text = (ROOT / script).read_text()
            self.assertTrue("LICENSE" in text and "THIRD-PARTY.md" in text, script)


def characters(font: bytes) -> set[int]:
    """The code points in a TrueType file's format 12 character map."""
    import struct

    tables = {font[i:i + 4]: struct.unpack(">II", font[i + 8:i + 16])
              for i in range(12, 12 + 16 * struct.unpack(">H", font[4:6])[0], 16)}
    at = tables[b"cmap"][0]
    out = set()
    for i in range(struct.unpack(">H", font[at + 2:at + 4])[0]):
        sub = at + struct.unpack(">I", font[at + 8 + 8 * i:at + 12 + 8 * i])[0]
        if struct.unpack(">H", font[sub:sub + 2])[0] == 12:
            for g in range(struct.unpack(">I", font[sub + 12:sub + 16])[0]):
                first, last, _glyph = struct.unpack(">III", font[sub + 16 + 12 * g:sub + 28 + 12 * g])
                out.update(range(first, last + 1))
    return out


if __name__ == "__main__":
    unittest.main()
