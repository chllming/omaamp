"""The Output panel: one line per speaker, ordered and worded from the speaker list and driver state."""

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from omaamp import app as appmod  # noqa: E402
from omaamp.devices.base import SpeakerState  # noqa: E402
from omaamp.devices.merge import merge  # noqa: E402
from omaamp.devices.sonos import AMP_NOTE  # noqa: E402
from omaamp.model import EQ_PRESETS  # noqa: E402
from omaamp.outputpanel import detail_routes, hidden_count, panel_height, preset_for_sink, speaker_rows  # noqa: E402
from test_speaker_hub import KEF, fake_app, make_hub  # noqa: E402
from test_speaker_merge import CONNECT, USB, lan_services  # noqa: E402

LAN = merge(lan_services(), CONNECT, USB, [])
BY = {s.name: s for s in LAN}
KEF_ID, HIFI_ID = BY["LSX II LT-1a2b3c"].id, BY["Hifi"].id
JABRA = BY["Jabra SPEAK 510 USB Analog Stereo"]


class Drv:
    def __init__(self, caps, state, sources=(), elsewhere=False):
        self.caps, self.state, self._sources, self.volume_elsewhere = set(caps), state, list(sources), elsewhere

    def sources(self):
        return list(self._sources)


def drivers(kef_state=None):
    return {
        KEF_ID: Drv({"volume", "mute", "source", "power", "dsp"},
                    kef_state or SpeakerState(volume=29, power="on", source="wifi", playing=True),
                    ["wifi", "bluetooth", "tv", "optical", "usb"]),
        HIFI_ID: Drv({"transport", "group", "line_in", "source"},
                     SpeakerState(volume=30, source="network", note=AMP_NOTE), ["network", "line_in"], elsewhere=True),
    }


class RowTests(unittest.TestCase):
    def test_only_active_row_expanded(self):
        rows = speaker_rows(LAN, "desktop", JABRA.routes["local"], {}, drivers())
        self.assertEqual([r.speaker_id for r in rows if r.expanded], [JABRA.id])
        rows = speaker_rows(LAN, "", "", {}, drivers())
        self.assertFalse(any(r.expanded for r in rows))

    def test_primary_action_prefers_connect(self):
        rows = speaker_rows(LAN, "", "", {}, drivers())
        self.assertEqual(rows[0].primary_action, "connect")
        self.assertEqual(next(r for r in rows if r.name == "MacBook Air").primary_action, "airplay")
        self.assertEqual(next(r for r in rows if r.speaker_id == JABRA.id).primary_action, "local")

    def test_hidden_count_in_footer(self):
        prefs = {"speakers": {KEF_ID: {"hidden": True}, HIFI_ID: {"hidden": True}}}
        rows = speaker_rows(LAN, "Hifi", "", prefs, drivers())
        self.assertEqual(hidden_count(rows, prefs), 1, "the active speaker is visible")

    def test_detail_routes_match_speaker(self):
        rows = speaker_rows(LAN, "", "", {}, drivers())
        self.assertEqual(detail_routes(rows[0]), [
            ("connect", "Spotify Connect", False), ("airplay", "AirPlay through Omaamp", False)])
        self.assertEqual(detail_routes(rows[-1]), [("local", "Through this computer", False)])

    def test_panel_height_capped(self):
        self.assertEqual(panel_height(310, 340), 262)
        self.assertEqual(panel_height(1040, 340), 340)

    def test_amplifier_never_shows_a_fallback_slider(self):
        for drivers_by_id in ({}, drivers()):
            row = speaker_rows(LAN, "Hifi", "", {}, drivers_by_id, volume_pct=40)[0]
            self.assertFalse(row.volume_enabled)
            self.assertIn(AMP_NOTE, row.note)

    def test_connect_volume_on_active_row_only(self):
        rows = speaker_rows(LAN, "Kim's iPhone", "", {}, {}, volume_pct=42)
        self.assertTrue(rows[0].volume_enabled)
        self.assertEqual(rows[0].volume, 42)
        self.assertFalse(any(r.volume_enabled for r in rows[1:]))

    def test_rows_from_lan_fixture(self):
        rows = speaker_rows(LAN, "Kim's iPhone", "", {}, drivers())
        names = [r.name for r in rows]
        self.assertEqual(names[:3], ["Kim's iPhone", "LSX II LT", "Hifi"], "active, then the KEF, then Sonos")
        self.assertEqual(len(names), len(set(names)))
        kef, hifi = rows[1], rows[2]
        self.assertEqual(kef.status, "Playing · Wi-Fi · 29%")
        self.assertEqual(kef.routes, [("connect", "Spotify Connect", False), ("airplay", "AirPlay", False)])
        self.assertTrue(kef.volume_enabled)
        self.assertEqual((kef.volume, kef.power, kef.source), (29, True, "wifi"))
        self.assertEqual(kef.sources, ["wifi", "bluetooth", "tv", "optical", "usb"])
        self.assertFalse(hifi.volume_enabled)
        self.assertEqual(hifi.note, AMP_NOTE)
        self.assertEqual(hifi.status, "Ready · Network", "the amplifier note has its own line")
        self.assertTrue(hifi.transport and hifi.line_in)
        self.assertLess(names.index("55\" The Frame"), names.index("MacBook Air"), "Connect devices before AirPlay-only")
        self.assertEqual(names[-1], "Jabra SPEAK 510 USB Analog Stereo", "local sinks last")

    def test_active_kef_comes_first_and_is_marked(self):
        rows = speaker_rows(LAN, "LSX II LT-1a2b3c", "", {}, drivers())
        self.assertEqual(rows[0].speaker_id, KEF_ID)
        self.assertTrue(rows[0].active)
        self.assertIn(("connect", "Spotify Connect", True), rows[0].routes)

    def test_local_sink_route_active(self):
        rows = speaker_rows(LAN, "desktop", JABRA.routes["local"], {}, drivers())
        jabra = next(r for r in rows if r.speaker_id == JABRA.id)
        self.assertEqual(jabra.routes, [("local", "Through this computer", True)])
        self.assertTrue(jabra.active)

    def test_unreachable_row_disables_controls(self):
        rows = speaker_rows(LAN, "", "", {}, drivers(SpeakerState(reachable=False, note="Not reachable")))
        kef = next(r for r in rows if r.speaker_id == KEF_ID)
        self.assertEqual(kef.status, "Not reachable")
        self.assertFalse(kef.volume_enabled)
        self.assertIsNone(kef.power)
        self.assertEqual(kef.sources, [])
        self.assertFalse(kef.transport)

    def test_no_driver_row_is_connect_only(self):
        rows = speaker_rows(LAN, "", "", {}, {})
        kef = next(r for r in rows if r.speaker_id == KEF_ID)
        self.assertEqual(kef.status, "Spotify Connect · AirPlay")
        self.assertFalse(kef.volume_enabled)
        self.assertIsNone(kef.power)


