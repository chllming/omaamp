"""The scene process, seen from the player: frames arrive, crashes are survived, and it gives up politely."""

import sys
import time
import types
import unittest
from unittest import mock
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from gi.repository import GLib  # noqa: E402

from omaamp.scene import client, link  # noqa: E402

GOOD = """
import sys
from omaamp.scene.link import Frames, connection
c, f = connection(int(sys.argv[1])), Frames(int(sys.argv[2]))
c.send(("ready", "fake"))
while True:
    try: _k, slot, s = c.recv()
    except EOFError: break
    f.write(slot, bytes([len(s["events"])]) * 16); c.send(("done", slot, 2, 2, {"kick": 0.5, "burst": 1.0}))
"""
CRASH = GOOD.replace("f.write", "import os; os.abort(); f.write")
SILENT = "import time; time.sleep(60)"
FEED = {"now": 0.0, "bling": 0.5}


def spin(until, seconds=10.0):
    ctx, end = GLib.MainContext.default(), time.monotonic() + seconds
    while not until() and time.monotonic() < end:
        ctx.iteration(False)
        time.sleep(0.002)
    return until()


def scene(script, **kw):
    frames, states = [], []
    s = client.Scene(lambda data, w, h: frames.append((data, w, h)), states.append,
                     argv=[sys.executable, "-W", "ignore", "-c", script], **kw)
    return s, frames, states


class SceneClient(unittest.TestCase):
    def submit(self, s):
        return s.submit(100, 100, 2, (0, 0, 100, 100), 0, dict(FEED))

    def test_frames_arrive_and_only_one_is_in_flight(self):
        s, frames, states = scene(GOOD)
        self.addCleanup(s.stop)
        s.tell("theme", (0, 0, 0))
        self.assertFalse(self.submit(s))  # starts it
        self.assertTrue(spin(lambda: s.ready))
        self.assertTrue(self.submit(s))
        self.assertFalse(self.submit(s))
        self.assertTrue(spin(lambda: frames))
        self.assertEqual(frames[0], (b"\x01" * 16, 2, 2))  # the theme told before it ran
        self.assertEqual((states, s.info["kick"], s.gpu), (["starting", "on"], 0.5, "fake"))

    def test_a_restarted_scene_is_told_cover_colours_and_theme_again(self):
        s, frames, _ = scene(GOOD)
        self.addCleanup(s.stop)
        for event in (("theme", (0, 0, 0)), ("colors", [], True), ("cover", None, True), ("poke", 1.0)):
            s.tell(*event)
        for _ in range(2):
            self.submit(s)
            self.assertTrue(spin(lambda: s.ready))
            self.submit(s)
            self.assertTrue(spin(lambda: frames))
            self.assertEqual(frames.pop()[0][0], 3)
            s.stop()

    def test_a_crash_restarts_then_gives_up_and_can_be_retried(self):
        s, _frames, _ = scene(CRASH)
        self.addCleanup(s.stop)
        for n in range(client.FAILS):
            self.assertEqual(s.state, "off")
            self.submit(s)
            self.assertTrue(spin(lambda: s.ready))
            self.submit(s)
            self.assertTrue(spin(lambda: s.state in ("off", "failed")))
        self.assertEqual(s.state, "failed")
        self.assertFalse(self.submit(s))
        self.assertIsNone(s._proc)
        s.retry()
        self.assertEqual(s.state, "off")

    def test_a_scene_that_never_answers_is_stopped(self):
        now = [0.0]
        s, _frames, _ = scene(SILENT, clock=lambda: now[0])
        self.submit(s)
        proc = s._proc
        now[0] = client.START_S + 1
        s._check()
        self.assertEqual(s.state, "off")
        self.assertIsNotNone(proc.wait(timeout=5))

    def test_an_unwatched_scene_gives_its_memory_back(self):
        now = [0.0]
        s, _frames, _ = scene(GOOD, clock=lambda: now[0])
        self.submit(s)
        self.assertTrue(spin(lambda: s.ready))
        now[0] = client.IDLE_S + 1
        s._check()
        self.assertEqual((s.state, s.memory), ("off", None))

    def test_a_missing_program_does_not_raise(self):
        s, _frames, _ = scene(GOOD)
        s._argv = ["/nonexistent/python"]
        self.submit(s)
        self.assertEqual(s.state, "off")

    def test_scale_keeps_big_windows_inside_the_budget(self):
        self.assertEqual(link.scale_for(310, 1040, 2), 2)
        for w, h in ((1900, 1040), (3840, 2160), (7680, 2160)):
            k = link.scale_for(w, h, 2)
            self.assertLessEqual((round(w * k) + 1) * (round(h * k) + 1) * 4, link.SLOT_BYTES)


