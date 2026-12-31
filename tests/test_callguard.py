"""Tests for the call guard's pause/resume decisions (no PipeWire needed)."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from omaamp.callguard import END_DEBOUNCE, START_DEBOUNCE, Capture, Guard  # noqa: E402

MIC = [Capture(app="Chromium input", binary="chromium", source="alsa_input.usb-mic")]


class GuardTests(unittest.TestCase):
    def run_until(self, guard, t0, seconds, captures, playing, autopause=True, autoresume=True):
        actions = []
        t = t0
        while t <= t0 + seconds:
            a = guard.step(t, captures, playing, autopause, autoresume)
            if a:
                actions.append(a)
            t += 0.5
        return actions, t

    def test_pauses_after_debounce_and_resumes_after_call(self):
        g = Guard()
        actions, t = self.run_until(g, 0, START_DEBOUNCE + 0.5, MIC, playing=True)
        self.assertEqual(actions, ["pause"])
        self.assertTrue(g.in_call and g.paused_by_us)
        self.assertEqual(g.app, "Chromium input")
        actions, t = self.run_until(g, t, END_DEBOUNCE + 0.5, [], playing=False)
        self.assertEqual(actions, ["play"])
        self.assertFalse(g.in_call or g.paused_by_us)

    def test_brief_capture_is_ignored(self):
        g = Guard()
        actions, t = self.run_until(g, 0, START_DEBOUNCE - 0.6, MIC, playing=True)
        self.assertEqual(actions, [])
        actions, _ = self.run_until(g, t, 2, [], playing=True)
        self.assertEqual(actions, [])
        self.assertFalse(g.in_call)

    def test_never_resumes_music_it_did_not_pause(self):
        g = Guard()
        actions, t = self.run_until(g, 0, START_DEBOUNCE + 1, MIC, playing=False)
        self.assertEqual(actions, [])
        self.assertTrue(g.in_call and not g.paused_by_us)
        actions, _ = self.run_until(g, t, END_DEBOUNCE + 1, [], playing=False)
        self.assertEqual(actions, [])

    def test_open_mic_does_not_keep_pausing(self):
        g = Guard()
        actions, t = self.run_until(g, 0, 30, MIC, playing=True)
        self.assertEqual(actions, ["pause"])  # once, at the start of the call

    def test_disabled_autopause_and_autoresume(self):
        g = Guard()
        actions, t = self.run_until(g, 0, START_DEBOUNCE + 1, MIC, playing=True, autopause=False)
        self.assertEqual(actions, [])
        g = Guard()
        actions, t = self.run_until(g, 0, START_DEBOUNCE + 1, MIC, playing=True)
        actions, _ = self.run_until(g, t, END_DEBOUNCE + 1, [], playing=False, autoresume=False)
        self.assertEqual(actions, [])

    def test_short_gap_does_not_end_the_call(self):
        g = Guard()
        _, t = self.run_until(g, 0, START_DEBOUNCE + 1, MIC, playing=True)
        actions, t = self.run_until(g, t, END_DEBOUNCE - 1.5, [], playing=False)
        self.assertEqual(actions, [])
        self.assertTrue(g.in_call)
        actions, _ = self.run_until(g, t, 2, MIC, playing=False)
        self.assertEqual(actions, [])
        self.assertTrue(g.paused_by_us)


if __name__ == "__main__":
    unittest.main()
