"""Tests for `omaamp setup`'s Hyprland edits (temp dirs only)."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from omaamp import setup  # noqa: E402

ENTRY = """dofile("bootstrap.lua")
require("default.hypr.omarchy")
require("hypr.bindings")

-- Keep all ordinary workspaces fitted after saved layout toggles are loaded.
require("hypr.tiled_fit")
"""


class HyprSetupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        hypr = Path(self.tmp.name) / "hypr"
        hypr.mkdir()
        (hypr / "hyprland.lua").write_text(ENTRY)
        self.hypr = hypr
        patches = [
            mock.patch.object(setup, "HYPR", hypr),
            mock.patch.object(setup, "HYPR_ENTRY", hypr / "hyprland.lua"),
            mock.patch.object(setup, "reload_hypr", lambda: None),
            mock.patch("builtins.print"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def test_install_keeps_tiled_fit_last(self):
        setup.install_hypr(Path("/usr/bin/omaamp"))
        text = (self.hypr / "hyprland.lua").read_text()
        self.assertEqual(text.count(setup.REQUIRE), 1)
        self.assertLess(text.index(setup.REQUIRE), text.index('require("hypr.tiled_fit")'))
        module = (self.hypr / "omaamp.lua").read_text()
        self.assertIn('launch = "/usr/bin/omaamp"', module)
        self.assertIn('"-default-opacity"', module)
        self.assertTrue(list(self.hypr.glob("hyprland.lua.before-omaamp-*")))

    def test_install_is_idempotent(self):
        setup.install_hypr(Path("/usr/bin/omaamp"))
        first = (self.hypr / "hyprland.lua").read_text()
        setup.install_hypr(Path("/usr/bin/omaamp"))
        self.assertEqual((self.hypr / "hyprland.lua").read_text(), first)

    def test_remove_undoes_install(self):
        setup.install_hypr(Path("/usr/bin/omaamp"))
        setup.remove_hypr()
        text = (self.hypr / "hyprland.lua").read_text()
        self.assertNotIn(setup.REQUIRE, text)
        self.assertIn('require("hypr.tiled_fit")', text)
        self.assertFalse((self.hypr / "omaamp.lua").exists())


class OwnCopyTests(unittest.TestCase):
    """A copy from npm, in the user's own folder: everything points at ``current``, so an update moves it all along."""

    def test_setup_and_remove(self):
        with tempfile.TemporaryDirectory() as d:
            home, stubs = Path(d) / "home", Path(d) / "stubs"
            app = home / ".local/share/omaamp/app"
            (app / "9.9.9/lib/omaamp").mkdir(parents=True)
            shutil.copytree(ROOT / "omaamp", app / "9.9.9/lib/omaamp/omaamp", ignore=shutil.ignore_patterns("__pycache__"))
            shutil.copytree(ROOT / "data", app / "9.9.9/share/omaamp")
            (app / "current").symlink_to("9.9.9")
            (home / ".config/omarchy").mkdir(parents=True)
            stubs.mkdir()
            (stubs / "systemctl").write_text("#!/bin/sh\nexit 3\n")
            (stubs / "systemctl").chmod(0o755)
            env = dict(HOME=str(home), PATH=str(stubs), PYTHONPATH=str(app / "current/lib/omaamp"), OMAAMP_DEV="1", LANG="C.UTF-8")

            def setup_(*args):
                done = subprocess.run(["/usr/bin/python3", "-P", "-m", "omaamp", "setup", *args], env=env, capture_output=True, text=True)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

            setup_()
            current = str(app / "current")
            self.assertEqual(os.readlink(home / ".local/bin/omaamp"), f"{current}/bin/omaamp")
            self.assertEqual(os.readlink(home / ".config/omarchy/plugins/christianlanng.omaamp"), f"{current}/share/omaamp/shell-plugin")
            for unit, runs in (("omaamp-engine", "lib/omaamp/omaamp-engine"), ("omaamp-callguard", "bin/omaamp"), ("omaamp-soloist", "bin/omaamp")):
                self.assertIn(f"{current}/{runs}", (home / f".config/systemd/user/{unit}.service").read_text())
            for file in (home / ".config").rglob("*"):
                if file.is_file():
                    self.assertNotIn("9.9.9", file.read_text(), file)
                    self.assertNotRegex(file.read_text(), "@OMAAMP_[A-Z]+@", file)
            setup_("--remove")
            self.assertEqual([p for p in home.rglob("*") if app not in p.parents and p != app and (p.is_file() or p.is_symlink())
                              and ".config/omaamp" not in str(p) and ".local/state" not in str(p) and ".cache" not in str(p)], [])


if __name__ == "__main__":
    unittest.main()
