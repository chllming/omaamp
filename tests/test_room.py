"""The scene hears the room: what counts as music, which microphone, and when it is open."""

import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from omaamp import room, viz  # noqa: E402
from omaamp.analyzer import HOP, RATE  # noqa: E402
from window import build  # noqa: E402

S = 8
T = np.arange(S * RATE) / RATE
RNG = np.random.default_rng(1)


def band(noise, low, high):
    f, spec = np.fft.rfftfreq(len(noise), 1 / RATE), np.fft.rfft(noise)
    out = np.fft.irfft(spec * ((f > low) & (f < high)), len(noise))
    return out / np.abs(out).max()


HISS = 0.002 * RNG.normal(size=len(T))
FAN = HISS + 0.004 * band(RNG.normal(size=len(T)), 30, 400)
BEAT = T * 122 / 60
KICK = np.exp(-(BEAT % 1) * 9) * np.sin(2 * np.pi * 55 * T)
HAT = np.exp(-((BEAT * 2) % 1) * 14) * band(RNG.normal(size=len(T)), 5000, 9000)
CHORD = (0.6 + 0.4 * np.sin(2 * np.pi * 0.4 * T)) * sum(np.sin(2 * np.pi * f * T) for f in (220, 277, 330)) / 3
SONG = 0.08 * KICK + 0.02 * HAT + 0.03 * CHORD
# a voice: syllables of uneven length and pitch, nothing below 110 Hz
EDGES = np.cumsum(RNG.uniform(0.09, 0.42, 60))
SYLLABLE = np.searchsorted(EDGES, T)
PITCH = RNG.uniform(115, 180, 61)[SYLLABLE]
LOUD = (RNG.random(61) > 0.3)[SYLLABLE] * RNG.uniform(0.4, 1, 61)[SYLLABLE]
SOFT = np.convolve(LOUD, np.hanning(2400) / 1200, "same")
VOICE = 0.05 * SOFT * sum(np.sin(k * np.cumsum(PITCH) * 2 * np.pi / RATE) / k for k in range(1, 12))
TYPING = np.zeros(len(T))
for at in np.cumsum(RNG.uniform(0.06, 0.35, 40)):
    i = int(at * RATE)
    if i + 480 < len(T):
        TYPING[i:i + 480] += 0.1 * RNG.normal(size=480) * np.hanning(480)
TYPING = band(TYPING, 700, 12000) * 0.05


def hear(sound):
    """Play ``sound`` into a Room as if it had just come in, up to this moment."""
    r = room.Room()
    r._proc = SimpleNamespace(poll=lambda: None)
    hops = len(sound) // HOP
    now = time.monotonic() - hops * HOP / RATE
    for k in range(hops):
        now += HOP / RATE
        part = sound[k * HOP:(k + 1) * HOP].astype(np.float32)
        r.hop(np.stack([part, part], 1), now, HOP / RATE)
    return r


class Listening(unittest.TestCase):
    def test_music_is_heard_loud_soft_and_from_a_speaker_without_bass(self):
        for name, sound in (("loud", SONG), ("soft", SONG * 0.15), ("tiny speaker", SONG - 0.08 * KICK
                            + 0.05 * np.exp(-(BEAT % 1) * 9) * band(RNG.normal(size=len(T)), 300, 3000))):
            self.assertTrue(hear(sound + HISS).hears_music(), name)

    def test_a_fan_a_voice_and_typing_are_not_music(self):
        for name, sound in (("hiss", HISS), ("fan", FAN), ("voice", VOICE + FAN), ("loud voice", 3 * VOICE + HISS),
                            ("typing", TYPING + FAN)):
            self.assertFalse(hear(sound).hears_music(), name)

    def test_music_under_a_voice_is_still_music(self):
        self.assertTrue(hear(SONG + VOICE + HISS).hears_music())

    def test_digital_silence_means_a_sleeping_microphone(self):
        self.assertTrue(hear(np.zeros(len(T))).dead())
        self.assertFalse(hear(HISS * 0.1).dead())

    def test_the_scene_follows_the_beat_in_the_room_and_ignores_the_eq(self):
        r, feed = hear(SONG + FAN), viz.Feed()
        feed.set_eq([12.0] * 10, True)
        feed.update(1.0, analyzer=r, room=True)
        self.assertEqual(feed.source, "room")
        self.assertTrue(np.array_equal(feed.spec, feed.pre))

    def test_a_quiet_room_fills_the_scene_at_once_after_the_loud_simulation(self):
        r, feed = hear(SONG * 0.1 + HISS), viz.Feed()
        t = 0.0
        for k in range(120):
            t += 1 / 60
            feed.update(t, simulate=True)
        for k in range(20):
            t += 1 / 60
            feed.update(t, analyzer=r, room=True)
        self.assertGreater(float(feed.levels.max()), 0.6)