class CapTests(unittest.TestCase):
    def app(self, cap=40, device="LSX II LT-1a2b3c"):
        hub, made = make_hub()
        a = fake_app(device=device, hub=hub)
        a.prefs = {"speakers": {KEF.id: {"volume_cap": cap}}}
        a.nudge_volume = appmod.OmaampApp.nudge_volume.__get__(a)
        return a, made

    def test_cap_and_throttle(self):
        a, made = self.app()
        a.set_volume(0.6, final=True)
        self.assertEqual(made[KEF.id].volumes, [40], "60 → 40")
        a.model.volume_frac = 0.38
        a.nudge_volume(0.05)
        self.assertEqual(made[KEF.id].volumes[-1], 40, "a nudge past the cap stays at the cap")
        made[KEF.id].volumes.clear()
        a._volume_sent = 0.0
        clock = iter([1000.0 + i * 0.05 for i in range(20)])
        with mock.patch.object(appmod.time, "monotonic", lambda: next(clock)):
            for i in range(20):
                a.set_volume(0.10 + i * 0.01, final=(i == 19))
        sent = made[KEF.id].volumes
        self.assertLessEqual(len(sent), 5, sent)
        self.assertEqual(sent[-1], 29, "the final value is always sent")

    def test_key_repeat_coalesces_and_retains_final_nudge(self):
        a, made = self.app(cap=100)
        a._volume_settle = 91
        callbacks = {}
        def schedule(delay, callback):
            callbacks[delay] = callback
            return delay
        with mock.patch.object(appmod.GLib, "timeout_add", schedule), \
                mock.patch.object(appmod.GLib, "source_remove") as remove, \
                mock.patch.object(appmod.time, "monotonic", side_effect=[1000 + i / 20 for i in range(21)]):
            for i in range(20):
                a.model.volume_frac = i / 100
                a.nudge_volume(.01)
            remove.assert_any_call(91)
            callbacks[260]()
        self.assertLessEqual(len(made[KEF.id].volumes), 5)
        self.assertEqual(made[KEF.id].volumes[-1], 20)

    def test_cap_holds_on_the_web_api_path_too(self):
        a, made = self.app()
        a.speakers._libs_ok = {"kef": False, "sonos": False}  # no driver: Spotify Connect sets the volume
        a.set_volume(0.9, final=True)
        self.assertEqual(a.connect.volumes, [40])


