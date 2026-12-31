"""`omaamp doctor`: one command that says what is missing, with the fix."""

import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from omaamp import __version__, doctor  # noqa: E402

NAMES = ["package", "spotify-account", "web-api-quota", "spotify-app", "soloist", "airplay", "bluetooth", "speaker-libs",
         "3d-scene", "microphone", "avahi", "speakers", "callguard", "hyprland-rule", "bar-widget"]
LAN = [("LSX II LT-1a2b3c", "kef", "192.168.1.219", True), ("Hifi", "sonos", "192.168.1.209", True)]


class FakeProbe(doctor.Probe):
    def __init__(self, **over):
        self.facts = dict(installed_version=__version__, spotify_connected=True, quota_blocked_until=0.0,
                          has_command=True, unit_active=True, airplay_supported=True, airplay_enabled=False,
                          bluetooth_powered=True, hypr_module_present=True, bar_widget_installed=True,
                          speaker_libs={"pykefcontrol": "", "soco": ""}, avahi_active=True, driver_speakers=LAN,
                          scene="NVIDIA GeForce RTX 5090")
        self.facts.update(over)

    def soloist(self):
        return "ok", "paired"

    def installed_version(self):
        return self.facts["installed_version"]

    def spotify_connected(self):
        return self.facts["spotify_connected"]

    def quota_blocked_until(self):
        return self.facts["quota_blocked_until"]

    def spotify_app(self):
        return self.facts["has_command"]

    def has_command(self, name):
        return self.facts["has_command"]

    def unit_active(self, unit):
        return self.facts["unit_active"]

    def airplay_supported(self):
        return self.facts["airplay_supported"]

    def airplay_enabled(self):
        return self.facts["airplay_enabled"]

    def bluetooth_powered(self):
        return self.facts["bluetooth_powered"]

    def hypr_module_present(self):
        return self.facts["hypr_module_present"]

    def bar_widget_installed(self):
        return self.facts["bar_widget_installed"]

    def speaker_libs(self):
        return self.facts["speaker_libs"]

    def scene(self):
        return self.facts["scene"]

    def room(self):
        return self.facts.get("room", ("on", ["RODE"]))

    def avahi_active(self):
        return self.facts["avahi_active"]

    def driver_speakers(self):
        return self.facts["driver_speakers"]


def by_name(checks):
    return {c.name: c for c in checks}


