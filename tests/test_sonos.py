"""Sonos driver: the Port as a bridge into the hi-fi amplifier.

Polls over the LAN (ufw blocks UPnP event callbacks here), leaves volume to the amplifier
unless the user asks Omaamp to control it, and plays Spotify links on the Sonos itself.
"""

import json
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gi.repository import GLib  # noqa: E402

from omaamp.devices.base import Speaker  # noqa: E402
from omaamp.devices.sonos import AMP_NOTE, SonosDriver  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "speakers"
HIFI = Speaker(id="sonos:48a6b8112233", name="Hifi", kind="sonos", host="192.168.1.209", driver="sonos")


def pump_until(cond, timeout=2.0):
    ctx = GLib.MainContext.default()
    end = time.monotonic() + timeout
    while time.monotonic() < end and not cond():
        while ctx.pending():
            ctx.iteration(False)
        time.sleep(0.005)
    return cond()


class FakeSoCo:
    def __init__(self, fixed=None, fail=0):
        st = json.loads((FIX / "sonos_state.json").read_text())
        self.volume, self.mute, self.bass, self.treble = st["volume"], st["mute"], st["bass"], st["treble"]
        self.loudness = st["loudness"]
        self.fixed_volume = st["fixed_volume"] if fixed is None else fixed
        self.is_playing_line_in = st["is_playing_line_in"]
        self._transport, self._track = st["transport"], st["track"]
        self.calls = []
        self.fail = fail

    def _maybe_fail(self):
        if self.fail:
            self.fail -= 1
            raise OSError("Sonos unreachable")

    def get_current_transport_info(self):
        self._maybe_fail()
        return self._transport

    def get_current_track_info(self):
        return self._track

    def play(self):
        self.calls.append("play")

    def pause(self):
        self.calls.append("pause")

    def next(self):
        self.calls.append("next")

    def previous(self):
        self.calls.append("previous")

    def play_from_queue(self, index):
        self.calls.append(("play_from_queue", index))

    def switch_to_line_in(self):
        self.calls.append("line_in")


class FakeShareLink:
    def __init__(self, dev):
        self.dev = dev

    def add_share_link_to_queue(self, uri):
        self.dev.calls.append(("add_share_link_to_queue", uri))
        return 31


