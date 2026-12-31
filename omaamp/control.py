"""One destination and one volume policy for GTK, MPRIS, the bar and the CLI."""
import json
import os
import re
import tempfile
from pathlib import Path

from gi.repository import Gio, GLib

from . import host, paths
from .speakers import display_name, resolve_speaker, speaker_for_sink, speaker_pref

PATH = "/io/omaamp/Control"
INTERFACE = "io.omaamp.Control1"
STATE = paths.STATE_DIR / "speakers.json"
XML = f"""<node><interface name="{INTERFACE}">
  <method name="Speakers"><arg type="s" direction="out"/></method>
  <method name="PlayOn"><arg type="s" direction="in"/><arg type="s" direction="out"/></method>
  <method name="Volume"><arg type="s" direction="in"/><arg type="i" direction="out"/></method>
  <method name="VolumeFor"><arg type="s" direction="in"/><arg type="s" direction="in"/><arg type="i" direction="out"/></method>
  <method name="Duck"><arg type="b" direction="in"/></method>
  <method name="ShowOutput"/>
  <method name="CallAction"><arg type="s" direction="in"/></method>
</interface></node>"""


def identity(snapshot):
    return tuple(snapshot.get(k) or "" for k in ("device", "device_type", "device_id"))


AMP_DEVICES = ["Hifi"]  # names of outputs whose volume an amplifier sets; "amp_devices" in prefs.json


def local_sink(app):
    if (app.model.snapshot.get("device") or "").casefold() == host.name().casefold():
        return getattr(getattr(app, "pweq", None), "target", "") or app.prefs.get("local_sink") or ""
    return ""


def target(app):
    speaker, driver = app._active_driver()
    sink = local_sink(app)
    if sink and app.speakers:
        local = speaker_for_sink(app.speakers.speakers, sink)
        if local:
            return local, app.speakers.driver(local.id, start=False) if local.kind == "sonos" else None
    return speaker, driver


def amplifier(app, speaker, driver):
    if driver is not None and driver.volume_elsewhere:
        return True
    if speaker and speaker.ambiguous:
        return True
    if speaker and speaker.kind == "sonos":
        return not speaker_pref(app.prefs, speaker.id, "control_volume")
    # Discovery may be incomplete while Spotify already knows the Port.
    if (app.model.snapshot.get("device") or "").casefold() in {n.casefold() for n in app.prefs.get("amp_devices", AMP_DEVICES)}:
        return True
    sink = local_sink(app)
    return bool(sink.startswith("raop") and (not speaker or speaker.kind == "computer"))


def output_icon(app):
    from .outputpanel import ICONS
    speaker, _ = target(app)
    return ICONS.get(speaker.kind if speaker else "", "󰓃")


def output_label(app):
    speaker, driver = target(app)
    name = display_name(speaker, app.prefs) if speaker else app.model.snapshot.get("device") or "Output"
    if amplifier(app, speaker, driver):
        return f"{name} · amp"
    sink = local_sink(app)
    if sink:
        via = " (AirPlay)" if sink.startswith("raop") else " (Bluetooth)" if sink.startswith("bluez") else ""
        return "This computer → " + name + via if name != "This computer" else name
    return f"{name} · {round(app.model.volume_frac * 100)}" if name != "Output" else name


def volume_value(spec, current, cap=None):
    if not spec:
        return current
    if not re.fullmatch(r"[+-]?[0-9]{1,3}", spec):
        raise ValueError("Use a percentage or a change such as +5 or -5")
    n = int(spec) + (current if spec[0] in "+-" else 0)
    return min(max(0, n), 100 if cap is None else cap)


def records(app):
    if not app.speakers:
        return []
    active, driver = target(app)
    rows = []
    for s in app.speakers.speakers:
        on = s is active
        if not on and speaker_pref(app.prefs, s.id, "hidden"):
            continue
        d = app.speakers.driver(s.id, start=False)
        amp = amplifier(app, s, driver) if on else False
        rows.append(dict(id=s.id, name=display_name(s, app.prefs), kind=s.kind, active=on,
                         reachable=bool(d is None or d.state.reachable or s.connect_id),
                         volume=round(app.model.volume_frac * 100) if on and not amp else None,
                         amp=amp))
    rows.sort(key=lambda r: (not r["active"], not speaker_pref(app.prefs, r["id"], "pinned"),
                             speaker_pref(app.prefs, r["id"], "pinned_at", 0), r["name"].casefold()))
    return rows


def write_state(data, path=STATE):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        f.write(data)
    try:
        os.replace(f.name, path)
    finally:
        Path(f.name).unlink(missing_ok=True)


class Control:
    def __init__(self, app):
        self.app = app
        self.last = None
        self.writing = False
        self.pending = False

    def register(self, conn):
        info = Gio.DBusNodeInfo.new_for_xml(XML)
        return conn.register_object(PATH, info.interfaces[0], self.call, None, None)

    def publish(self):
        if self.pending:
            return
        self.pending = True
        GLib.timeout_add(100, self._flush)

    def _flush(self):
        if self.writing:
            return GLib.SOURCE_CONTINUE
        self.pending = False
        data = json.dumps(records(self.app))
        if self.last != data:
            self.writing = True

            def done(ok):
                self.writing = False
                if ok:
                    self.last = data
            self.app.api.run(lambda: (write_state(data), True)[1], done, lambda exc: done(False))
        return GLib.SOURCE_REMOVE

    def call(self, conn, sender, path, iface, method, params, invocation):
        try:
            invocation.return_value(self.dispatch(method, *params.unpack()))
        except (ValueError, KeyError) as e:
            invocation.return_dbus_error(INTERFACE + ".Invalid", str(e))

    def dispatch(self, method, arg=None, expected=None):
        a = self.app
        if method == "Speakers":
            return GLib.Variant("(s)", (json.dumps(records(a)),))
        if method == "PlayOn":
            sp = resolve_speaker(arg, a.speakers.speakers if a.speakers else [], a.prefs)
            if isinstance(sp, list):
                raise ValueError("Matches: " + ", ".join(f"{display_name(s,a.prefs)} ({s.id})" for s in sp)
                                 if sp else "No matching speaker")
            if not a.play_on_speaker(sp.id):
                raise ValueError("Speaker unavailable or ambiguous")
            return GLib.Variant("(s)", (sp.id,))
        if method in ("Volume", "VolumeFor"):
            sp, driver = target(a)
            if method == "VolumeFor" and (not sp or sp.id != expected):
                raise ValueError("The active speaker changed")
            if amplifier(a, sp, driver):
                raise ValueError("Volume is on your amplifier")
            if not a.model.snapshot.get("device"):
                raise ValueError("No active speaker")
            value = volume_value(arg, round(a.model.volume_frac * 100),
                                 speaker_pref(a.prefs, sp.id, "volume_cap") if sp else None)
            if arg:
                a.nudge_volume((value / 100) - a.model.volume_frac)
            return GLib.Variant("(i)", (value,))
        if method == "Duck":
            a.handoff.duck(arg)
        elif method == "ShowOutput":
            a.restore()
            a.show_output_menu(a.window.tiles, 12, 12)
        elif method == "CallAction" and arg in ("pause", "lower", "off"):
            a.prefs.update(call_action=arg, call_autopause=arg == "pause")
            a.prefs.save()
        else:
            raise ValueError("Unknown operation")
        return GLib.Variant("()", ())
