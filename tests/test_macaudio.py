"""Sound on a Mac, with a stand-in for its helper program: checked on any computer."""

import json
import os
import stat
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

from omaamp import callguard, host, macaudio, macdesk, outputs
from omaamp.bluetooth import drop_should_pause, sink_address
from omaamp.devices.merge import merge

STATE = {
    "output": "BuiltInSpeakerDevice", "input": "Built-in",
    "outputs": [dict(uid="BuiltInSpeakerDevice", name="Speakers", kind="builtin"),
                dict(uid="84-17-15-11-22-33:output", name="Shelf", kind="bluetooth"),
                dict(uid="AP1", name="Kitchen", kind="airplay"), dict(uid="agg", name="Recorder", kind="aggregate")],
    "inputs": [dict(uid="Head", name="Headset", kind="bluetooth"), dict(uid="USB1", name="Desk mic", kind="usb"),
               dict(uid="Built-in", name="Mac mic", kind="builtin")],
    "captures": [dict(name="Zoom", bundle="us.zoom.xos", pid=1), dict(name="corespeechd", bundle="com.apple.corespeechd", pid=2),
                 dict(name="omaamp-audio", bundle="", pid=3)]}

HELPER = '''#!%s
import os, sys, time
cmd = sys.argv[1]
if cmd == "eq":
    log = open(os.environ["LOG"], "a", buffering=1)
    print("format 44100", file=sys.stderr, flush=True)
    print("state " + os.environ.get("SAYS", "listening"), file=sys.stderr, flush=True)
    import struct, threading
    def sound():
        while True:
            os.write(1, struct.pack("<2048f", *([0.5, -0.5] * 1024)))
            time.sleep(0.02)
    threading.Thread(target=sound, daemon=True).start()
    for line in sys.stdin:
        log.write(line)
    log.write("ended\\n")
''' % sys.executable


