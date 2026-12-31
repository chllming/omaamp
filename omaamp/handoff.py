"""Nonblocking wake, idle timers, and one reversible change per call."""
import time
from gi.repository import GLib

from . import control
from .speakers import speaker_pref


class Handoff:
    def __init__(self, app):
        self.app = app
        self.idle_since = None
        self.idle_target = None
        self.call = None
        self.wake_id = 0

    def destination(self):
        return control.identity(self.app.model.snapshot), control.local_sink(self.app)

    def wake(self, speaker, driver, then):
        self.wake_id += 1
        token = self.wake_id
        if not (driver and "power" in driver.caps and driver.state.power == "standby"
                and self.app.prefs["wake_on_play"]):
            then()
            return
        before = self.destination()
        deadline = time.monotonic() + 6
        driver.set_power(True)
        self.app.model.say("Waking speaker…", 6)

        def wait():
            if token != self.wake_id or self.destination() != before:
                return GLib.SOURCE_REMOVE
            if driver is not self.app.speakers.driver(speaker.id, start=False):
                return GLib.SOURCE_REMOVE
            if driver.state.reachable and driver.state.power == "on":
                then()
                return GLib.SOURCE_REMOVE
            if time.monotonic() >= deadline:
                self.app.model.say("Speaker did not wake. Try again.", 4)
                return GLib.SOURCE_REMOVE
            return GLib.SOURCE_CONTINUE

        GLib.timeout_add(125, wait)

    def tick(self):
        a = self.app
        minutes = a.prefs.get("standby_after_min", 0)
        if not minutes or not a.model.paused or self.call:
            self.idle_since = None
            return GLib.SOURCE_CONTINUE
        if self.idle_since is None or self.destination() != self.idle_target:
            self.idle_target, self.idle_since = self.destination(), time.monotonic()
        if time.monotonic() - self.idle_since >= minutes * 60:
            self.standby()
            self.idle_since = time.monotonic()
        return GLib.SOURCE_CONTINUE

    def standby(self, quitting=False):
        if quitting and not self.app.prefs.get("standby_on_quit"):
            return False
        _, driver = self.app._active_driver()
        if driver and "power" in driver.caps and driver.state.reachable and driver.state.power == "on":
            if not quitting and driver.state.playing:
                return False
            driver.set_power(False)
            return True
        return False

    def duck(self, on):
        a = self.app
        if on:
            if self.call or not a.model.playing:
                return
            sp, driver = control.target(a)
            if control.amplifier(a, sp, driver):
                a.action("pause")
                self.call = self.destination(), None, None
                return
            volume = round(a.model.volume_frac * 100)
            lower = round(volume * min(100, max(0, a.prefs["call_lower_pct"])) / 100)
            cap = speaker_pref(a.prefs, sp.id, "volume_cap") if sp else None
            lower = min(lower, cap) if cap is not None else lower
            a.set_volume(lower / 100, True)
            self.call = self.destination(), volume, lower
        elif self.call:
            (device, volume, lower), self.call = self.call, None
            if device != self.destination():
                return
            if volume is None:
                if a.model.paused and a.prefs.get("call_autoresume"):
                    a.action("play")
            elif round(a.model.volume_frac * 100) == lower:
                a.set_volume(volume / 100, True)