class PresetTests(unittest.TestCase):
    def test_eq_preset_follows_sink(self):
        name = [p for p in EQ_PRESETS if p != "Flat"][0]
        prefs = {"speakers": {JABRA.id: {"eq_preset": name}}}
        self.assertEqual(preset_for_sink(LAN, JABRA.routes["local"], prefs), name)
        self.assertIsNone(preset_for_sink(LAN, "bluez_output.nothing", prefs))
        self.assertIsNone(preset_for_sink(LAN, JABRA.routes["local"], {}))

    def test_choose_sink_applies_the_speaker_preset(self):
        name = [p for p in EQ_PRESETS if p != "Flat"][0]

        class P(dict):
            def save(self):
                pass

        applied = []
        a = types.SimpleNamespace(
            control=mock.Mock(), prefs=P(speakers={JABRA.id: {"eq_preset": name}}), speakers=types.SimpleNamespace(speakers=LAN),
            pweq=types.SimpleNamespace(running=lambda: True, set_target=lambda n: True),
            api=types.SimpleNamespace(run=lambda work, done, fail: done(work())), _finishing=False,
            use_local=mock.Mock(), connect=types.SimpleNamespace(_selection=0,local_device=lambda: None),
            model=types.SimpleNamespace(
                snapshot={}, say=lambda *a, **k: None), set_eq_preset=applied.append)
        appmod.OmaampApp.choose_sink(a, types.SimpleNamespace(name=JABRA.routes["local"], description="Jabra", kind="usb"))
        self.assertEqual(applied, [name])


class PopoverTests(unittest.TestCase):
    def setUp(self):
        from gi.repository import Gdk
        if Gdk.Display.get_default() is None:
            self.skipTest("no display")
        from omaamp.outputpanel import OutputPanel
        hub, _ = make_hub(LAN)
        a = fake_app(device="LSX II LT-1a2b3c", hub=hub)
        a.connect.devices = CONNECT
        a.current_local_sink = lambda: ""
        a._refresh_sinks = lambda: USB
        a.pair_bluetooth = a.refresh_outputs = a.toggle_airplay = lambda: None
        a.airplay_on, a.has_sound = (lambda: False), True
        a.bt_devices, a.bt_cards, a._sink_cache = (lambda: []), (lambda: {}), USB
        from omaamp.speakers import set_speaker_pref
        a.set_speaker_pref = lambda *args: set_speaker_pref(a.prefs, *args)
        self.panel = OutputPanel(a, drivers=drivers())

    def test_popover_builds(self):
        panel = self.panel
        box = panel.build()
        self.assertEqual(len(panel.lines), len(speaker_rows(LAN, "LSX II LT-1a2b3c", "", {}, drivers())))
        self.assertIsNotNone(panel.lines[KEF_ID].scale, "the KEF line has the speaker volume")
        self.assertIsNone(panel.lines[HIFI_ID].scale, "the Port's volume is on the amplifier")
        self.assertIsNotNone(panel.lines[KEF_ID].settings, "the playing KEF links to its sound settings")
        self.assertIsNone(panel.lines[HIFI_ID].settings)
        self.assertIsNotNone(box)

    def test_detail_preserves_unsaved_name_and_updates_without_rebuild(self):
        panel = self.panel
        stack = panel.build(300, 360)
        panel.show_detail(KEF_ID)
        self.assertEqual(stack.get_visible_child_name(), "detail")
        original = panel.lines[KEF_ID]
        panel.detail.entry.set_text("Front room")
        panel._drivers[KEF_ID].state.volume = 11
        panel._update()
        self.assertIs(original, panel.lines[KEF_ID])
        self.assertEqual(original.value.get_label(), "11%")
        self.assertEqual(panel.detail.entry.get_text(), "Front room")
        panel.back()
        self.assertEqual(stack.get_visible_child_name(), "list")
        self.assertEqual(original.name.get_label(), "Front room")
        self.assertEqual(panel.app.prefs["speakers"][KEF_ID]["name"], "Front room")

    def test_hidden_row_visible_on_transfer(self):
        panel = self.panel
        panel.app.set_speaker_pref(HIFI_ID, "hidden", True)
        panel.build()
        self.assertNotIn(HIFI_ID, panel.lines)
        panel._toggle_hidden()
        self.assertIn(HIFI_ID, panel.lines)
        panel._toggle_hidden()
        panel.app.model.snapshot["device"] = "Hifi"
        panel._update()
        self.assertTrue(panel.lines[HIFI_ID].row.expanded)
        self.assertIsNone(panel.lines[KEF_ID].scale)
        self.assertEqual(panel.lines[HIFI_ID].note.get_label(), AMP_NOTE)
        self.assertIsNone(panel.lines[HIFI_ID].scale)

    def test_detail_selects_a_single_route_on_click(self):
        from gi.repository import GLib
        panel = self.panel
        panel.app.play_on_speaker = mock.Mock()
        panel.build()
        panel.show_detail(KEF_ID)
        choice = panel.detail.route_box.get_last_child()
        self.assertEqual(choice.get_label(), "AirPlay through Omaamp")
        panel.app.play_on_speaker.assert_not_called()
        choice.set_active(True)
        context = GLib.MainContext.default()
        while context.pending():
            context.iteration(False)
        panel.app.play_on_speaker.assert_called_once_with(KEF_ID, "airplay")
        self.assertEqual(panel.stack.get_visible_child_name(), "list")


if __name__ == "__main__":
    unittest.main()
