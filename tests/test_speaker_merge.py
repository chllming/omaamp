"""One record per physical speaker, merged from mDNS, Spotify Connect, PipeWire sinks and BlueZ.

The fixture is the LAN as recorded on 2026-12-13 (tools/probe_speakers.py --read).
"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from omaamp.devices.base import BtDevice, MdnsService  # noqa: E402
from omaamp.devices.merge import match_connect, merge  # noqa: E402
from omaamp.outputs import Sink  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "speakers"


def lan_services():
    return [MdnsService(name=s["name"], type=s["type"], host=s["host"], address=s["address"], port=s["port"],
                        txt=s["txt"]) for s in json.loads((FIX / "avahi_services.json").read_text())]


CONNECT = [
    {"id": "k1", "name": "LSX II LT-1a2b3c", "type": "Speaker"},
    {"id": "s1", "name": "Hifi", "type": "Speaker"},
    {"id": "t1", "name": "55\" The Frame", "type": "TV"},
    {"id": "c1", "name": "desktop", "type": "Computer"},
    {"id": "p1", "name": "Kim's iPhone", "type": "Smartphone"},
]
USB = [Sink("alsa_output.usb-0b0e_Jabra_SPEAK_510_USB_50C275B05E07022000-00.analog-stereo",
            "Jabra SPEAK 510 USB Analog Stereo", "usb", 60),
       Sink("omaamp_eq_input", "Omaamp EQ", "other", 61)]


def by_name(speakers):
    return {s.name: s for s in speakers}


class MergeTests(unittest.TestCase):
    def test_lan_merges_to_one_record_per_speaker(self):
        speakers = merge(lan_services(), CONNECT, USB, [])
        names = [s.name for s in speakers]
        self.assertEqual(len(names), len(set(names)), names)
        sp = by_name(speakers)
        kef = sp["LSX II LT-1a2b3c"]
        self.assertEqual((kef.kind, kef.driver, kef.id), ("kef", "kef", "kef:8417151a2b3c"))
        self.assertEqual(set(kef.routes), {"connect", "airplay"})
        self.assertEqual(kef.routes["connect"], "LSX II LT-1a2b3c")
        self.assertEqual(kef.host, "192.168.1.219")
        hifi = sp["Hifi"]
        self.assertEqual((hifi.kind, hifi.driver, hifi.id), ("sonos", "sonos", "sonos:48a6b8112233"))
        self.assertEqual(set(hifi.routes), {"connect", "airplay"})
        self.assertEqual(set(sp["55\" The Frame"].routes), {"connect", "airplay"})
        self.assertEqual(set(sp["Mac Studio"].routes), {"airplay"})
        self.assertEqual(set(sp["MacBook Air"].routes), {"airplay"})
        self.assertEqual(sp["desktop"].kind, "computer")
        self.assertEqual(sp["Kim's iPhone"].kind, "phone")
        self.assertEqual(sp["Jabra SPEAK 510 USB Analog Stereo"].routes, {"local": USB[0].name})
        self.assertNotIn("Omaamp EQ", sp, "Omaamp's own EQ sink is not a speaker")

    def test_ambiguous_name_attaches_no_driver(self):
        twin = [MdnsService("AAAAAAAAAAAA@LSXIILT", "_kef-info._tcp", "lsxlite-aaaaaaaaaaaa.local", "192.168.1.250", 80, {}),
                MdnsService("AAAAAAAAAAAA@LSX II LT-1a2b3c", "_raop._tcp", "lsxlite-aaaaaaaaaaaa.local", "192.168.1.250", 7000, {})]
        speakers = merge(lan_services() + twin, CONNECT, [], [])
        kefs = [s for s in speakers if s.kind == "kef"]
        self.assertEqual(len(kefs), 2)
        self.assertTrue(all(s.driver == "" for s in kefs), "two speakers share the name: no driver")
        self.assertIsNone(match_connect(speakers, "LSX II LT-1a2b3c"))

    def test_match_connect_is_exact_and_unique(self):
        speakers = merge(lan_services(), CONNECT, [], [])
        self.assertEqual(match_connect(speakers, "lsx ii lt-1a2b3c").id, "kef:8417151a2b3c")
        self.assertIsNone(match_connect(speakers, "LSX II"))
        self.assertIsNone(match_connect(speakers, ""))

    def test_bluetooth_sink_joins_its_device(self):
        bt = [BtDevice("AC:80:0A:12:34:56", "WH-1000XM5", True, True, True, 80, "audio-headphones")]
        sinks = [Sink("bluez_output.AC_80_0A_12_34_56.1", "WH-1000XM5", "bluetooth", 70, codec="ldac")]
        sp = by_name(merge([], [], sinks, bt))
        head = sp["WH-1000XM5"]
        self.assertEqual(head.id, "bt:ac:80:0a:12:34:56")
        self.assertEqual(head.kind, "bluetooth")
        self.assertEqual(head.routes, {"bluetooth": "AC:80:0A:12:34:56", "local": sinks[0].name})

    def test_paired_bluetooth_device_without_sink_is_listed(self):
        bt = [BtDevice("11:22:33:44:55:66", "Kitchen speaker", True, False, True, None, "audio-card")]
        sp = by_name(merge([], [], [], bt))
        self.assertEqual(sp["Kitchen speaker"].routes, {"bluetooth": "11:22:33:44:55:66"})

    def test_speaker_bluetooth_joins_the_same_speaker(self):
        """The KEF is also a Bluetooth device with the same name: one card, three routes."""
        bt = [BtDevice("84:17:15:11:22:33", "LSX II LT-1a2b3c", False, False, True, None, "audio-card")]
        speakers = merge(lan_services(), CONNECT, [], bt)
        kefs = [s for s in speakers if s.name == "LSX II LT-1a2b3c"]
        self.assertEqual(len(kefs), 1)
        self.assertEqual(set(kefs[0].routes), {"connect", "airplay", "bluetooth"})
        self.assertEqual(kefs[0].routes["bluetooth"], "84:17:15:11:22:33")


if __name__ == "__main__":
    unittest.main()
