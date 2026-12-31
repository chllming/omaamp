"""The speaker hub: drivers per speaker, volume routed to the speaker instead of the Web API,
fewer /me/player polls while a driver follows the active speaker."""

import sys
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gi.repository import GLib  # noqa: E402

from omaamp import app as appmod  # noqa: E402
from omaamp import signalpath  # noqa: E402
from omaamp.backends.connect import Connect  # noqa: E402
from omaamp.devices import libs  # noqa: E402
from omaamp.devices.base import Speaker, SpeakerState  # noqa: E402
from omaamp.devices.sonos import AMP_NOTE  # noqa: E402
from omaamp.speakers import SpeakerHub  # noqa: E402

KEF = Speaker(id="kef:8417151a2b3c", name="LSX II LT-1a2b3c", kind="kef", host="192.168.1.219",
              routes={"connect": "LSX II LT-1a2b3c"}, driver="kef")
HIFI = Speaker(id="sonos:48a6b8112233", name="Hifi", kind="sonos", host="192.168.1.209",
               routes={"connect": "Hifi"}, driver="sonos")


class FakeRegistry:
    def __init__(self, speakers):
        self.speakers = list(speakers)
        self.connect, self.sinks = [], []

    def start(self):
        pass

    def stop(self):
        pass

    def update_connect(self, devices):
        self.connect = devices

    def update_sinks(self, sinks):
        self.sinks = sinks


class FakeDriver:
    def __init__(self, speaker, on_state, caps=("volume", "mute", "dsp")):
        self.speaker, self.on_state, self.caps = speaker, on_state, set(caps)
        self.volumes, self.started, self.stopped = [], False, False
        self.state = SpeakerState(reachable=True)
        self.dsp, self.dsp_sent = [], []

    def dsp_controls(self):
        return list(self.dsp)

    def set_dsp(self, key, value):
        self.dsp_sent.append((key, value))

    @property
    def volume_elsewhere(self):  # as SonosDriver: volume not ours to set
        return "volume" not in self.caps

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def set_volume(self, pct):
        if "volume" not in self.caps:
            raise NotImplementedError(AMP_NOTE)
        self.volumes.append(pct)

    def emit(self, **kw):
        self.state = SpeakerState(reachable=True, **kw)
        self.on_state(self.state)


def make_hub(speakers=(KEF, HIFI), caps=None, events=None):
    made = {}

    def factory(kind):
        def build(speaker, on_state):
            d = FakeDriver(speaker, on_state, caps=(caps or {}).get(kind, ("volume", "mute", "dsp")))
            made[speaker.id] = d
            return d
        return build

    hub = SpeakerHub(lambda speakers: None, registry=FakeRegistry(speakers),
                     driver_factories={"kef": factory("kef"), "sonos": factory("sonos")},
                     on_driver_event=((lambda s, st: events.append((s, st))) if events is not None else None))
    hub._libs_ok = {"kef": True, "sonos": True}
    return hub, made


class FakeConnect:
    def __init__(self):
        self.volumes, self.refreshes = [], []

    def volume(self, pct):
        self.volumes.append(pct)

    def refresh(self, min_age=3.0):
        self.refreshes.append(min_age)


def fake_app(device="LSX II LT-1a2b3c", hub=None):
    model = types.SimpleNamespace(drag={}, snapshot={"device": device}, said=[], volume_frac=0.3)
    model.say = lambda text, secs=1.0: model.said.append(text)
    a = types.SimpleNamespace(model=model, connect=FakeConnect(), connect_mode=True, speakers=hub, prefs={"speakers": {}},
                              _volume_sent=0.0, _volume_settle=0, _demo=False, window=None)
    a._dsp_pending = {}
    a.handoff = types.SimpleNamespace(call=None, destination=lambda: device)
    a.control = types.SimpleNamespace(publish=lambda: None)
    a._nudge_timer = 0
    for name in ("set_volume", "_active_driver", "_settle_volume", "eq_mode", "_speaker_dsp", "set_speaker_dsp"):
        setattr(a, name, getattr(appmod.OmaampApp, name).__get__(a))
    return a


