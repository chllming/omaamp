"""Bluetooth in Omaamp: pairing and connecting through BlueZ, codecs from PipeWire, and what
happens to local playback when a Bluetooth speaker comes or goes."""

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gi.repository import Gio, GLib  # noqa: E402

from omaamp.bluetooth import (bt_codecs, drop_should_pause, follow_sink, reconnect_target,  # noqa: E402
                              sink_address)
from omaamp.devices.base import BtDevice  # noqa: E402
from omaamp.devices.bluez import BlueZ  # noqa: E402
from omaamp.outputs import Sink  # noqa: E402

KEF_BT = "84:17:15:11:22:33"
KEF_SINK = Sink("bluez_output.84_17_15_11_22_33.1", "LSX II LT-1a2b3c", "bluetooth", 90)
JABRA = Sink("alsa_output.usb-Jabra.analog-stereo", "Jabra SPEAK 510", "usb", 60)
CARD = {"name": "bluez_card.84_17_15_11_22_33", "active_profile": "a2dp-sink-aac", "profiles": {
    "off": {"available": True},
    "a2dp-sink-sbc": {"available": True}, "a2dp-sink-sbc_xq": {"available": False},
    "a2dp-sink-aac": {"available": True}, "a2dp-sink-ldac": {"available": True},
    "headset-head-unit": {"available": True}}}


def dev(paired=True, connected=False, addr=KEF_BT):
    return BtDevice(addr, "LSX II LT-1a2b3c", paired, connected, True, None, "audio-card")


class CodecTests(unittest.TestCase):
    def test_codecs_from_profiles(self):
        self.assertEqual(bt_codecs(CARD), (["sbc", "aac", "ldac"], "aac"))
        self.assertEqual(bt_codecs({"profiles": {"a2dp-sink": {"available": True}}, "active_profile": "a2dp-sink"}),
                         (["sbc"], "sbc"), "older PipeWire: one A2DP profile, SBC")
        self.assertEqual(bt_codecs({"profiles": {}, "active_profile": "off"}), ([], ""))


class FollowAndDropTests(unittest.TestCase):
    def test_sink_address(self):
        self.assertEqual(sink_address(KEF_SINK.name), KEF_BT)
        self.assertEqual(sink_address(JABRA.name), "")

    def test_drop_pauses_local_playback(self):
        self.assertTrue(drop_should_pause([JABRA, KEF_SINK], [JABRA], KEF_SINK.name, playing_here=True))
        self.assertFalse(drop_should_pause([JABRA, KEF_SINK], [JABRA], KEF_SINK.name, playing_here=False))
        self.assertFalse(drop_should_pause([JABRA, KEF_SINK], [JABRA, KEF_SINK], KEF_SINK.name, playing_here=True))
        self.assertFalse(drop_should_pause([JABRA, KEF_SINK], [KEF_SINK], JABRA.name, playing_here=True),
                         "a USB output going away is not a Bluetooth drop")

    def test_follow_moves_music_only_when_enabled(self):
        prefs = {"bt_preferred": KEF_BT, "bt_follow": False}
        self.assertIsNone(follow_sink([JABRA], [JABRA, KEF_SINK], prefs))
        prefs["bt_follow"] = True
        self.assertEqual(follow_sink([JABRA], [JABRA, KEF_SINK], prefs), KEF_SINK)
        self.assertIsNone(follow_sink([JABRA, KEF_SINK], [JABRA, KEF_SINK], prefs), "only when it arrives")
        self.assertIsNone(follow_sink([JABRA], [JABRA, KEF_SINK], {"bt_preferred": "00:11:22:33:44:55",
                                                                   "bt_follow": True}), "only the preferred one")

    def test_reconnect_preferred_at_start(self):
        prefs = {"bt_preferred": KEF_BT}
        self.assertEqual(reconnect_target([dev()], prefs), KEF_BT)
        self.assertIsNone(reconnect_target([dev(connected=True)], prefs), "already connected")
        self.assertIsNone(reconnect_target([dev(paired=False)], prefs), "not paired")
        self.assertIsNone(reconnect_target([dev()], {}), "nothing preferred")


class FakeBus:
    def __init__(self, fail=None):
        self.calls, self.subs, self.fail = [], [], fail

    def signal_subscribe(self, *args):
        self.subs.append(args)
        return len(self.subs)

    def call(self, name, path, iface, method, params, reply, flags, timeout, cancel, callback=None, *data):
        self.calls.append((path, iface, method))
        if callback is not None:
            callback(self, types.SimpleNamespace(method=method), *data)

    def call_finish(self, result):
        if self.fail and result.method == self.fail:
            raise GLib.Error.new_literal(Gio.io_error_quark(), "org.bluez.Error.AuthenticationFailed", 0)
        if result.method == "GetManagedObjects":
            return GLib.Variant("(a{oa{sa{sv}}})", ({},))
        return GLib.Variant("()", ())


