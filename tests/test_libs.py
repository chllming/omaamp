"""Vendored libraries: the pinned copies win over any system-wide install of the same name."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from omaamp.devices import libs  # noqa: E402


class LibsTests(unittest.TestCase):
    def test_vendor_dir_goes_first(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(sys, "path", ["/usr/lib/python3/site-packages"]), \
                mock.patch.object(libs, "VENDOR_DIRS", (Path(tmp),)):
            libs._add_paths()
            libs._add_paths()
            self.assertEqual(sys.path, [tmp, "/usr/lib/python3/site-packages"], "first, and only once")

    def test_missing_library_is_none_with_a_reason(self):
        with mock.patch.object(libs, "VENDOR_DIRS", ()):
            self.assertIsNone(libs.load("omaamp_no_such_library"))
        self.assertIn("ModuleNotFoundError", libs.missing_reason("omaamp_no_such_library"))


if __name__ == "__main__":
    unittest.main()
