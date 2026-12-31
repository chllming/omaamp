"""Names are for display and selection. Driver and route identity remain stable."""
import unittest
from unittest.mock import patch

from omaamp.devices.base import Speaker
from omaamp.devices.merge import match_connect, merge
from omaamp.outputpanel import speaker_rows
from omaamp.speakers import display_name, resolve_speaker, set_speaker_pref, visible_rows
from test_speaker_merge import CONNECT, lan_services


class SpeakerNamesTests(unittest.TestCase):
    def setUp(self):
        self.prefs = {}
        self.speakers = merge(lan_services(), CONNECT, [], [])
        self.kef = match_connect(self.speakers, "", device_id="k1")
        self.sonos = match_connect(self.speakers, "", device_id="s1")
        self.phone = match_connect(self.speakers, "", device_id="p1")

    def test_default_name_drops_serial(self):
        self.assertEqual(display_name(self.kef, self.prefs), "LSX II LT")
        self.assertEqual(display_name(Speaker("id", "Home-Office", "speaker"), {}), "Home-Office")

    @patch("omaamp.host.name", return_value="desktop")
    def test_this_computer(self, _host):
        computer = match_connect(self.speakers, "", device_id="c1")
        self.assertEqual(display_name(computer, {}), "This computer")
        self.assertEqual(display_name(Speaker("id", "Remote", "computer"), {}), "Remote")

    def test_nickname_is_display_only(self):
        set_speaker_pref(self.prefs, self.kef.id, "name", self.phone.name)
        self.assertEqual(display_name(self.kef, self.prefs), self.phone.name)
        self.assertEqual(match_connect(self.speakers, self.phone.name).connect_id, "p1")
        self.assertEqual(self.kef.routes["connect"], CONNECT[0]["name"])
        self.assertEqual(self.kef.connect_id, "k1")
        set_speaker_pref(self.prefs, self.kef.id, "name", None)
        self.assertEqual(display_name(self.kef, self.prefs), "LSX II LT")

    def test_active_speaker_never_hidden(self):
        for sp in (self.kef, self.phone):
            set_speaker_pref(self.prefs, sp.id, "hidden", True)
        rows = speaker_rows(self.speakers, self.phone.name, "", self.prefs)
        visible = visible_rows(rows, self.prefs, self.phone.id)
        self.assertEqual(visible[0].speaker_id, self.phone.id)
        self.assertNotIn(self.kef.id, [r.speaker_id for r in visible])
        self.assertEqual(len(visible_rows(rows, self.prefs, self.phone.id, True)), len(rows))

    def test_pinned_order(self):
        rows = speaker_rows(self.speakers, self.kef.name, "", self.prefs)
        for sp in (self.phone, self.sonos):
            set_speaker_pref(self.prefs, sp.id, "pinned", True)

        def order():
            return [r.speaker_id for r in visible_rows(rows, self.prefs, self.kef.id)][:3]

        self.assertEqual(order(), [self.kef.id, self.phone.id, self.sonos.id])
        set_speaker_pref(self.prefs, self.phone.id, "pinned", False)
        set_speaker_pref(self.prefs, self.phone.id, "pinned", True)
        self.assertEqual(order(), [self.kef.id, self.sonos.id, self.phone.id])

    def test_resolve_by_nickname_and_prefix(self):
        set_speaker_pref(self.prefs, self.kef.id, "name", "Lounge")
        for query in ("Lounge", " lounge ", "LOU", self.kef.id, self.kef.name, "lsx ii"):
            self.assertIs(resolve_speaker(query, self.speakers, self.prefs), self.kef)
        for query in ("", "no such device"):
            self.assertEqual(resolve_speaker(query, self.speakers, self.prefs), [])

    def test_ambiguous_speaker_lists_matches(self):
        for sp in (self.kef, self.sonos):
            set_speaker_pref(self.prefs, sp.id, "name", "Lounge")
        for query in ("lounge", "lo"):
            self.assertCountEqual(resolve_speaker(query, self.speakers, self.prefs), [self.kef, self.sonos])