class BlueZActionTests(unittest.TestCase):
    def test_pair_failure_reports(self):
        bus = FakeBus(fail="Pair")
        bz = BlueZ(bus_factory=lambda: bus)
        bz.start()
        done, failed = [], []
        bz.pair(KEF_BT, lambda: done.append(1), failed.append)
        self.assertEqual(done, [])
        self.assertEqual(len(failed), 1)
        self.assertIn("AuthenticationFailed", failed[0])
        self.assertIn(("/org/bluez/hci0/dev_84_17_15_11_22_33", "org.bluez.Device1", "Pair"), bus.calls)

    def test_connect_disconnect_trust(self):
        bus = FakeBus()
        bz = BlueZ(bus_factory=lambda: bus)
        bz.start()
        bz.connect(KEF_BT)
        bz.disconnect(KEF_BT)
        bz.trust(KEF_BT, True)
        methods = [m for _p, _i, m in bus.calls]
        self.assertIn("Connect", methods)
        self.assertIn("Disconnect", methods)
        self.assertIn(("/org/bluez/hci0/dev_84_17_15_11_22_33", "org.freedesktop.DBus.Properties", "Set"), bus.calls)

    def test_property_changes_are_heard(self):
        """PropertiesChanged's first argument is an interface name, so match the org.bluez namespace."""
        bus = FakeBus()
        BlueZ(bus_factory=lambda: bus).start()
        props = [s for s in bus.subs if s[2] == "PropertiesChanged"]
        self.assertEqual(len(props), 1)
        _sender, _iface, _signal, _path, arg0, flags, _cb = props[0]
        self.assertEqual(arg0, "org.bluez")
        self.assertTrue(flags & Gio.DBusSignalFlags.MATCH_ARG0_NAMESPACE)



class AppTests(unittest.TestCase):
    def app(self, prefs=None, playing=True, mode="local"):
        from omaamp import app as appmod
        said, actions, chosen = [], [], []
        a = types.SimpleNamespace(
            prefs=prefs or {"local_sink": KEF_SINK.name}, _sink_cache=[JABRA, KEF_SINK], _sinks_known=True,
            _pending_bt_play="", _pending_airplay="", connect=None, pweq=types.SimpleNamespace(running=lambda: False, target=""),
            model=types.SimpleNamespace(playing=playing, say=lambda t, secs=1.0: said.append(t)),
            eq_mode=lambda: mode, action=actions.append, choose_sink=chosen.append)
        a._sinks_changed = appmod.OmaampApp._sinks_changed.__get__(a)
        return a, said, actions, chosen

    def test_app_pauses_when_the_speaker_drops(self):
        a, said, actions, _ = self.app()
        a._sinks_changed([JABRA, KEF_SINK], [JABRA])
        self.assertEqual(actions, ["pause"])
        self.assertIn("Bluetooth speaker disconnected — paused", said)

    def test_app_follows_the_preferred_speaker(self):
        a, said, actions, chosen = self.app(prefs={"bt_preferred": KEF_BT, "bt_follow": True, "local_sink": ""})
        a._sinks_changed([JABRA], [JABRA, KEF_SINK])
        self.assertEqual(chosen, [KEF_SINK])
        self.assertEqual(actions, [])

    def test_play_here_over_bluetooth_waits_for_the_output(self):
        a, _said, _actions, chosen = self.app(prefs={"local_sink": ""})
        a._pending_bt_play = KEF_BT
        a._sinks_changed([JABRA], [JABRA, KEF_SINK])
        self.assertEqual(chosen, [KEF_SINK])
        self.assertEqual(a._pending_bt_play, "")


class RowTests(unittest.TestCase):
    def test_bt_rows_status(self):
        from omaamp.outputpanel import bt_rows
        devices = [BtDevice(KEF_BT, "LSX II LT-1a2b3c", True, True, True, 80, "audio-card"),
                   BtDevice("00:11:22:33:44:55", "Mouse", True, True, True, 50, "input-mouse"),
                   BtDevice("AA:BB:CC:DD:EE:FF", "JBL Go", False, False, False, None, "audio-headphones")]
        rows = bt_rows(devices, [KEF_SINK], {"bluez_card.84_17_15_11_22_33": CARD}, {"bt_preferred": KEF_BT})
        self.assertEqual([r.name for r in rows], ["LSX II LT-1a2b3c", "JBL Go"], "audio devices only")
        kef, jbl = rows
        self.assertEqual(kef.status, "Connected · 80%")
        self.assertTrue(kef.preferred)
        self.assertEqual((kef.codecs, kef.codec, kef.card), (["sbc", "aac", "ldac"], "aac", CARD["name"]))
        self.assertEqual(jbl.status, "Not paired")
        self.assertFalse(jbl.paired)


if __name__ == "__main__":
    unittest.main()