class SceneModes(unittest.TestCase):
    def test_mode_names_match_the_flat_visualizer(self):
        from omaamp import scene as pkg
        from omaamp import viz

        self.assertEqual(set(pkg.MODES), set(viz.MODES))

    def test_a_scene_can_start_in_any_mode(self):
        """The worker's first frame is in the saved mode, with no morph from another one before it."""
        from omaamp.devices import libs

        if libs.load("pygfx") is None:
            self.skipTest("pygfx is not installed")
        import wgpu

        if not wgpu.gpu.enumerate_adapters_sync():
            self.skipTest("no GPU")
        from omaamp import viz
        from omaamp.scene import world

        feed = viz.Feed()
        feed.update(10.0, simulate=True)
        state = dict(levels=feed.levels, history=feed.history, wave=feed.wave, bass=feed.bass)
        from omaamp.scene import MODES

        for mode in range(len(MODES)):
            w = world.World(120, 160, 1.0)
            w.go(mode, True)
            self.assertEqual(w.draw(10.0, state).shape, (160, 120, 4), mode)
        with self.assertLogs("rendercanvas", "ERROR"), self.assertRaises(KeyError):
            w.draw(10.1, {})  # an error while drawing is an error, not a frozen picture

    def test_every_mode_draws(self):
        """The real scene, small; skipped where the 3D libraries or a GPU are missing."""
        from omaamp.devices import libs

        if libs.load("pygfx") is None:
            self.skipTest("pygfx is not installed")
        import wgpu

        if not wgpu.gpu.enumerate_adapters_sync():
            self.skipTest("no GPU")
        from omaamp import viz
        from omaamp.scene import classics, world

        w, feed = world.World(120, 160, 1.0), viz.Feed()
        w.set_cover(np.full((8, 8, 4), 200, np.uint8))
        w.frame_on(5, 20, 110, 100)
        t = 10.0
        for mode in (*range(world.MODES), 0, 6, 3, 9, 1):
            w.go(mode)
            for _ in range(8):  # also changes direction in the middle of a morph
                t += 1 / 20
                feed.update(t, simulate=True)
                w.poke()
                img = w.draw(t, dict(levels=feed.levels, history=feed.history, wave=feed.wave, bass=feed.bass))
            self.assertEqual(img.shape, (160, 120, 4))
            self.assertGreater(int(img[..., :3].max()), 60, mode)
            self.assertAlmostEqual(float(w.wall.sum()), 1.0, places=6)
            self.assertTrue(np.allclose(w.wbox.sum(0), 1.0))
        self.assertEqual(w.classics.weight.shape[0], len(classics.DOTTED))

    def test_the_chill_scenes_ignore_every_beat(self):
        from omaamp.devices import libs

        if libs.load("pygfx") is None:
            self.skipTest("pygfx is not installed")
        import wgpu

        if not wgpu.gpu.enumerate_adapters_sync():
            self.skipTest("no GPU")
        from omaamp.scene import MODES, calm, world

        self.assertEqual([MODES[m] for m in calm.CHILL], ["lights", "tide", "halo", "lanterns"])
        w = world.World(64, 80, 1.0)
        cover = np.full((8, 8, 4), 200, np.uint8)
        t, loudest = 10.0, 0.0
        for mode in calm.CHILL:
            w.go(mode, True)
            w.draw(t, dict(levels=np.zeros(64), history=np.zeros((96, 64)), wave=np.zeros(256), bass=0.0))
            before = w.lv.copy()
            for k in range(12):  # a hard beat every other frame, a new song and a click
                t += 1 / 30
                level = float(k % 2)
                if k == 4:
                    w.set_cover(cover)
                    w.poke()
                w.draw(t, dict(levels=np.full(64, level), history=np.full((96, 64), level), wave=np.zeros(256), bass=level))
                loudest = max(loudest, w.kick, w.flash, float(w.life.max()))
            self.assertEqual(w.calm, 1.0)
            self.assertLess(np.abs(w.lv - before).max(), 0.3, mode)  # 0.4 s of it hardly shows
            self.assertFalse(w.beam.visible)
        self.assertEqual(loudest, 0.0)

    def test_every_mode_has_a_flat_stand_in_and_a_name(self):
        from omaamp import viz

        for mode in viz.MODES:
            self.assertTrue(hasattr(viz.Renderer, "_" + viz.FLAT.get(mode, mode)), mode)
            self.assertIn(mode, viz.MODE_LABELS)

    def test_the_scroller_writes_the_song(self):
        from omaamp.app import scroller_text
        from omaamp.window import letters

        line = scroller_text({"title": "Travelling", "artist": "Hypno", "album": "1997", "year": 1997})
        self.assertTrue(line.startswith("TRAVELLING  *  HYPNO  *  1997 (1997)  *  "))
        self.assertTrue(scroller_text({}))
        short, long = letters("AB", "monospace"), letters("AB ÅÇ jq", "monospace")
        self.assertEqual((short.shape[0], long.shape[0]), (16, 16))
        self.assertGreater(long.shape[1], short.shape[1])
        self.assertGreater(int(short.max()), 200)


