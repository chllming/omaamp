"""Updates: what is fetched, what is believed, and what happens when it goes wrong. Everything in temporary folders."""

import base64
import hashlib
import io
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import registry

from omaamp import __version__, ed25519, paths, update

ROOT = Path(__file__).resolve().parents[1]
NAME = "omaamp-linux-x64"


class SignatureTests(unittest.TestCase):
    RFC = (  # RFC 8032, 7.1: public key, message, signature
        ("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a", "",
         "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"),
        ("3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c", "72",
         "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00"),
        ("fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025", "af82",
         "6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac18ff9b538d16f290ae67f760984dc6594a7c15e9716ed28dc027beceea1ec40a"))

    def test_the_published_examples(self):
        for case in self.RFC:
            public, message, signature = map(bytes.fromhex, case)
            self.assertTrue(ed25519.verify(public, message, signature))
            self.assertFalse(ed25519.verify(public, message + b"!", signature))
            for i in (0, 31, 32, 63):
                bad = bytearray(signature)
                bad[i] ^= 1
                self.assertFalse(ed25519.verify(public, message, bytes(bad)))

    def test_odd_input_is_no_and_not_an_error(self):
        public = bytes.fromhex(self.RFC[0][0])
        for key, signature in ((b"", b""), (public, b"\xff" * 64), (b"\xff" * 32, b"\0" * 64), (public, b"\0" * 64), (b"\0" * 32, b"\1" * 64)):
            self.assertFalse(ed25519.verify(key, b"x", signature))

    def test_a_signature_plus_the_group_order_is_refused(self):
        public, message, signature = map(bytes.fromhex, self.RFC[1])
        s = int.from_bytes(signature[32:], "little") + ed25519.L
        self.assertFalse(ed25519.verify(public, message, signature[:32] + s.to_bytes(32, "little")))

    def test_the_launcher_trusts_the_same_key(self):
        self.assertIn(f'const KEY = "{base64.b64encode(update.KEY).decode()}"', (ROOT / "npm/omaamp/bin/omaamp.js").read_text())
        self.assertEqual(len(update.KEY), 32)


def program(version, ok=True):
    return f"#!/bin/sh\necho 'omaamp {version} {'ok' if ok else 'broken'}'\n"


class UpdateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.keys = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.keys.cleanup)
        cls.key = Path(cls.keys.name) / "key.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "ed25519", "-out", cls.key], check=True, capture_output=True)
        cls.public = subprocess.run(["openssl", "pkey", "-in", cls.key, "-pubout", "-outform", "DER"], check=True,
                                    capture_output=True).stdout[-32:]

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.npm, self.root = self.dir / "npm", self.dir / "app"
        self.npm.mkdir()
        self.server = registry.serve(self.npm)
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        for p in (mock.patch.dict(os.environ, OMAAMP_REGISTRY=f"http://127.0.0.1:{self.server.server_address[1]}"),
                  mock.patch.object(update, "KEY", self.public), mock.patch.object(update, "package", lambda: NAME),
                  mock.patch.object(paths, "STATE_DIR", self.dir / "state"), mock.patch.object(update, "missing", lambda note: []),
                  mock.patch.object(update, "__version__", "1.0.0")):
            p.start()
            self.addCleanup(p.stop)
        self.place = update.Tree(self.root)
        self.have("1.0.0")

    def have(self, version):
        (self.root / version / "bin").mkdir(parents=True)
        (self.root / version / "bin/omaamp").write_text(program(version))
        self.place.point(version)

    def publish(self, version, ok=True, note=None, key=None, archive=None):
        files = {"bin/omaamp": program(version, ok).encode()}
        raw = io.BytesIO()
        with tarfile.open(fileobj=raw, mode="w:xz") as tar:
            for name, data in files.items():
                info = tarfile.TarInfo(name)
                info.size, info.mode = len(data), 0o755
                tar.addfile(info, io.BytesIO(data))
        packed = raw.getvalue()
        what = json.dumps(dict(dict(package=NAME, version=version, sha256=hashlib.sha256(packed).hexdigest()), **(note or {}))).encode()
        (self.dir / "note").write_bytes(what)
        signature = subprocess.run(["openssl", "pkeyutl", "-sign", "-rawin", "-inkey", key or self.key, "-in", self.dir / "note"],
                                   check=True, capture_output=True).stdout
        with tarfile.open(self.npm / f"{NAME}-{version}.tgz", "w:gz") as tar:
            for name, data in (("release.json", what), ("release.json.sig", base64.b64encode(signature)), ("omaamp.tar.xz", archive or packed)):
                info = tarfile.TarInfo(f"package/{name}")
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))

    def refused(self, words):
        with self.assertRaisesRegex(update.UpdateError, words):
            update.install(update.newer(), self.place)
        self.assertEqual(self.place.current(), "1.0.0")
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["1.0.0", "current"])  # nothing left behind

    # ------------------------------------------------------------- the good way
    def test_a_newer_version_is_fetched_and_used_from_the_next_start(self):
        self.assertIsNone(self.try_newer())
        self.publish("1.0.0")
        self.assertIsNone(self.try_newer())
        self.publish("1.10.0")
        self.publish("1.9.0")
        found = self.try_newer()
        self.assertEqual(found.version, "1.10.0")
        update.install(found, self.place)
        self.assertEqual(self.place.current(), "1.10.0")
        self.assertTrue((self.root / "1.0.0/bin/omaamp").exists())  # what runs now keeps its files
        self.assertEqual(update.State()["trial"], {"version": "1.10.0", "starts": 0})

    def try_newer(self):
        try:
            return update.newer()
        except update.UpdateError:
            return None

    def test_a_version_that_showed_its_window_stays(self):
        self.publish("1.1.0")
        update.install(update.newer(), self.place)
        with mock.patch.object(update, "__version__", "1.1.0"), mock.patch.object(update, "here", lambda: self.place):
            update.starting()
            update.trying()
            update.started()
        self.assertNotIn("trial", update.State())

    # ------------------------------------------------------------- the bad ways
    def test_a_download_cut_off(self):
        self.publish("1.1.0")
        release = update.newer()
        self.server.cut = 200
        with self.assertRaises(update.UpdateError):
            update.install(release, self.place)
        self.assertEqual(self.place.current(), "1.0.0")

    def test_other_bytes_than_npm_promised(self):
        self.publish("1.1.0")
        release = update.newer()
        release.integrity = "sha512-" + base64.b64encode(b"0" * 64).decode()
        with self.assertRaisesRegex(update.UpdateError, "damaged"):
            update.install(release, self.place)

    def test_signed_by_someone_else(self):
        other = self.dir / "other.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "ed25519", "-out", other], check=True, capture_output=True)
        self.publish("1.1.0", key=other)
        self.refused("not signed by Omaamp")

    def test_signed_for_another_version_or_computer(self):
        self.publish("1.1.0", note=dict(version="1.0.5"))
        self.refused("something else")
        self.publish("1.1.0", note=dict(package="omaamp-darwin-arm64"))
        self.refused("something else")

    def test_another_archive_under_a_good_signature(self):
        self.publish("1.1.0", archive=b"x" * 100)
        self.refused("not the one that was signed")

    def test_it_does_not_start_here(self):
        self.publish("1.1.0", ok=False)
        self.refused("does not start here")

    def test_it_needs_something_new(self):
        self.publish("1.1.0")
        with mock.patch.object(update, "missing", lambda note: ["gtk5"]):
            self.refused("omarchy pkg add gtk5")

    def test_no_room(self):
        self.publish("1.1.0")
        with mock.patch.object(update, "extract", side_effect=OSError(28, "No space left on device")):
            self.refused("No space left")

    def test_a_download_from_elsewhere(self):
        with self.assertRaisesRegex(update.UpdateError, "somewhere else"):
            update.download(update.Release("1.1.0", "https://example.invalid/x.tgz", "sha512-x"), self.dir)

    def test_only_this_computer_can_stand_in_for_npm(self):
        for other in ("http://example.invalid", "https://127.0.0.1.example.invalid", "http://127.0.0.1:1/x"):
            with mock.patch.dict(os.environ, OMAAMP_REGISTRY=other):
                self.assertEqual(update.registry(), update.REGISTRY)

    def test_a_version_that_never_opens_is_taken_back(self):
        self.publish("1.1.0")
        update.install(update.newer(), self.place)
        again = []
        with mock.patch.object(update, "__version__", "1.1.0"), mock.patch.object(update, "here", lambda: self.place), \
             mock.patch.object(update, "_again", lambda place: again.append(place.current())), mock.patch("builtins.print"):
            for _ in range(9):
                update.starting()  # Omaamp ran already, and these only showed its window
            for _ in range(update.TRIES):
                update.starting()
                update.trying()
                self.assertEqual(again, [])
            update.starting()
        self.assertEqual((again, self.place.current()), (["1.0.0"], "1.0.0"))
        self.assertIsNone(update.newer())  # and it is not fetched again

    def test_rollback_by_hand(self):
        self.publish("1.1.0")
        update.install(update.newer(), self.place)
        with mock.patch.object(update, "here", lambda: self.place), mock.patch("builtins.print"):
            self.assertEqual(update.main(["rollback"]), 0)
            self.assertEqual(self.place.current(), "1.0.0")
            self.assertEqual(update.main(["rollback"]), 1)
        self.assertIsNone(update.newer())

    def test_old_versions_go_and_one_stays(self):
        for v in ("1.1.0", "1.2.0", "1.10.0"):
            self.have(v)
        with mock.patch.object(update, "__version__", "1.10.0"):
            self.place.tidy()
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["1.10.0", "1.2.0", "current"])

    def test_once_a_day(self):
        self.assertTrue(update.due({}, 1e9))
        self.assertFalse(update.due({"checked": 1e9 - 3600}, 1e9))
        self.assertTrue(update.due({"checked": 1e9 - 90000}, 1e9))
        self.assertTrue(update.due({"checked": 2e9}, 1e9))  # the clock was wrong

    def test_a_checkout_is_not_replaced(self):
        self.assertIsNone(update.here())


