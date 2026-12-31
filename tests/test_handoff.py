import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from omaamp import model
from omaamp.handoff import Handoff


class HandoffTests(unittest.TestCase):
    def setUp(self):
        a = self.app = Mock()
        a.model.snapshot = dict(device="Speaker", device_id="one")
        a.model.volume_frac = .4
        a.prefs = dict(call_lower_pct=30, call_autoresume=True, standby_after_min=10, wake_on_play=True)
        a._active_driver.return_value = None, None
        self.h = Handoff(a)

    def test_duck_restore_respects_user_change(self):
        self.h.duck(True)
        self.app.set_volume.assert_called_once_with(.12, True)
        self.app.model.volume_frac = .22
        self.h.duck(False)
        self.app.set_volume.assert_called_once()

    def test_duck_restore(self):
        self.h.duck(True)
        self.app.model.volume_frac = .12
        self.h.duck(False)
        self.app.set_volume.assert_called_with(.4, True)

    def test_amp_calls_pause(self):
        self.app.model.snapshot["device"] = "Hifi"
        self.h.duck(True)
        self.app.action.assert_called_once_with("pause")
        self.app.model.snapshot["device_id"] = "new"
        self.h.duck(False)
        self.app.action.assert_called_once()
        self.app.set_volume.assert_not_called()

    def test_standby(self):
        d = Mock(caps={"power"})
        d.state.power, d.state.playing = "on", False
        self.app._active_driver.return_value = Mock(), d
        self.h.standby(quitting=True)
        d.set_power.assert_not_called()
        with patch("omaamp.handoff.time.monotonic", side_effect=[1, 1, 602, 602]):
            self.h.tick()
            self.h.tick()
        d.set_power.assert_called_once_with(False)

    def test_wake(self):
        d, play = Mock(caps={"power"}), Mock()
        d.state.power = "standby"
        self.app.speakers.driver.return_value = d
        with patch("omaamp.handoff.GLib.timeout_add") as timer:
            self.h.wake(Mock(),d,play)
            play.assert_not_called()
            d.set_power.assert_called_once_with(True)
            d.state.power = "on"
            timer.call_args.args[1]()
            play.assert_called_once()

    def test_migration(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(model,"PREFS_PATH", Path(tmp)/"prefs"):
            for value, action in [(True, "pause"), (False, "off")]:
                model.PREFS_PATH.write_text(json.dumps({"call_autopause":value}))
                self.assertEqual(model.Prefs()["call_action"], action)