class Choosing(unittest.TestCase):
    SOURCES = [{"name": "alsa_output.x.monitor", "description": "Monitor of X"},
               {"name": "bluez_input.84_17", "description": "Headset"},
               {"name": "alsa_input.muted", "description": "Muted", "mute": True},
               {"name": "alsa_input.cam", "description": "Camera"}, {"name": "alsa_input.rode", "description": "RODE"}]

    def test_monitors_headsets_and_muted_ones_are_left_out_and_the_default_is_first(self):
        with mock.patch("omaamp.outputs._pactl", lambda *a: {"default_source_name": "alsa_input.rode"}
                        if a == ("info",) else self.SOURCES):
            self.assertEqual([m.description for m in room.mics()], ["RODE", "Camera"])

    def test_the_users_choice_wins_and_silent_ones_are_skipped(self):
        found = [room.Mic("a", "A"), room.Mic("b", "B")]
        self.assertEqual(room.choose(found).name, "a")
        self.assertEqual(room.choose(found, "b").name, "b")
        self.assertEqual(room.choose(found, "gone", {"a"}).name, "b")
        self.assertIsNone(room.choose(found, "", {"a", "b"}))


class WhenItIsOpen(unittest.TestCase):
    def setUp(self):
        self.app = app = build()
        app._demo = False
        p = mock.patch.object(type(app), "connect_mode", True)
        p.start()
        self.addCleanup(p.stop)
        app.connect_on_screen = lambda: self.seen
        self.seen, self.where = True, "remote"
        app.eq_mode = lambda: self.where
        self.log = []
        fake = SimpleNamespace(running=False, _target="", dead=lambda now=None: False, hears_music=lambda now=None: False)

        def start(name):
            fake.running, fake._target = True, name
            self.log.append(name)

        fake.start, fake.stop = start, lambda: setattr(fake, "running", False)
        self.room = app.room = fake
        p = mock.patch.object(room, "mics", lambda: [room.Mic("rode", "RODE"), room.Mic("cam", "Camera")])
        p.start()
        self.addCleanup(p.stop)

    def step(self, later=0.0):
        self.app._sync_room(time.monotonic() + later)

    def test_never_before_the_user_said_yes(self):
        self.assertEqual(self.app.prefs["room"], "ask")
        self.step()
        self.app.set_room("off")
        self.step()
        self.assertEqual(self.log, [])
        self.app.set_room("on")
        self.step()
        self.assertEqual(self.log, ["rode"])

    def test_closed_when_paused_hidden_playing_here_or_switched_off(self):
        self.app.set_room("on")
        for change in (lambda: self.app.model.apply({**self.app.model.snapshot, "state": "paused"}),
                       lambda: setattr(self, "seen", False), lambda: setattr(self, "where", "local")):
            self.app.model.apply({**self.app.model.snapshot, "state": "playing"})
            self.seen, self.where, self.app._room_checked = True, "remote", 0.0
            self.step()
            self.assertTrue(self.room.running)
            change()
            self.step(1.0)
            self.assertTrue(self.room.running, "not between two songs")
            self.step(3.0)
            self.assertFalse(self.room.running)
        self.app.model.apply({**self.app.model.snapshot, "state": "playing"})
        self.where, self.app._room_checked = "remote", 0.0
        self.step()
        self.app.set_room("off")
        self.assertFalse(self.room.running)

    def test_a_silent_microphone_makes_way_for_the_next(self):
        self.app.set_room("on")
        self.step()
        self.room.dead = lambda now=None: self.room._target == "rode"
        self.step()
        self.assertEqual(self.log, ["rode", "cam"])

    def test_the_stage_offers_it_only_while_simulating(self):
        stage = self.app.window.stage
        self.app.feed.source = "sim"
        stage.tick()
        self.assertTrue(stage.ask.get_visible())
        self.app.set_room("off")
        self.app.model.flash_until = 0
        stage.tick()
        self.assertFalse(stage.ask.get_visible())


if __name__ == "__main__":
    unittest.main()
