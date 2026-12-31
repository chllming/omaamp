"""AirPlay through PipeWire: a speaker's AirPlay route is the raop sink PipeWire makes for it."""

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from omaamp import app as appmod  # noqa: E402
from omaamp import doctor  # noqa: E402
from omaamp.devices.merge import merge  # noqa: E402
from omaamp.outputpanel import AIRPLAY_FAILED, airplay_route, speaker_rows  # noqa: E402
from omaamp.outputs import Sink  # noqa: E402
from test_speaker_merge import CONNECT, USB, lan_services  # noqa: E402

RAOP = Sink("raop_sink.Hifi.local.192.168.1.209.7000", "Hifi", "airplay", 70)


def lan(with_raop=True):
    return {s.name: s for s in merge(lan_services(), CONNECT, USB + ([RAOP] if with_raop else []), [])}


class RouteTests(unittest.TestCase):
    def test_raop_sink_becomes_airplay_route(self):
        sp = lan()
        self.assertEqual(airplay_route(sp["Hifi"]), RAOP.name)
        self.assertIsNone(airplay_route(sp["LSX II LT-1a2b3c"]), "discovered by mDNS but no PipeWire output yet")
        self.assertIsNone(airplay_route(lan(False)["Hifi"]))
        rows = speaker_rows(list(lan().values()), "desktop", RAOP.name, {}, {})
        hifi = next(r for r in rows if r.name == "Hifi")
        self.assertIn(("airplay", "AirPlay", True), hifi.routes, "this computer plays to it over AirPlay")

    def test_failed_probe_hides_route(self):
        sp = lan()
        prefs = {"speakers": {sp["Hifi"].id: {"airplay_ok": False}}}
        hifi = next(r for r in speaker_rows(list(sp.values()), "", "", prefs, {}) if r.name == "Hifi")
        self.assertNotIn("airplay", [r for r, _, _ in hifi.routes])
        self.assertEqual(hifi.note, AIRPLAY_FAILED)


class AppTests(unittest.TestCase):
    def app(self, sinks, local=None):
        sp = lan(RAOP in sinks)
        calls = []
        a = types.SimpleNamespace(
            speakers=types.SimpleNamespace(speakers=list(sp.values())), _pending_bt_play="", _pending_airplay="",
            prefs={}, handoff=types.SimpleNamespace(wake_id=0),
            connect=types.SimpleNamespace(_selection=0, devices=CONNECT, local_device=lambda: local),
            _sink_cache=sinks, _wait_for_sink=mock.Mock(),
            api=types.SimpleNamespace(run=lambda work, done: done(work())), choose_sink=lambda s: calls.append(("sink", s.name)),
            use_local=lambda: calls.append(("use_local",)), model=types.SimpleNamespace(say=lambda *a, **k: None))
        for name in ("_speaker", "play_on_speaker", "_play_airplay", "_airplay_sink"):
            setattr(a, name, getattr(appmod.OmaampApp, name).__get__(a))
        return a, sp, calls

    def test_slow_airplay_discovery_follows_only_the_requested_receiver(self):
        a, sp, calls = self.app(USB)
        a._sinks_known = True
        a._sink_cache = USB
        a._finishing = False
        a.speakers.registry = mock.Mock()
        a.api = mock.Mock()
        a.api.run.side_effect = lambda work, done, fail=None: done(work())
        a._pending_airplay = "Hifi"
        a.pweq = types.SimpleNamespace(target="", running=lambda:False)
        a.model.playing = False
        for name in ("_accept_sinks", "_sinks_changed", "_wait_for_sink"):
            setattr(a, name, getattr(appmod.OmaampApp, name).__get__(a))
        with mock.patch.object(appmod.outputs, "sinks", return_value=USB+[RAOP]), \
                mock.patch.object(appmod.GLib, "timeout_add") as timer:
            a._wait_for_sink()
            timer.call_args.args[1]()
        self.assertEqual(calls, [("use_local",), ("sink",RAOP.name)])

    def test_choosing_airplay_moves_local_stream(self):
        a, sp, calls = self.app(USB + [RAOP], local={"id": "c1", "name": "desktop"})
        a.play_on_speaker(sp["Hifi"].id, "airplay")
        self.assertEqual(calls, [("sink", RAOP.name)])

    def test_airplay_starts_the_local_app_first(self):
        a, sp, calls = self.app(USB + [RAOP], local=None)
        a.play_on_speaker(sp["Hifi"].id, "airplay")
        self.assertEqual(calls, [("use_local",), ("sink", RAOP.name)])

    def test_discovery_off_turns_it_on_and_waits(self):
        a, sp, calls = self.app(USB)
        with mock.patch.object(appmod.outputs, "airplay_enabled", return_value=False), \
                mock.patch.object(appmod.outputs, "set_airplay", return_value=True) as on:
            a.play_on_speaker(sp["Hifi"].id, "airplay")
        on.assert_called_once_with(True)
        self.assertEqual(a._pending_airplay, "Hifi")
        self.assertEqual(calls, [])


class DoctorTests(unittest.TestCase):
    def test_doctor_lists_airplay_receivers(self):
        from test_doctor import FakeProbe
        probe = FakeProbe(airplay_enabled=True)
        probe.airplay_receivers = lambda: ["Hifi", "LSX II LT-1a2b3c"]
        c = {c.name: c for c in doctor.run_checks(probe)}["airplay"]
        self.assertEqual(c.status, "ok")
        self.assertIn("Hifi, LSX II LT-1a2b3c", c.detail)


if __name__ == "__main__":
    unittest.main()