class SonosDriverTests(unittest.TestCase):
    def setUp(self):
        self.states = []
        self.drivers = []

    def tearDown(self):
        for d in self.drivers:
            d.stop()

    def make(self, dev, control_volume=False):
        d = SonosDriver(HIFI, self.states.append, soco_factory=lambda ip: dev, share_link_factory=FakeShareLink,
                        control_volume=control_volume, autopoll=False)
        self.drivers.append(d)
        d.start()
        d.poll_now()
        self.assertTrue(pump_until(lambda: self.states))
        return d

    def test_poll_becomes_state(self):
        d = self.make(FakeSoCo())
        st = self.states[-1]
        self.assertTrue(st.reachable)
        self.assertFalse(st.playing)  # PAUSED_PLAYBACK in the recording
        self.assertEqual(st.volume, 30)
        self.assertEqual(st.source, "network")
        self.assertEqual(st.note, AMP_NOTE)
        self.assertEqual(AMP_NOTE, "Volume on your amplifier")
        self.assertEqual(d.caps, {"transport", "group", "line_in", "source"})

    def test_fixed_line_out_disables_volume(self):
        dev = FakeSoCo(fixed=True)
        d = self.make(dev, control_volume=True)  # even when asked: Fixed means the Port ignores volume
        self.assertTrue(self.states[-1].fixed_volume)
        self.assertNotIn("volume", d.caps)
        self.assertNotIn("dsp", d.caps)
        with self.assertRaises(NotImplementedError):
            d.set_volume(40)
        self.assertEqual(dev.volume, 30, "never sent")
        self.assertEqual(d.dsp_controls(), [])
        self.assertTrue(d.volume_elsewhere, "the app says 'Volume is on your amplifier' instead of a Web API call")

    def test_variable_but_not_asked_leaves_volume_to_the_amp(self):
        d = self.make(FakeSoCo(fixed=False))
        self.assertTrue(d.volume_elsewhere, "not asked: the amplifier has it")
        self.assertNotIn("volume", d.caps)

    def test_control_volume_when_asked_and_variable(self):
        dev = FakeSoCo(fixed=False)
        d = self.make(dev, control_volume=True)
        self.assertTrue({"volume", "mute", "dsp"} <= d.caps)
        self.assertFalse(d.volume_elsewhere)
        self.assertEqual(self.states[-1].note, "")
        d.set_volume(40)
        self.assertTrue(pump_until(lambda: dev.volume == 40))
        keys = [c.key for c in d.dsp_controls()]
        self.assertEqual(keys, ["bass", "treble", "loudness"])

    def test_play_spotify_queues_then_plays(self):
        dev = FakeSoCo()
        d = self.make(dev)
        d.play_spotify("spotify:track:0VjIjW4GlUZAMYd2vXMi3b")
        self.assertTrue(pump_until(lambda: len(dev.calls) >= 2))
        self.assertEqual(dev.calls[:2], [("add_share_link_to_queue", "spotify:track:0VjIjW4GlUZAMYd2vXMi3b"),
                                         ("play_from_queue", 30)])

    def test_transport_and_line_in(self):
        dev = FakeSoCo()
        d = self.make(dev)
        d.play()
        d.pause()
        d.next()
        d.previous()
        d.set_source("line_in")
        self.assertTrue(pump_until(lambda: len(dev.calls) >= 5))
        self.assertEqual(dev.calls[:5], ["play", "pause", "next", "previous", "line_in"])

    def test_poll_failure_backs_off(self):
        dev = FakeSoCo(fail=2)
        d = SonosDriver(HIFI, self.states.append, soco_factory=lambda ip: dev, share_link_factory=FakeShareLink,
                        autopoll=False)
        self.drivers.append(d)
        d.start()
        delays = []
        for _ in range(3):
            n = len(self.states)
            delays.append(d.poll_now())
            self.assertTrue(pump_until(lambda: len(self.states) > n))
        self.assertFalse(self.states[0].reachable)
        self.assertEqual(self.states[0].note, "Not reachable")
        self.assertTrue(self.states[2].reachable)
        self.assertEqual(d.last_delay_history[:3], [2, 5, 15.0])

    def test_active_speaker_polls_faster(self):
        d = SonosDriver(HIFI, self.states.append, soco_factory=lambda ip: FakeSoCo(), autopoll=False)
        self.assertEqual(d.interval(), 15.0)
        d.active = True
        self.assertEqual(d.interval(), 2.0)



class PollTimerTests(unittest.TestCase):
    def test_overlapping_reads_leave_one_poll_timer(self):
        """A command's read and a timed read finishing together must not start a second polling chain."""
        from unittest import mock
        from omaamp.devices import sonos as sonosmod
        ids, removed = iter(range(100, 200)), []
        fake = mock.Mock()
        fake.timeout_add.side_effect = lambda ms, fn: next(ids)
        fake.source_remove.side_effect = removed.append
        d = SonosDriver(HIFI, lambda st: None, soco_factory=lambda ip: FakeSoCo(), autopoll=True)
        d._pool = object()  # started; the reads below are delivered by hand
        raw = json.loads((FIX / "sonos_state.json").read_text())
        value = {"transport": raw["transport"], "track": raw["track"], "volume": 30, "mute": False,
                 "fixed_volume": False, "line_in": False, "bass": 0, "treble": 0, "loudness": True}
        with mock.patch.object(sonosmod, "GLib", fake):
            d._polled(value, True)
            first = d._timer
            d._polled(value, True)
        self.assertEqual(removed, [first], "the earlier timer is cancelled")
        self.assertNotEqual(d._timer, first)


if __name__ == "__main__":
    unittest.main()
