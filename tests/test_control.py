import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from gi.repository import Gio, GLib
from omaamp import cli, control
from omaamp.devices.base import Speaker


class ControlTests(unittest.TestCase):
    def test_api(self):
        info = Gio.DBusNodeInfo.new_for_xml(control.XML)
        self.assertEqual(info.interfaces[0].name, control.INTERFACE)

    def test_volume_specs(self):
        self.assertEqual([control.volume_value(v, 39, 40) for v in ("+5", "-10", "50", "")], [40,29,40,39])
        with self.assertRaises(ValueError):
            control.volume_value("abc",39)

    def test_atomic(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp)/"s"
            for value in [[],[{"name":"new"}]]:
                control.write_state(json.dumps(value),file)
                self.assertEqual(json.loads(file.read_text()),value)
                self.assertEqual(list(file.parent.iterdir()),[file])

    def test_no_ambiguous_dispatch(self):
        a = Mock(prefs={})
        a.speakers.speakers = [Speaker("one","TV one","tv"),Speaker("two","TV two","tv")]
        with self.assertRaisesRegex(ValueError,"TV one.*TV two"):
            control.Control(a).dispatch("PlayOn","TV")
        a.play_on_speaker.assert_not_called()

    def test_amp_protection(self):
        from socket import gethostname
        a = Mock(prefs={})
        a._active_driver.return_value = None,None
        a.model.snapshot = dict(device=gethostname())
        a.pweq.target = "raop_hifi"
        a.speakers.speakers = [Speaker("port","Hifi","sonos",routes={"airplay":"raop_hifi"})]
        with self.assertRaisesRegex(ValueError, "amplifier"):
            control.Control(a).dispatch("Volume","40")
        a.nudge_volume.assert_not_called()

    def test_cli_no_server(self):
        with patch("builtins.print") as output:
            self.assertEqual(cli.main(["speaker"], Mock(side_effect=GLib.Error("offline"))),1)
            self.assertIn("isn't running", output.call_args.args[0])


class DestinationTests(unittest.TestCase):
    def test_widget_rejects_stale_speaker(self):
        app = Mock()
        app._active_driver.return_value = Speaker("new", "New", "speaker"), None
        app.model.snapshot = dict(device="New")
        with self.assertRaisesRegex(ValueError, "changed"):
            control.Control(app).dispatch("VolumeFor", "+5", "old")
        app.nudge_volume.assert_not_called()

    def test_wake_matches_idle_selection(self):
        from omaamp.app import OmaampApp
        from omaamp.backends.connect import Connect
        app = Mock()
        app.connect = Connect(Mock(), Mock(), Mock())
        app.connect.preferred = "new"
        app.connect.snapshot = {"device_id":"old"}
        target = Speaker("target","New","speaker",connect_id="new")
        app.speakers.active.return_value = target
        self.assertIs(OmaampApp._play_driver(app)[0], target)
        app.speakers.active.assert_called_once_with("", "", "new")
        app.connect.snapshot["track"] = {"path":"spotify:track:abc"}
        self.assertEqual(app.connect.play_target, "old")

    def test_rotating_id_preserves_old_cap_key(self):
        from omaamp.devices.merge import merge
        for cid in ("one", "two"):
            speaker, = merge([], [{"name":"My TV", "type":"TV", "id":cid}], [], [])
            self.assertEqual(speaker.id, "connect:my tv")
            self.assertEqual(speaker.connect_id, cid)
