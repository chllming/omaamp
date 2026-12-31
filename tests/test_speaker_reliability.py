"""Driver changes and Connect identity, with no network or installed drivers."""
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

from omaamp.devices.merge import match_connect, merge
from omaamp.devices.sonos import SonosDriver, _soco_factory
from omaamp.outputpanel import speaker_rows
from test_speaker_hub import HIFI, KEF, make_hub
from test_speaker_merge import CONNECT, lan_services


class DriverTests(unittest.TestCase):
    def test_host_change_restarts_driver(self):
        events = []
        hub, made = make_hub(events=events)
        hub.follow(KEF.name)
        old = made[KEF.id]
        replacement = replace(KEF, host="192.0.2.1")
        hub.registry.speakers = [replacement]
        hub._speakers_changed(hub.speakers)
        self.assertTrue(old.stopped)
        self.assertIs(made[KEF.id].speaker, replacement)
        self.assertTrue(made[KEF.id].active)
        old.emit(playing=True)
        self.assertFalse(events, "a late update from the replaced driver is ignored")

    def test_ambiguity_stops_existing_driver(self):
        hub, made = make_hub()
        hub.follow(KEF.name)
        hub.registry.speakers = [replace(KEF, driver="")]
        hub._speakers_changed(hub.speakers)
        self.assertTrue(made[KEF.id].stopped)
        self.assertIsNone(hub.driver(KEF.id))

    def test_attention_speeds_idle_sonos(self):
        hub, _ = make_hub()
        hub.follow(KEF.name)
        hub.factories["sonos"] = lambda s, emit: SonosDriver(s, emit, autopoll=False)
        hub.attention(True)
        d = hub.driver(HIFI.id)
        self.assertEqual(d.interval(), 2)
        hub.attention(False)
        self.assertEqual(d.interval(), 15)
        self.assertTrue(hub.driver(KEF.id).active)
        with patch("omaamp.devices.sonos.GLib") as timer:
            d._timer = 125
            hub.attention(True)
            timer.source_remove.assert_called_once_with(125)
            timer.timeout_add.assert_called_once_with(2000, d._tick)
            d.stop()

    def test_stop_does_not_wait(self):
        d = SonosDriver(HIFI, lambda state: None)
        pool = d._pool = Mock()
        d.stop()
        pool.shutdown.assert_called_once_with(wait=False, cancel_futures=True)
        with patch("omaamp.devices.sonos.libs.load") as load:
            _soco_factory(HIFI.host)
            self.assertEqual(load.return_value.config.REQUEST_TIMEOUT, 3)

    def test_power_pending_overlay(self):
        hub, _ = make_hub()
        d = hub.driver(KEF.id)
        d.emit(power="standby", source="wifi")
        with patch("omaamp.speakers.time.monotonic", return_value=100) as clock:
            hub.pending(KEF.id, "power", True)
            hub.pending(KEF.id, "source", "usb")
            self.assertEqual(hub.overlay(KEF.id, d.state).power, "on")
            self.assertEqual(d.state.power, "standby", "actual power still gates playback")
            d.emit(power="on", source="wifi")
            d.emit(power="standby", source="wifi")
            self.assertEqual(hub.overlay(KEF.id, d.state).power, "standby")
            self.assertEqual(hub.overlay(KEF.id, d.state).source, "usb")
            clock.return_value += 4.1
            self.assertEqual(hub.overlay(KEF.id, d.state).source, "wifi")

    def test_missing_library_row_note(self):
        row = speaker_rows([KEF], KEF.name, "", {}, {}, missing_kinds={"kef"})[0]
        self.assertEqual(row.note, "Speaker library missing · omaamp doctor")


class ConnectTests(unittest.TestCase):
    def test_duplicate_name_uses_type(self):
        devices = [{"name": KEF.name, "id": "p1", "type": "Smartphone"}, CONNECT[0]]
        speakers = merge(lan_services(), devices, [], [])
        self.assertIsNone(match_connect(speakers, KEF.name))
        self.assertEqual(match_connect(speakers, KEF.name, "Speaker").connect_id, "k1")
        self.assertEqual(match_connect(speakers, KEF.name, "Smartphone").kind, "phone")
        self.assertIsNone(match_connect(speakers, KEF.name, device_id="unknown"))
        hub, made = make_hub(speakers)
        hub.follow(KEF.name, "Smartphone", "p1")
        self.assertFalse(made)
        hub.follow(KEF.name, "Speaker", "k1")
        self.assertTrue(made[KEF.id].active)
        rows = speaker_rows(speakers, KEF.name, "", {}, device_id="p1")
        self.assertEqual([r.kind for r in rows if r.active], ["phone"])

    def test_same_type_keeps_real_ids_and_no_driver(self):
        devices = [CONNECT[0], dict(CONNECT[0], id="k2")]
        speakers = merge(lan_services(), devices, [], [])
        self.assertIsNone(match_connect(speakers, KEF.name, "Speaker"))
        matching = [s for s in speakers if s.name == KEF.name]
        self.assertFalse(any(s.driver for s in matching))
        self.assertEqual({s.connect_id for s in matching if s.connect_id}, {"k1", "k2"})
        self.assertEqual(match_connect(speakers, KEF.name, device_id="k2").connect_id, "k2")
        rows = speaker_rows(matching, KEF.name, "", {})
        self.assertFalse(any(r.active for r in rows))
        self.assertTrue(all(r.note == "Two devices share this name" for r in rows))

    @patch("omaamp.host.name", return_value="desktop")
    def test_one_local_player_prefers_active_connect_id(self, _host):
        devices = [dict(CONNECT[3], id="solo", is_active=True), CONNECT[3]]
        local, = merge([], devices, [], [])
        self.assertEqual(local.connect_id, "solo")
        self.assertEqual(local.id, "connect:desktop")