class BundleTests(unittest.TestCase):
    """The exchange of Omaamp.app, with folders that look like it."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.app, self.store = self.dir / "Applications/Omaamp.app", self.dir / "updates"
        self.make(self.app, "1.0.0")
        self.place = update.Bundle(self.app, self.store)

    def make(self, app, version):
        import plistlib

        (app / "Contents").mkdir(parents=True)
        (app / "Contents/Info.plist").write_bytes(plistlib.dumps({"CFBundleShortVersionString": version}))

    def test_exchange_and_back(self):
        self.assertEqual(self.place.exchange(), "")
        self.make(self.store / "ready/Omaamp.app", "1.1.0")
        self.assertEqual(self.place.exchange(), "1.1.0")
        self.assertEqual((self.place.current(), self.place._version(self.store / "previous/Omaamp.app")), ("1.1.0", "1.0.0"))
        self.assertEqual([p.name for p in self.app.parent.iterdir()], ["Omaamp.app"])
        self.assertEqual(self.place.exchange(), "")
        self.assertEqual((self.place.back(), self.place.current()), ("1.0.0", "1.0.0"))

    def test_an_older_one_that_waits_is_ignored(self):
        self.make(self.store / "ready/Omaamp.app", "0.9.0")
        self.assertEqual((self.place.exchange(), self.place.current()), ("", "1.0.0"))

    def test_a_failed_exchange_leaves_the_app(self):
        self.make(self.store / "ready/Omaamp.app", "1.1.0")
        rename, calls = os.rename, []

        def fail_second(a, b):
            calls.append(b)
            if len(calls) == 2 and Path(b) == self.app:
                raise PermissionError(1, "no")
            rename(a, b)

        with mock.patch.object(update.shutil, "move", lambda a, b: rename(a, b)), mock.patch.object(update.os, "rename", fail_second):
            with self.assertRaises(PermissionError):
                self.place.exchange()
        self.assertEqual(self.place.current(), "1.0.0")

    def test_an_app_on_its_disk_image_is_not_replaced(self):
        for where in ("/Volumes/Omaamp/Omaamp.app", "/private/var/folders/x/AppTranslocation/y/d/Omaamp.app"):
            with mock.patch.object(update.sys, "platform", "darwin"), mock.patch.dict(os.environ, OMAAMP_SHARE=f"{where}/Contents/Resources/share"):
                self.assertIsNone(update.here())


class LauncherTests(unittest.TestCase):
    """npm/omaamp/bin/omaamp.js: it believes no more than the updater does. No installation: it stops at a refusal."""

    def setUp(self):
        if not shutil.which("node") or not shutil.which("pacman"):
            self.skipTest("needs node and pacman")
        # the program itself: a version manager's stand-in would set up its own things in our folders
        self.node = subprocess.run(["node", "-p", "process.execPath"], capture_output=True, text=True).stdout.strip()
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        (self.dir / "npm").mkdir()
        self.server = registry.serve(self.dir / "npm")
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def launch(self, *args):
        env = dict(os.environ, HOME=str(self.dir), XDG_DATA_HOME=str(self.dir / "data"),
                   OMAAMP_REGISTRY=f"http://127.0.0.1:{self.server.server_address[1]}")
        script = (ROOT / "npm/omaamp/bin/omaamp.js").read_text().replace("/usr/lib/omaamp/omaamp/update.py", "/nonexistent")
        (self.dir / "omaamp.js").write_text(script)
        return subprocess.run([self.node, self.dir / "omaamp.js", *args], capture_output=True, text=True, env=env, timeout=60,
                              stdin=subprocess.DEVNULL)

    def test_nothing_published(self):
        done = self.launch("--no-open")
        self.assertEqual(done.returncode, 1)
        self.assertIn("404", done.stderr)

    def test_unsigned(self):
        with tarfile.open(self.dir / f"npm/{NAME}-9.9.9.tgz", "w:gz") as tar:
            for name, data in (("release.json", b"{}"), ("release.json.sig", base64.b64encode(b"\0" * 64)), ("omaamp.tar.xz", b"x")):
                info = tarfile.TarInfo(f"package/{name}")
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        done = self.launch("--no-open")
        self.assertEqual(done.returncode, 1)
        self.assertIn("not signed by Omaamp", done.stderr)
        self.assertFalse((self.dir / "data").exists())

    def test_commands_before_it_is_installed(self):
        self.assertIn("not installed yet", self.launch("doctor").stderr)


class VersionTests(unittest.TestCase):
    def test_this_version_can_be_compared(self):
        self.assertGreater(update.number(__version__), (0,))
        self.assertGreater(update.number("1.10.0"), update.number("1.9.9"))
        self.assertEqual(update.number("1.0.0-beta"), (0,))


if __name__ == "__main__":
    unittest.main()