class AheadTests(unittest.TestCase):
    """The Mac's way of copying pictures out: always the one before, except after a pause or a new size."""

    def setUp(self):
        try:
            from omaamp.devices import libs
            libs.load("pygfx")
            from omaamp.scene import world
        except ImportError as exc:
            self.skipTest(str(exc))
        self.world, self.now = world, 0.0

        class Action:
            def __init__(self, texture, params):
                self.texture, self.buffer = texture, None

            def set_buffer(self, buffer):
                self.buffer = buffer

            def cancel(self):
                self.buffer = None

            def resolve(self):
                return {"method": "bitmap", "data": np.full((*self.texture.size[1::-1], 4), self.buffer[0])}

        class Downloader:
            def __init__(self, device, usage):
                self._device, self._buffer_usage = device, usage

            def _get_awaitable_for_download(self, texture, params=None):
                self._buffer, self._action = [texture.n], Action(texture, params)
                self._awaitable = types.SimpleNamespace(sync_wait=lambda: None)

        self.ahead = world.Ahead(Downloader(None, 0))
        p = mock.patch.object(world.time, "monotonic", lambda: self.now)
        p.start()
        self.addCleanup(p.stop)

    def ask(self, n, at, size=(4, 3)):
        self.now = at
        got = self.ahead.do_sync_download(types.SimpleNamespace(n=n, size=(*size, 1)), {})
        method = got.pop("method")  # as the canvas does
        self.assertEqual((method, got["data"].shape[:2]), ("bitmap", size[::-1]))
        return int(got["data"][0, 0, 0])

    def test_one_frame_behind_while_it_flows(self):
        self.assertEqual([self.ask(n, 1 + n / 60) for n in range(5)], [0, 0, 1, 2, 3])

    def test_a_late_request_and_a_new_size_get_the_picture_of_now(self):
        for n in range(3):
            self.ask(n, 1 + n / 60)
        self.assertEqual(self.ask(9, 5.0), 9)
        self.assertEqual(self.ask(10, 5.01, (6, 2)), 10)
        self.assertEqual(self.ask(11, 5.02, (6, 2)), 10)


if __name__ == "__main__":
    unittest.main()
