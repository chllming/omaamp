"""What a Mac does differently, checked on any computer."""

import os
import unittest
from types import SimpleNamespace
from unittest import mock

from omaamp import host, macaudio
from omaamp.devices import bonjour, registry
from omaamp.scene import link


def info(addresses=("192.168.1.5",), props=None, server="lsx.local.", port=80):
    return SimpleNamespace(parsed_addresses=lambda: list(addresses), properties=props or {}, server=server, port=port)


class HostTests(unittest.TestCase):
    def test_a_mac_goes_by_its_computer_name(self):
        host._mac_name.cache_clear()
        with mock.patch.object(host, "MAC", True), \
             mock.patch.object(host.subprocess, "run", return_value=SimpleNamespace(stdout="My Mac\n")):
            self.assertEqual(host.name(), "My Mac")
        host._mac_name.cache_clear()

    def test_without_a_computer_name_the_host_name_does(self):
        host._mac_name.cache_clear()
        with mock.patch.object(host, "MAC", True), mock.patch.object(host.subprocess, "run", side_effect=OSError), \
             mock.patch.object(host.socket, "gethostname", return_value="My-Mac.local"):
            self.assertEqual(host.name(), "My-Mac")
        host._mac_name.cache_clear()

    def test_spawn_survives_a_missing_program(self):
        self.assertFalse(host.spawn("/nonexistent/omaamp-test"))


class MacPlayerTests(unittest.TestCase):
    def app(self, device="", connected=True):
        from omaamp.app import OmaampApp

        a = OmaampApp(isolated=True)
        a.api = SimpleNamespace(connected=connected)
        a.model.snapshot = dict(device=device)
        a.prefs["backend"] = "connect"
        return a

    def on_a_mac(self, sound):
        for p in (mock.patch.object(host, "MAC", True), mock.patch.object(host, "name", lambda: "My Mac"),
                  mock.patch.object(macaudio, "available", lambda: sound)):
            p.start()
            self.addCleanup(p.stop)

    def test_an_old_mac_promises_no_equalizer_and_no_microphone(self):
        self.on_a_mac(False)
        for device in ("My Mac", ""):
            self.assertEqual(self.app(device).eq_mode(), "plain")
        a = self.app("Hall")
        a.model.snapshot["state"] = "playing"
        self.assertEqual((a.eq_mode(), a.model.playing, a.plays_elsewhere()), ("remote", True, False))

    def test_a_mac_has_the_equalizer_and_the_room(self):
        self.on_a_mac(True)
        a = self.app("My Mac")
        self.assertEqual(a.eq_mode(), "local")
        a.pweq.refused = True  # Spotify plays and nothing arrives
        self.assertEqual(a.eq_mode(), "plain")
        a = self.app("Hall")
        a.model.snapshot["state"] = "playing"
        self.assertTrue(a.plays_elsewhere())

    def test_there_is_no_engine_to_fall_back_on(self):
        a = self.app()
        a.prefs["backend"] = "engine"
        self.assertTrue(a.uses_engine)
        with mock.patch.object(host, "MAC", True):
            self.assertFalse(a.uses_engine)


class BonjourTests(unittest.TestCase):
    def test_a_service_looks_like_avahis(self):
        s = bonjour.service("_raop._tcp", "84171507@LSX II._raop._tcp.local.", info(props={b"am": b"LSX", b"x": None}))
        self.assertEqual((s.name, s.type, s.host, s.address, s.port), ("84171507@LSX II", "_raop._tcp", "lsx.local",
                                                                      "192.168.1.5", 80))
        self.assertEqual(s.txt, {"am": "LSX", "x": ""})

    def test_ipv6_alone_is_no_address(self):
        self.assertIsNone(bonjour.service("_raop._tcp", "a._raop._tcp.local.", info(addresses=("fe80::1",))))

    def test_changes_are_told_once_and_removals_too(self):
        told = []
        b = bonjour.BonjourBrowser(("_raop._tcp",), lambda: told.append(1))
        b._zc = object()
        s = bonjour.service("_raop._tcp", "a._raop._tcp.local.", info())
        b._came("a._raop._tcp.local.", s)
        b._came("a._raop._tcp.local.", s)
        self.assertEqual((len(told), b.services), (1, [s]))
        b._gone("_raop._tcp", "a._raop._tcp.local.")
        self.assertEqual((len(told), b.services), (2, []))

    def test_a_mac_offers_no_airplay_route(self):
        out = []
        devices = SimpleNamespace(services=[bonjour.service("_raop._tcp", "8417151A2B3C@Hall._raop._tcp.local.", info()),
                                            bonjour.service("_sonos._tcp", "RINCON_8417151A2B3C014@Den._sonos._tcp.local.",
                                                            info(server="den.local."))])
        with mock.patch.object(registry.host, "MAC", True):
            r = registry.SpeakerRegistry(out.append, avahi=devices, bluez=SimpleNamespace(devices=[]))
            r._remerge()
        self.assertEqual([(s.name, s.routes) for s in out[0]], [("Den", {})])


class SharedFileTests(unittest.TestCase):
    def test_frames_work_without_memfd(self):
        with mock.patch.object(link, "os", SimpleNamespace(**{k: getattr(os, k) for k in ("unlink", "ftruncate", "close")})):
            ours = link.Frames()
            ours.write(1, b"abcd")
            self.assertEqual(ours.read(1, 4), b"abcd")
            ours.close()


if __name__ == "__main__":
    unittest.main()