class DoctorTests(unittest.TestCase):
    def test_a_missing_3d_engine_is_a_warning_not_a_failure(self):
        c = by_name(doctor.run_checks(FakeProbe(scene="!ModuleNotFoundError: cffi")))["3d-scene"]
        self.assertEqual(c.status, "warn")
        self.assertIn("cffi", c.detail)

    def test_the_microphone_line_says_what_was_chosen(self):
        for room, status, word in ((("on", []), "warn", "no microphone"), (("off", []), "ok", "off"),
                                   (("ask", []), "ok", "not asked"), (("on", ["RODE"]), "ok", "RODE")):
            c = by_name(doctor.run_checks(FakeProbe(room=room)))["microphone"]
            self.assertEqual(c.status, status)
            self.assertIn(word, c.detail)

    def test_healthy_machine_is_all_ok(self):
        checks = doctor.run_checks(FakeProbe())
        self.assertEqual([c.name for c in checks], NAMES)
        self.assertEqual({c.status for c in checks}, {"ok"})
        with mock.patch("builtins.print"):
            self.assertEqual(doctor.main([], probe=FakeProbe()), 0)

    def test_doctor_reports_missing_speaker_lib(self):
        c = by_name(doctor.run_checks(FakeProbe(speaker_libs={"pykefcontrol": "", "soco": "ModuleNotFoundError: x"})))
        self.assertEqual(c["speaker-libs"].status, "warn")
        self.assertIn("soco", c["speaker-libs"].detail)
        self.assertIn("Spotify Connect", c["speaker-libs"].detail, "says what still works")

    def test_doctor_avahi_inactive_warns(self):
        c = by_name(doctor.run_checks(FakeProbe(avahi_active=False)))
        self.assertEqual(c["avahi"].status, "warn")
        self.assertIn("systemctl enable --now avahi-daemon", c["avahi"].detail)

    def test_unreachable_speaker_warns_and_names_it(self):
        lan = [LAN[0], ("Hifi", "sonos", "192.168.1.209", False)]
        c = by_name(doctor.run_checks(FakeProbe(driver_speakers=lan)))["speakers"]
        self.assertEqual(c.status, "warn")
        self.assertIn("Hifi", c.detail)
        self.assertIn("192.168.1.209", c.detail)

    def test_reachable_speakers_listed(self):
        c = by_name(doctor.run_checks(FakeProbe()))["speakers"]
        self.assertEqual(c.status, "ok")
        self.assertIn("LSX II LT-1a2b3c (KEF)", c.detail)
        self.assertIn("Hifi (Sonos)", c.detail)

    def test_no_speakers_is_fine(self):
        c = by_name(doctor.run_checks(FakeProbe(driver_speakers=[])))["speakers"]
        self.assertEqual(c.status, "ok")

    def test_browse_records_unescape_names(self):
        out = ("+;enp14s0;IPv4;8417151A2B3C\\064LSXIILT;_kef-info._tcp;local\n"
               "=;enp14s0;IPv4;8417151A2B3C\\064LSXIILT;_kef-info._tcp;local;lsxlite.local;192.168.1.219;80;\n"
               "=;enp14s0;IPv6;8417151A2B3C\\064LSXIILT;_kef-info._tcp;local;lsxlite.local;fe80::1;80;\n"
               "=;enp14s0;IPv4;RINCON_48A6B811223301400\\064Living\\032Room;_sonos._tcp;local;h.local;192.168.1.209;1443;\n")
        self.assertEqual(doctor.browse_records(out), [("LSXIILT", "192.168.1.219"), ("Living Room", "192.168.1.209")])

    def test_not_connected_fails(self):
        probe = FakeProbe(spotify_connected=False)
        self.assertEqual(by_name(doctor.run_checks(probe))["spotify-account"].status, "fail")
        with mock.patch("builtins.print"):
            self.assertEqual(doctor.main([], probe=probe), 1)

    def test_quota_block_warns_with_time(self):
        check = by_name(doctor.run_checks(FakeProbe(quota_blocked_until=time.time() + 600)))["web-api-quota"]
        self.assertEqual(check.status, "warn")
        self.assertIn("blocked until", check.detail)

    def test_missing_zeroconf_warns(self):
        check = by_name(doctor.run_checks(FakeProbe(airplay_supported=False)))["airplay"]
        self.assertEqual(check.status, "warn")
        self.assertIn("pipewire-zeroconf", check.detail)

    def test_a_copy_from_npm_is_no_checkout(self):
        with mock.patch.object(doctor.paths, "OWN", True):
            check = by_name(doctor.run_checks(FakeProbe(installed_version="")))["package"]
        self.assertEqual(check.status, "ok")
        self.assertIn("your own copy", check.detail)

    def test_version_mismatch_warns(self):
        check = by_name(doctor.run_checks(FakeProbe(installed_version="0.0.1")))["package"]
        self.assertEqual(check.status, "warn")

    def test_doctor_on_empty_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            patches = [
                mock.patch("omaamp.spotify.TOKEN_PATH", tmp / "token.json"),
                mock.patch("omaamp.spotify.USAGE_PATH", tmp / "usage.json"),
                mock.patch("omaamp.spotify.read_client_id", return_value=""),
                mock.patch("omaamp.setup.HYPR", tmp / "hypr"),
                mock.patch("omaamp.setup.SHELL_JSON", tmp / "shell.json"),
                mock.patch("subprocess.run", side_effect=FileNotFoundError),
                mock.patch("shutil.which", return_value=None),
                mock.patch("omaamp.devices.libs.load", return_value=None),  # tests never load vendored code
            ]
            for p in patches:
                p.start()
                self.addCleanup(p.stop)
            checks = doctor.run_checks(doctor.Probe())
        self.assertEqual([c.name for c in checks], NAMES)
        self.assertEqual(by_name(checks)["spotify-account"].status, "fail")
        self.assertEqual(by_name(checks)["speaker-libs"].status, "warn")


if __name__ == "__main__":
    unittest.main()