def wait(what, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if what():
            return True
        time.sleep(0.01)
    return False


class DeviceTests(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(macaudio.watch, "get", lambda: STATE)
        p.start()
        self.addCleanup(p.stop)

    def test_outputs_keep_the_names_the_rest_of_omaamp_knows(self):
        with mock.patch.object(host, "MAC", True):
            found = outputs.sinks()
            self.assertEqual(outputs.default_sink(), "BuiltInSpeakerDevice")
        self.assertEqual([(s.name, s.kind) for s in found],
                         [("BuiltInSpeakerDevice", "other"), ("bluez_output.84_17_15_11_22_33.1", "bluetooth"),
                          ("raop_sink.AP1", "airplay")])
        self.assertEqual(sink_address(found[1].name), "84:17:15:11:22:33")
        self.assertEqual(macaudio.uid("raop_sink.AP1"), "AP1")
        self.assertEqual(macaudio.uid("raop_sink.gone"), "")

    def test_a_dropped_bluetooth_speaker_pauses(self):
        before = macaudio.sinks()
        self.assertTrue(drop_should_pause(before, before[:1], before[1].name, True))

    def test_outputs_become_speakers(self):
        got = {s.name: s.routes for s in merge([], [], macaudio.sinks(), [])}
        self.assertEqual(got["Shelf"], {"bluetooth": "84:17:15:11:22:33", "local": "bluez_output.84_17_15_11_22_33.1"})
        self.assertEqual(got["Speakers"], {"local": "BuiltInSpeakerDevice"})

    def test_microphones_the_default_first_and_no_headset(self):
        self.assertEqual([m.name for m in macaudio.mics()], ["Built-in", "USB1"])

    def test_calls_are_apps_not_the_system_or_omaamp(self):
        self.assertEqual([c.label for c in macaudio.captures(callguard.DEFAULT_IGNORE)], ["Zoom"])


class TapTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.log = os.path.join(d.name, "log")
        path = os.path.join(d.name, "helper")
        with open(path, "w") as f:
            f.write(HELPER)
        os.chmod(path, stat.S_IRWXU)
        for p in (mock.patch.dict(os.environ, OMAAMP_AUDIO=path, LOG=self.log),
                  mock.patch.object(macaudio.watch, "get", lambda: STATE)):
            p.start()
            self.addCleanup(p.stop)
        self.eq = macaudio.TapEQ()
        self.addCleanup(self.eq.stop)

    def read(self):
        try:
            with open(self.log) as f:
                return f.read().splitlines()
        except OSError:
            return []

    def test_it_gets_the_curve_and_the_output(self):
        self.assertTrue(self.eq.ensure([1.0] * 10, -3, "bluez_output.84_17_15_11_22_33.1"))
        self.assertTrue(wait(lambda: len(self.read()) == 2))
        self.assertEqual(self.read(), ["device 84-17-15-11-22-33:output", "gains -3.00" + " 1.00" * 10])
        self.assertTrue(wait(lambda: self.eq.spec))
        self.assertEqual(self.eq.spec, "float32le 2ch 44100Hz")
        self.assertFalse(self.eq.set_target("raop_sink.gone"))

    def test_the_analyzer_hears_what_it_hears(self):
        an = macaudio.TapAnalyzer(self.eq)
        self.assertFalse(an.running)
        self.eq.ensure([0.0] * 10, 0, "BuiltInSpeakerDevice")
        an.start("ignored")
        self.assertTrue(wait(an.fresh))
        self.assertAlmostEqual(an.peak_dbfs, 20 * np.log10(0.5), places=1)
        an.stop()
        self.assertFalse(an.running)

    def test_silence_means_not_allowed_until_something_is_heard(self):
        with mock.patch.dict(os.environ, SAYS="silent"):
            self.eq.ensure([0.0] * 10, 0, "BuiltInSpeakerDevice")
            self.assertTrue(wait(lambda: self.eq.refused))
        self.eq._now("idle")
        self.assertTrue(self.eq.refused)
        self.eq._now("listening")
        self.assertFalse(self.eq.refused)

    def test_a_helper_that_dies_is_not_started_in_a_loop(self):
        self.eq.ensure([0.0] * 10, 0, "BuiltInSpeakerDevice")
        self.eq._proc.kill()
        self.assertTrue(wait(lambda: self.eq.state == "failed"))
        self.assertFalse(self.eq.ensure([0.0] * 10, 0, "BuiltInSpeakerDevice"))

    def test_a_missing_helper_is_no_sound(self):
        with mock.patch.dict(os.environ, OMAAMP_AUDIO="/nonexistent/omaamp-audio"):
            self.assertFalse(self.eq.ensure([0.0] * 10, 0, ""))


class BluetoothTests(unittest.TestCase):
    def test_nothing_is_asked_before_the_user_looks(self):
        asked, told = [], []
        listing = json.dumps([dict(address="84:17:15:11:22:33", name="Shelf", connected=False, audio=True)])

        def run(*args):
            asked.append(args)
            return True, listing if not args else ""

        bt = macaudio.MacBluetooth(lambda: told.append(1), run=run, later=lambda fn, *a: fn(*a))
        bt._thread = lambda work: work()
        bt.start()
        self.assertEqual(asked, [])
        bt.scan()
        self.assertEqual([(d.name, d.paired, d.icon) for d in bt.devices], [("Shelf", True, "audio")])
        bt.connect("84:17:15:11:22:33")
        self.assertEqual(asked, [(), ("connect", "84:17:15:11:22:33"), ()])
        self.assertEqual(len(told), 1)

    def test_a_refusal_is_told(self):
        said = []
        bt = macaudio.MacBluetooth(run=lambda *a: (False, "Bluetooth answered 0x1"), later=lambda fn, *a: fn(*a))
        bt._thread = lambda work: work()
        bt.connect("84:17:15:11:22:33", fail=said.append)
        self.assertEqual(said, ["Bluetooth answered 0x1"])


class CallTests(unittest.TestCase):
    def player(self, action="pause"):
        app = SimpleNamespace(did=[], prefs=dict(call_action=action, call_autoresume=True, call_ignore=None),
                              model=SimpleNamespace(playing=True, paused=False, say=lambda *a: None))
        app.handoff = SimpleNamespace(duck=lambda on: app.did.append(("duck", on)))

        def act(what):
            app.did.append(what)
            app.model.playing, app.model.paused = app.model.paused, app.model.playing

        app.action = act
        return app

    def run_call(self, app):
        now, calls = [0.0], [[]]
        guard = callguard.InApp(app, lambda ignore: calls[0], clock=lambda: now[0])
        for at, busy in ((0, 0), (1, 1), (3, 1), (10, 1), (11, 0), (16, 0)):
            now[0], calls[0] = at, [callguard.Capture("Zoom", "", "")] * busy
            guard.tick()

    def test_a_call_pauses_and_its_end_resumes(self):
        app = self.player()
        self.run_call(app)
        self.assertEqual(app.did, ["pause", "pause"])
        self.assertTrue(app.model.playing)

    def test_or_lowers_the_volume(self):
        app = self.player("lower")
        self.run_call(app)
        self.assertEqual(app.did, [("duck", True), ("duck", False)])

    def test_or_does_nothing(self):
        app = self.player("off")
        self.run_call(app)
        self.assertEqual(app.did, [])


class DeskTests(unittest.TestCase):
    def app(self, **model):
        m = SimpleNamespace(track=dict(title="A" * 50, artist="Somebody", album="Record"), playing=True, paused=False,
                            snapshot=dict(device="Hall"), volume_frac=0.4, duration=200, position=lambda: 12.0)
        m.__dict__.update(model)
        did = []
        return SimpleNamespace(model=m, prefs=dict(call_action="pause", speakers={}), speakers=None, has_sound=True, did=did,
                               restore=lambda: did.append("open"), quit_all=lambda: did.append("quit"),
                               action=did.append, set_volume=lambda v, final: did.append(v), _active_driver=lambda: (None, None))

    def labels(self, app):
        return [line and line[0] for line in macdesk.menu(app)]

    def test_the_menu_says_what_can_be_done(self):
        app = self.app()
        self.assertEqual(self.labels(app), ["A" * 50, "Somebody", None, "Pause", "Next", "Previous", None, "Volume",
                                            "Pause during calls", None, "Open Omaamp", "Quit and stop music"])
        next(line for line in macdesk.menu(app) if line and line[0] == "Pause")[1]()
        self.assertEqual(app.did, ["pause"])

    def test_the_amplifier_keeps_its_volume(self):
        app = self.app(snapshot=dict(device="Hifi"))
        self.assertIn("Volume is on the amplifier", self.labels(app))
        self.assertNotIn("Volume", self.labels(app))

    def test_nothing_plays(self):
        app = self.app(track={}, playing=False, snapshot={})
        self.assertEqual(self.labels(app)[0], "Play")
        self.assertEqual((macdesk.bar_title(app), macdesk.now_playing(app.model)), ("", {}))

    def test_long_titles_are_cut(self):
        self.assertEqual(len(macdesk.bar_title(self.app())), macdesk.SKIP_TITLE)


if __name__ == "__main__":
    unittest.main()
