"""Discovery: Avahi services and BlueZ devices parsed from D-Bus, and the debounced registry."""

import json
import sys
import time
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gi.repository import GLib  # noqa: E402

from omaamp.devices import avahi, bluez  # noqa: E402
from omaamp.devices.base import BtDevice, MdnsService  # noqa: E402
from omaamp.devices.registry import SpeakerRegistry  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "speakers"


def pump(seconds):
    ctx = GLib.MainContext.default()
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        while ctx.pending():
            ctx.iteration(False)
        time.sleep(0.01)


def busctl_plain(value):
    """busctl --json=short variants -> the plain values Gio's unpack() gives."""
    if isinstance(value, dict) and set(value) == {"type", "data"}:
        return busctl_plain(value["data"])
    if isinstance(value, dict):
        return {k: busctl_plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [busctl_plain(v) for v in value]
    return value


class ParseTests(unittest.TestCase):
    def test_parse_resolved_kef(self):
        rec = next(s for s in json.loads((FIX / "avahi_services.json").read_text()) if s["type"] == "_raop._tcp"
                   and s["name"].startswith("8417151A2B3C"))
        txt = [list(f"{k}={v}".encode()) for k, v in rec["txt"].items()]
        args = (2, 0, rec["name"], rec["type"], "local", rec["host"], 0, rec["address"], rec["port"], txt, 4)
        svc = avahi.parse_resolved(args)
        self.assertEqual(svc, MdnsService(rec["name"], "_raop._tcp", "lsxlite-8417151a2b3c.local", "192.168.1.219",
                                          rec["port"]))
        self.assertEqual(svc.txt["am"], "LSX II LT")

    def test_parse_device_from_fixture(self):
        objects = busctl_plain(json.loads((FIX / "bluez_objects.json").read_text()))[0]
        devices = [d for path, ifaces in objects.items() if (d := bluez.parse_device(path, ifaces))]
        self.assertIn(BtDevice("84:17:15:11:22:33", "LSX II LT-1a2b3c", False, False, True, None, "audio-card"), devices)
        self.assertIsNone(bluez.parse_device("/org/bluez/hci0", objects["/org/bluez/hci0"]))

    def test_parse_device_with_battery(self):
        ifaces = {"org.bluez.Device1": {"Address": "AC:80:0A:12:34:56", "Name": "WH-1000XM5", "Paired": True,
                                        "Connected": True, "Trusted": True, "Icon": "audio-headphones"},
                  "org.bluez.Battery1": {"Percentage": 80}}
        dev = bluez.parse_device("/org/bluez/hci0/dev_AC_80_0A_12_34_56", ifaces)
        self.assertEqual(dev.battery, 80)
        self.assertTrue(dev.connected)


class FakeSource:
    def __init__(self, items=()):
        self.services = list(items)
        self.devices = []
        self.started = False

    def start(self):
        self.started = True

    def stop(self):
        self.started = False


class RegistryTests(unittest.TestCase):
    def test_registry_debounces_and_skips_unchanged(self):
        calls = []
        av = FakeSource([MdnsService("48A6B8112233@Hifi", "_raop._tcp", "sonos-1.local", "192.168.1.209", 7000)])
        reg = SpeakerRegistry(calls.append, avahi=av, bluez=FakeSource(), debounce_ms=50)
        reg.start()
        self.assertTrue(av.started)
        reg.update_connect([{"name": "Hifi", "type": "Speaker"}])
        reg.update_connect([{"name": "Hifi", "type": "Speaker"}, {"name": "Phone", "type": "Smartphone"}])
        pump(0.2)
        self.assertEqual(len(calls), 1, "two quick updates, one change")
        self.assertEqual({s.name for s in calls[0]}, {"Hifi", "Phone"})
        reg.update_connect([{"name": "Phone", "type": "Smartphone"}, {"name": "Hifi", "type": "Speaker"}])
        pump(0.2)
        self.assertEqual(len(calls), 1, "same speakers: no change reported")
        reg.stop()

    def test_no_avahi_is_empty_not_fatal(self):
        def no_bus():
            raise GLib.Error("org.freedesktop.DBus.Error.ServiceUnknown")

        browser = avahi.AvahiBrowser(avahi.TYPES, lambda: None, bus_factory=no_bus)
        browser.start()  # must not raise
        self.assertEqual(browser.services, [])
        reader = bluez.BlueZ(lambda: None, bus_factory=no_bus)
        reader.start()
        self.assertEqual(reader.devices, [])



class AvahiInterfaceTests(unittest.TestCase):
    def test_service_seen_on_two_interfaces_survives_losing_one(self):
        """Ethernet and Wi-Fi both see the KEF; Wi-Fi going away must not remove it."""
        from gi.repository import GLib as G

        from omaamp.devices.avahi import AvahiBrowser
        from omaamp.devices.base import MdnsService

        calls, changes = [], []
        bus = types.SimpleNamespace(call=lambda *a, **k: calls.append(a))
        b = AvahiBrowser(on_change=lambda: changes.append(1), bus_factory=lambda: bus)
        name, stype = "8417151A2B3C@LSXIILT", "_kef-info._tcp"

        def item(iface):
            return G.Variant("(iisssu)", (iface, 0, name, stype, "local", 0))

        b._item_new(bus, None, None, None, "ItemNew", item(2))  # Ethernet
        b._item_new(bus, None, None, None, "ItemNew", item(3))  # Wi-Fi
        b._found[(name, stype)] = MdnsService(name, stype, "lsxlite.local", "192.168.1.219", 80, {})
        b._item_remove(bus, None, None, None, "ItemRemove", item(3))
        self.assertEqual(len(b.services), 1, "still seen on Ethernet")
        b._item_remove(bus, None, None, None, "ItemRemove", item(2))
        self.assertEqual(b.services, [])


if __name__ == "__main__":
    unittest.main()
