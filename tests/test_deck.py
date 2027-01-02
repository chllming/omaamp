"""Now playing, stage, equalizer, speaker settings, layouts, keys, and an idle window that stays idle."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from gi.repository import Gdk, Gtk  # noqa: E402

from omaamp import deck, model  # noqa: E402
from omaamp.devices.driver import DspControl  # noqa: E402
from omaamp.song import SongPage, album_page, next_tracks  # noqa: E402
from window import build  # noqa: E402


def kef_controls(desk=False, treble=0.0):
    def steps(lo, hi, st):
        return [round(lo + i * st, 2) for i in range(int(round((hi - lo) / st)) + 1)]

    return [
        DspControl("desk_mode", "Desk mode", "toggle", [False, True], desk, default=False),
        DspControl("desk_mode_setting", "Desk", "steps", steps(-10, 0, 0.5), -3.0, "dB", default=-3.0),
        DspControl("treble", "Treble", "steps", steps(-3, 3, 0.25), treble, "dB", default=0.0),
        DspControl("bass_extension", "Bass extension", "steps", ["less", "standard", "extra"], "standard",
                   default="standard"),
        DspControl("balance", "Balance", "steps", list(range(-30, 31)), 0, default=0),
        DspControl("high_pass_freq", "High-pass at", "steps", list(range(50, 125, 5)), 95, "Hz", default=95),
    ]


class Windowed(unittest.TestCase):
    def setUp(self):
        self.app = build()
        self.win = self.app.window
        self.addCleanup(self.win.destroy)

    def eq(self, mode, **more):
        state = {"bands": [0.0] * 10, "preamp": 0.0, "on": True, "preset": "Flat", "mode": mode, "target": "",
                 "clip": False, "headroom": 0.0, **more}
        self.app.eq_mode, self.app.eq_state = (lambda: mode), (lambda: state)
        self.win.eq.tick()
        return self.win.eq


class Equalizer(Windowed):
    def test_bands_only_where_the_eq_acts_and_one_line_when_music_plays_elsewhere(self):
        eq = self.eq("local")
        full = eq.wanted_height()
        self.assertTrue(eq.bands.get_visible())
        eq = self.eq("remote", target="Kitchen")
        self.assertFalse(eq.bands.get_visible())
        self.assertTrue(eq.here.get_visible())
        self.assertIn("Kitchen", eq.note.get_text())
        self.assertLess(eq.wanted_height(), full / 3)

    def test_the_speakers_own_settings(self):
        sent = []
        self.app.set_speaker_dsp = lambda key, value: sent.append((key, value))
        eq = self.eq("speaker", target="LSX", dsp=kef_controls(treble=1.5))
        self.assertEqual(list(eq.rows), [c.key for c in kef_controls()])
        self.assertGreaterEqual(eq.wanted_height(), 6 * deck.EQ_LINE_H + deck.EQ_HEAD_H)
        eq.rows["desk_mode"].toggle.emit("clicked")
        eq.rows["bass_extension"].nudge(-1)
        eq.rows["treble"].reset()
        self.assertEqual(sent, [("desk_mode", True), ("bass_extension", "extra"), ("treble", 0.0)])

    def test_a_drag_previews_and_the_speaker_hears_it_once(self):
        sent = []
        self.app.set_speaker_dsp = lambda key, value: sent.append((key, value))
        row = self.eq("speaker", dsp=kef_controls()).rows["treble"]
        row.track.get_width = lambda: 100
        for x in (60, 80, 140):
            row._to(x)
        self.assertEqual((sent, row.value.get_text()), ([], "+3 dB"))
        row._end()
        self.assertEqual(sent, [("treble", 3.0)])

    def test_a_confirmed_value_updates_the_row_without_rebuilding_it(self):
        eq = self.eq("speaker", dsp=kef_controls())
        row = eq.rows["treble"]
        self.eq("speaker", dsp=kef_controls(treble=-1.0))
        self.assertIs(eq.rows["treble"], row)
        self.assertEqual(row.value.get_text(), "-1 dB")

    def test_settings_read_like_the_speakers_own_app(self):
        control = {c.key: c for c in kef_controls()}
        self.assertEqual([deck.setting_text(control[k]) for k in ("balance", "high_pass_freq", "bass_extension")],
                         ["centre", "95 Hz", "standard"])


class Playing(Windowed):
    def test_two_quiet_ticks_change_nothing(self):
        """An idle or paused player must not wake the compositor 30 times a second."""
        self.app.model.apply({**self.app.model.snapshot, "state": "paused"})
        self.app.rendering = True  # tick although the test window is not mapped
        for _ in range(2):
            self.win.tick()
        changed = []

        def watch(widget):
            if isinstance(widget, (Gtk.Label, Gtk.Button)):
                widget.connect("notify::label", lambda w, _p: changed.append(w.get_label()))
            child = widget.get_first_child()
            while child:
                watch(child)
                child = child.get_next_sibling()

        watch(self.win.tiles)
        with patch.object(deck.Seek, "queue_draw") as seek, patch.object(deck.Volume, "queue_draw") as volume:
            for _ in range(5):
                self.win.tick()
        self.assertEqual((changed, seek.call_count, volume.call_count), ([], 0, 0))
        self.assertFalse(self.win.wants_frames(), "nothing moves: no frames")

    def test_the_heading_explains_an_empty_player(self):
        self.app.model.apply({})
        self.assertIn("connecting", self.win.now.heading()[1])
        self.app.model.apply({"state": "stopped"})
        self.assertIn("/ to search", self.win.now.heading()[1])
        self.app.api.connected = False
        self.assertIn("connect Spotify", self.win.now.heading()[1])

    def test_the_stage_says_when_the_music_is_simulated(self):
        self.app.feed.source = "sim"
        self.assertIn("simulated", self.win.stage.note())

    def test_the_title_resolves_and_ends_as_itself(self):
        self.assertEqual(deck.decoded("Signal Fire", 9.0, 3), "Signal Fire")
        self.assertEqual(len(deck.decoded("Signal Fire", 0.2, 3)), 11)


class Layouts(Windowed):
    def test_full_scene_and_back_to_what_was_there(self):
        for start in ("tiles", "mini"):
            self.app.set_layout_preset(start)
            self.app.toggle_focus()
            self.assertEqual(self.app.layout_preset(), "full")
            self.app.toggle_focus()
            self.assertEqual(self.app.layout_preset(), start)

    def test_asking_for_a_tile_leaves_the_full_scene(self):
        self.app.set_layout_preset("full")
        self.app.toggle_eq()
        self.assertTrue(self.app.panel_visible("eq"))
        self.app.set_layout_preset("full")
        self.app.open_search()
        self.assertTrue(self.app.panel_visible("pl"))

    def test_every_key_in_the_overview_is_a_real_key(self):
        keys = self.app._keys()
        names = {"space": "space", "enter": "return", "←": "left", "→": "right"}
        for text, what in deck.KEYS:
            if text in ("drag", "esc", "ctrl q", "1 – 4", "tab"):  # tab: tested below
                continue
            for key in text.split():
                self.assertIn(names.get(key, key), keys, what)

    def test_tab_changes_the_kind_of_result_from_the_box_and_from_the_list(self):
        pl, press = self.win.pl, lambda key: self.app.on_key(None, key, 0, Gdk.ModifierType(0))
        self.win.get_focus = lambda: None
        self.assertFalse(press(Gdk.KEY_Tab), "without a search it moves the focus")
        pl.search.set_text("neon")
        self.assertTrue(press(Gdk.KEY_Tab))
        self.assertEqual(pl.facet, "songs")
        self.win.get_focus = lambda: pl.search.get_first_child()
        self.assertTrue(press(Gdk.KEY_ISO_Left_Tab))
        self.assertEqual(pl.facet, "all")

    def test_typing_in_the_search_box_is_not_a_shortcut(self):
        self.win.get_focus = lambda: self.win.pl.search.get_first_child()
        with patch.object(self.app, "action") as action:
            self.assertFalse(self.app.on_key(None, Gdk.KEY_n, 0, Gdk.ModifierType(0)))
            self.win.get_focus = lambda: None
            self.assertTrue(self.app.on_key(None, Gdk.KEY_n, 0, Gdk.ModifierType(0)))
        action.assert_called_once_with("next")

    def test_a_repeated_pointer_position_does_not_wake_the_full_scene(self):
        self.win.woke = Mock()
        for x in (5, 5, 6):
            self.win.tiles._motion(None, x, 5)
        self.assertEqual(self.win.woke.call_count, 2)


class Scenes(Windowed):
    def test_automatic_scenes_do_not_overwrite_the_saved_one(self):
        self.app.set_viz_mode("orbit")
        self.app.auto_scene()
        self.assertNotEqual(self.app.viz_mode(), "orbit")
        self.assertEqual(self.app.prefs["viz_mode"], "orbit")
        self.app.set_viz_mode("wave")
        self.assertEqual(self.app.viz_mode(), "wave")

    def test_a_beat_changes_the_scene_only_when_asked_and_not_too_soon(self):
        kick = patch.object(type(self.win), "kick", 1.0)
        kick.start()
        self.addCleanup(kick.stop)
        self.win._change_scene(0.0)
        self.win._change_scene(15.0)
        self.assertEqual(self.app.viz_mode(), "bars")
        self.app.prefs["scene_auto"] = True
        self.win._change_scene(5.0)
        self.assertEqual(self.app.viz_mode(), "bars")
        self.win._change_scene(15.0)
        self.assertNotEqual(self.app.viz_mode(), "bars")

    def test_z_goes_between_the_last_party_scene_and_the_last_chill_one(self):
        app = self.app
        app.set_viz_mode("twister")
        app.toggle_chill()
        self.assertTrue(app.chill)
        app.set_viz_mode("halo")
        app.toggle_chill()
        self.assertEqual(app.viz_mode(), "twister")
        app.toggle_chill()
        self.assertEqual(app.viz_mode(), "halo")
        app.set_viz_mode("off")
        app.toggle_chill()
        self.assertEqual(app.viz_mode(), "halo")
        self.assertIs(app._keys()["z"].__func__, type(app).toggle_chill)

    def test_b_goes_to_the_last_concert_and_z_comes_back_to_it(self):
        app = self.app
        app.set_viz_mode("twister")
        app.toggle_concert()
        self.assertEqual((app.viz_mode(), app.concert), ("club", True))
        app.set_viz_mode("stadium")
        app.toggle_chill()
        self.assertTrue(app.chill)
        app.toggle_chill()
        self.assertEqual(app.viz_mode(), "stadium")
        app.toggle_concert()
        self.assertEqual(app.viz_mode(), "twister")
        app.toggle_concert()
        self.assertEqual(app.viz_mode(), "stadium")
        self.assertIs(app._keys()["b"].__func__, type(app).toggle_concert)

    def test_a_concert_stays_a_minute_when_scenes_change_by_themselves(self):
        kick = patch.object(type(self.win), "kick", 1.0)
        kick.start()
        self.addCleanup(kick.stop)
        self.app.set_viz_mode("club")
        self.app.prefs["scene_auto"] = True
        for now in (0.0, 25.0, 55.0):
            self.win._change_scene(now)
            self.assertEqual(self.app.viz_mode(), "club")
        self.win._change_scene(61.0)
        self.assertEqual(self.app.viz_mode(), "rock")

    def test_v_and_the_automatic_change_stay_in_the_family(self):
        from omaamp import viz

        for kin in viz.FAMILIES.values():
            self.app.set_viz_mode(kin[0])
            seen = []
            for _ in kin:
                seen.append(self.app.viz_mode())
                self.app.cycle_vis()
            self.assertEqual(seen, kin)
            self.assertEqual(self.app.viz_mode(), kin[0])
            self.app.auto_scene()
            self.assertEqual(self.app.viz_mode(), kin[1])

    def test_chill_scenes_change_after_minutes_and_not_on_a_beat(self):
        kick = patch.object(type(self.win), "kick", 1.0)
        kick.start()
        self.addCleanup(kick.stop)
        self.app.set_viz_mode("tide")
        self.app.prefs["scene_auto"] = True
        for now in (0.0, 20.0, 120.0):
            self.win._change_scene(now)
            self.assertEqual(self.app.viz_mode(), "tide")
        self.win._change_scene(200.0)
        self.assertEqual(self.app.viz_mode(), "halo")

    def test_half_the_pictures_are_drawn_but_always_the_first(self):
        win, drawn = self.win, []
        win.advance = lambda now, dt: drawn.append(now)
        clock = SimpleNamespace(get_frame_time=lambda: int(at * 1e6))
        for mode, fps, least, most in (("bars", 60, 60, 60), ("bars", 30, 29, 31), ("halo", 60, 29, 31)):
            self.app.set_viz_mode(mode)
            self.app.prefs["scene_fps"] = fps
            win._drawn = 0.0
            drawn.clear()
            for k in range(60):
                at = 100 + k / 60
                win._frame(None, clock)
                self.assertTrue(drawn, mode)
            self.assertTrue(least <= len(drawn) <= most, (mode, fps, len(drawn)))

    def test_the_meters_are_slow_in_the_chill_scenes_only(self):
        app, win = self.app, self.win
        app.update_feed = lambda now: None
        for mode, least, most in (("bars", 1.0, 1.0), ("halo", 0.0, 0.1)):
            app.set_viz_mode(mode)
            win.levels, win.bands = win.levels * 0, win.bands * 0
            app.feed.levels, app.feed.bands = np.ones(64), np.ones(10)
            win.advance(50.0, 1 / 30)
            self.assertTrue(least <= win.levels.max() <= most and least <= win.bands.max() <= most, mode)

    def test_all_menus_build(self):
        from omaamp import menu_items

        menu_items.application(self.app, lambda: None)
        menu_items.visualizer(self.app)


class SongTests(unittest.TestCase):
    def test_up_next_reads_soloist_and_spotify_rows(self):
        data = {"queue": [{"name": "Soloist", "uri": "spotify:track:1"},
                          {"id": "blocked", "is_playable": False}, None] + [{"id": str(i)} for i in range(10)]}
        tracks = next_tracks(data)
        self.assertEqual((len(tracks), tracks[0]["title"], tracks[1]["path"]), (5, "Soloist", "spotify:track:0"))

    def test_the_queue_is_asked_once_per_song_and_only_when_seen(self):
        calls, rendered, mapped = [], [], [False]
        app = SimpleNamespace(connect_mode=True, request_queue=lambda done, fail: calls.append(done),
                              model=SimpleNamespace(track={"path": "one"}, snapshot={}))
        page = SimpleNamespace(app=app, _queue_key=None, get_mapped=lambda: mapped[0], _set_next=rendered.append)
        SongPage.queue_changed(page)
        self.assertEqual(calls, [])
        mapped[0] = True
        SongPage.queue_changed(page)
        SongPage.queue_changed(page)
        self.assertEqual(len(calls), 1)
        app.model.track = {"path": "two"}
        SongPage.queue_changed(page)
        calls[0]({"queue": [{"id": "old"}]})
        self.assertFalse(any(rendered))
        calls[1]({"queue": [{"id": "new"}]})
        self.assertEqual(rendered[-1][0]["path"], "spotify:track:new")

    def test_more_by_the_artist_pages_through_repeats(self):
        seen = set()
        first, offset = album_page({"items": [{"id": i} for i in range(1, 21)], "next": "page2"}, seen, 0)
        self.assertEqual((len(first), offset), (20, 20))
        second, offset = album_page({"items": [{"id": 20}, {"id": 21}]}, seen, offset)
        self.assertEqual((second, offset), ([{"id": 21}], None))


class Prefs(unittest.TestCase):
    def load(self, data):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "prefs.json"
            path.write_text(json.dumps(data))
            with patch.object(model, "PREFS_PATH", path):
                return model.Prefs()

    def test_settings_from_before_1_0_start_in_the_new_look_and_keep_the_rest(self):
        p = self.load({"theme": "neon", "viz_colors": "neon", "eq_visible": False, "shaded": True, "layouts": {"card": {}},
                       "viz_mode": "orbit", "eq_bands": [1.0] * 10, "speakers": {"kef:1": {"volume_cap": 60}}})
        self.assertEqual((p["theme"], p["viz_colors"], p["eq_visible"], p["layout"]), ("auto", "theme", model.DEFAULT_PREFS["eq_visible"], "tiles"))
        self.assertEqual((p["viz_mode"], p["eq_bands"][0], p["speakers"]["kef:1"]["volume_cap"]), ("orbit", 1.0, 60))
        self.assertNotIn("shaded", p)

    def test_later_choices_stay(self):
        p = self.load({"layout": "mini", "theme": "neon", "eq_visible": False})
        self.assertEqual((p["layout"], p["theme"], p["eq_visible"]), ("mini", "neon", False))

    def test_defaults_are_not_shared(self):
        self.load({"layout": "tiles"})["pins"].append("x")
        self.assertEqual(self.load({"layout": "tiles"})["pins"], [])


class Covers(unittest.TestCase):
    def test_covers_kept_in_memory_stay_under_the_cap(self):
        """0.9.1 kept 400 full-size covers: the memory a long-running player grew to."""
        from omaamp.images import ImageLoader

        loader = ImageLoader(cap=10 * 100 * 100 * 4)
        tex = SimpleNamespace(get_width=lambda: 100, get_height=lambda: 100)
        for i in range(200):
            loader._keep((f"u{i}", 80), tex)
        self.assertEqual((loader.bytes, len(loader._textures)), (10 * 100 * 100 * 4, 10))

    def test_covers_on_screen_load_before_the_hundreds_that_are_not(self):
        from unittest import mock

        from omaamp.images import ImageLoader

        loader, asked, got = ImageLoader(), [], []
        loader._pool = mock.Mock(submit=lambda _fetch, key: asked.append(key[0][-3:]))
        near = {}
        for i in range(100, 140):
            near[i] = False
            loader.load(f"https://i.scdn.co/{i}", lambda _t, i=i: got.append(i), 80, lambda i=i: near[i])
        self.assertEqual(len(asked), loader.WORKERS)
        near[130], near[108] = True, None  # one scrolled into view, one is gone
        tex = SimpleNamespace(get_width=lambda: 1, get_height=lambda: 1)
        while loader._waiting:
            loader._deliver(next(k for k in loader._waiting if k not in loader._queue), tex)
        self.assertEqual(asked[8:10], ["130", "109"])
        self.assertNotIn("108", asked)
        self.assertEqual((sorted(got), loader._queue, loader._busy), ([i for i in range(100, 140) if i != 108], [], 0))


class AppDspTests(unittest.TestCase):
    def test_set_speaker_dsp_goes_to_the_driver_and_shows_at_once(self):
        from unittest import mock

        from omaamp import app as appmod
        from test_speaker_hub import KEF, fake_app, make_hub
        hub, made = make_hub()
        a = fake_app(hub=hub)
        d = hub.driver(KEF.id)
        d.dsp = kef_controls()
        self.assertFalse(next(c for c in a._speaker_dsp() if c.key == "desk_mode").value)
        a.set_speaker_dsp("desk_mode", True)
        self.assertEqual(d.dsp_sent, [("desk_mode", True)])
        self.assertTrue(next(c for c in a._speaker_dsp() if c.key == "desk_mode").value, "optimistic")
        with mock.patch.object(appmod.time, "monotonic", lambda: 1e12):
            self.assertFalse(next(c for c in a._speaker_dsp() if c.key == "desk_mode").value,
                             "the speaker never confirmed: its own value shows again")
        d.dsp = kef_controls(desk=True)
        self.assertTrue(next(c for c in a._speaker_dsp() if c.key == "desk_mode").value)
        self.assertEqual(a._dsp_pending, {}, "confirmed: nothing pending")

    def test_no_driver_no_controls(self):
        from test_speaker_hub import fake_app, make_hub
        hub, _ = make_hub()
        a = fake_app(device="Kim's iPhone", hub=hub)
        self.assertEqual(a._speaker_dsp(), [])
        a.set_speaker_dsp("desk_mode", True)  # nothing to send to; no error


if __name__ == "__main__":
    unittest.main()