class HubTests(unittest.TestCase):
    def test_driver_starts_lazily_and_once(self):
        hub, made = make_hub()
        self.assertEqual(made, {})
        d = hub.driver(KEF.id)
        self.assertTrue(d.started)
        self.assertIs(hub.driver(KEF.id), d)
        self.assertIsNone(hub.driver("raop:nothing"))

    def test_active_matches_connect_name(self):
        hub, _ = make_hub()
        self.assertEqual(hub.active("LSX II LT-1a2b3c").id, KEF.id)
        self.assertIsNone(hub.active("Kim's iPhone"))

    def test_missing_library_keeps_connect(self):
        hub = SpeakerHub(lambda s: None, registry=FakeRegistry([KEF]))
        with mock.patch.object(libs, "load", return_value=None):
            self.assertFalse(hub.library_ok("kef"))
            self.assertIsNone(hub.driver(KEF.id))
        a = fake_app(hub=hub)
        with mock.patch.object(libs, "load", return_value=None):
            a.set_volume(0.4, final=True)
        self.assertEqual(a.connect.volumes, [40], "no driver: the Web API path as before")

    def test_vanished_speaker_stops_its_driver(self):
        hub, made = make_hub()
        hub.driver(KEF.id)
        hub._speakers_changed([HIFI])
        self.assertTrue(made[KEF.id].stopped)

    def test_driver_event_kicks_one_refresh(self):
        events = []
        hub, made = make_hub(events=events)
        d = hub.driver(KEF.id)
        d.emit(playing=True, track_uri="a")
        d.emit(playing=True, track_uri="a", volume=31)  # volume only: no Connect refresh needed
        d.emit(playing=True, track_uri="b")
        self.assertEqual([(s.id, st.track_uri) for s, st in events], [(KEF.id, "a"), (KEF.id, "b")])

    def test_pushing_only_for_a_reachable_driver_on_the_active_device(self):
        hub, made = make_hub()
        self.assertFalse(hub.pushing("LSX II LT-1a2b3c"), "driver not started yet")
        hub.driver(KEF.id).emit(playing=True)
        self.assertTrue(hub.pushing("LSX II LT-1a2b3c"))
        made[KEF.id].state = SpeakerState(reachable=False)
        self.assertFalse(hub.pushing("LSX II LT-1a2b3c"))
        self.assertFalse(hub.pushing("Kim's iPhone"))


class VolumeRoutingTests(unittest.TestCase):
    def test_volume_goes_to_driver_not_web_api(self):
        hub, made = make_hub()
        a = fake_app(hub=hub)
        a.set_volume(0.4, final=True)
        self.assertEqual(made[KEF.id].volumes, [40])
        self.assertEqual(a.connect.volumes, [])

    def test_amp_volume_flashes_note_and_sends_nothing(self):
        hub, made = make_hub(caps={"sonos": ("transport", "line_in")})
        a = fake_app(device="Hifi", hub=hub)
        a.set_volume(0.6, final=True)
        self.assertEqual(a.connect.volumes, [])
        self.assertEqual(made[HIFI.id].volumes, [])
        self.assertIn("Volume is on your amplifier", a.model.said)

    def test_amp_rule_holds_without_a_driver(self):
        """No Sonos library (or a driver that failed): the Port's volume is still the amplifier's."""
        hub, made = make_hub()
        hub._libs_ok = {"kef": False, "sonos": False}
        a = fake_app(device="Hifi", hub=hub)
        a.set_volume(0.6, final=True)
        self.assertEqual(a.connect.volumes, [])
        self.assertIn("Volume is on your amplifier", a.model.said)
        a.prefs = {"speakers": {HIFI.id: {"control_volume": True}}}
        a.set_volume(0.6, final=True)
        self.assertEqual(a.connect.volumes, [60], "asked for: Spotify Connect may set it")

    def test_other_devices_keep_the_web_api(self):
        hub, _ = make_hub()
        a = fake_app(device="Kim's iPhone", hub=hub)
        a.set_volume(0.5, final=True)
        self.assertEqual(a.connect.volumes, [50])


class EqModeTests(unittest.TestCase):
    def test_eq_mode_speaker(self):
        hub, _ = make_hub()
        a = fake_app(hub=hub)
        hub.driver(KEF.id).dsp = [object()]  # the speaker's settings have been read
        with mock.patch("omaamp.host.name", return_value="desktop"):
            self.assertEqual(a.eq_mode(), "speaker")
            a.model.snapshot["device"] = "Kim's iPhone"
            self.assertEqual(a.eq_mode(), "remote")
            a.model.snapshot["device"] = "desktop"
            with mock.patch("omaamp.host.MAC", False):
                self.assertEqual(a.eq_mode(), "local")

    def test_settings_not_read_yet_is_remote(self):
        """Until the KEF's settings arrive, the EQ shows the remote strip, not an empty speaker view."""
        hub, _ = make_hub()
        a = fake_app(hub=hub)
        with mock.patch("omaamp.host.name", return_value="desktop"):
            self.assertEqual(a.eq_mode(), "remote")

    def test_amp_bridge_without_dsp_is_remote(self):
        hub, _ = make_hub(caps={"sonos": ("transport", "line_in")})
        a = fake_app(device="Hifi", hub=hub)
        with mock.patch("omaamp.host.name", return_value="desktop"):
            self.assertEqual(a.eq_mode(), "remote")

    def test_signal_path_speaker_mode(self):
        self.assertEqual(signalpath.describe("speaker", "LSX II LT-1a2b3c", True, "", "").text,
                         "Spotify Connect → LSX II LT-1a2b3c")


class StandDownTests(unittest.TestCase):
    def connect(self):
        c = Connect(types.SimpleNamespace(blocked_until=0.0, block_reason=""), lambda s: None, lambda e: None,
                    on_screen=lambda: True)
        c.snapshot = {"state": "playing"}
        return c

    def test_pushing_stretches_poll_interval(self):
        c = self.connect()
        self.assertEqual(c.interval(), 6.0)
        self.assertEqual(c.interval(pushing=True), 30.0)
        c.pushing = lambda: True
        self.assertEqual(c.interval(), 30.0)


if __name__ == "__main__":
    unittest.main()
