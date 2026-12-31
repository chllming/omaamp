"""The Output popover, with one line per speaker and a detail page for routes and settings."""

from __future__ import annotations

import subprocess
import threading
import time
from dataclasses import dataclass, field

from gi.repository import Gdk, GLib, Gtk

from . import host
from .menus import release
from .bluetooth import bt_codecs, sink_address
from .devices.merge import match_connect, merge
from .devices.sonos import AMP_NOTE
from .model import EQ_PRESETS
from .speakers import display_name, speaker_for_sink, speaker_pref, visible_rows

ROUTE_ORDER = ("connect", "airplay", "bluetooth", "local")
ROUTE_LABELS = {"connect": "Spotify Connect", "airplay": "AirPlay", "bluetooth": "Bluetooth",
                "local": "Through this computer"}
SOURCE_LABELS = {"wifi": "Wi-Fi", "bluetooth": "Bluetooth", "tv": "TV", "optical": "Optical", "usb": "USB",
                 "network": "Network", "line_in": "Line-in", "coaxial": "Coaxial", "analog": "Analog"}
AIRPLAY_FAILED = "AirPlay did not play from this computer; use Spotify Connect"
AIRPLAY_TIP = "Through this computer over AirPlay: Omaamp's EQ applies; the sound runs about 0.3–1.8 s behind"
ICONS = {"kef": "󰓃", "sonos": "󰓃", "speaker": "󰓃", "tv": "󰔂", "computer": "󰟀", "phone": "󰄜", "usb": "󰕾",
         "hdmi": "󰡁", "bluetooth": "󰂯", "airplay": "󰀂"}


@dataclass
class Row:
    speaker_id: str
    icon: str
    name: str
    kind: str
    status: str
    routes: list = field(default_factory=list)  # (route, label, active)
    active: bool = False
    expanded: bool = False
    primary_action: str = ""
    bluetooth: str = ""
    has_driver: bool = False
    reachable: bool = True
    volume: int | None = None
    volume_enabled: bool = False
    cap: int | None = None
    power: bool | None = None
    sources: list = field(default_factory=list)
    source: str = ""
    note: str = ""
    transport: bool = False
    line_in: bool = False
    dsp: bool = False
    playing: bool = False

    def shape(self) -> tuple:
        controls = (self.volume_enabled, self.cap, self.power is None, tuple(self.sources),
                    self.transport, self.line_in, self.dsp) if self.expanded else ()
        return (self.speaker_id, self.primary_action, self.expanded, self.bluetooth, controls)


def speaker_rows(speakers, active_device: str, local_sink: str, prefs: dict, drivers: dict | None = None,
                 device_type: str = "", device_id: str = "", missing_kinds=(), overlay=None,
                 volume_pct: int | None = None, playing: bool | None = None) -> list[Row]:
    drivers = drivers or {}
    sink = speaker_for_sink(speakers, local_sink)
    active = sink or match_connect(speakers, active_device, device_type, device_id)
    out = []
    for sp in speakers:
        routes = []
        airplay_failed = speaker_pref(prefs, sp.id, "airplay_ok") is False
        for route in ROUTE_ORDER:
            if route not in sp.routes or (route == "airplay" and airplay_failed):
                continue
            if sp.ambiguous and not (route == "connect" and sp.connect_id):
                continue
            if route == "local" and "bluetooth" in sp.routes:
                continue  # PipeWire's Bluetooth sink and the BlueZ device are the same route
            if sp is sink:
                on = route == ("airplay" if local_sink == sp.routes.get("airplay") else
                               "bluetooth" if "bluetooth" in sp.routes else "local")
            else:
                on = sp is active and route == "connect"
            routes.append((route, ROUTE_LABELS[route], on))
        row = Row(sp.id, ICONS.get(sp.kind, "󰓃"), display_name(sp, prefs), sp.kind, "", routes,
                  active=sp is active, expanded=sp is active, primary_action=routes[0][0] if routes else "",
                  bluetooth=sp.routes.get("bluetooth", "").upper(), cap=speaker_pref(prefs, sp.id, "volume_cap"))
        if airplay_failed and "airplay" in sp.routes:
            row.note = AIRPLAY_FAILED
        d = drivers.get(sp.id)
        if d is None:
            local_label = {"usb": "USB", "hdmi": "HDMI"}.get(sp.kind, "Local")
            labels = [label if r != "local" else local_label for r, label, _ in routes]
            row.status = ("Playing" if playing else "Selected") if row.active else " · ".join(labels)
        else:
            st, caps = overlay(sp.id, d.state) if overlay else d.state, d.caps
            row.has_driver, row.reachable = True, bool(st.reachable)
            if not st.reachable:
                row.status = st.note or "Not reachable"
            else:
                row.volume_enabled = "volume" in caps and st.volume is not None
                row.volume = st.volume
                row.power = (st.power == "on") if "power" in caps and st.power else None
                row.sources = list(d.sources()) if "source" in caps else []
                row.source = st.source
                row.note = st.note or row.note
                row.transport, row.line_in, row.dsp = "transport" in caps, "line_in" in caps, "dsp" in caps
                row.playing = st.playing
                if st.power == "standby":
                    row.status = "Standby"
                else:
                    parts = ["Playing" if st.playing else "Ready"]
                    if st.source:
                        parts.append(SOURCE_LABELS.get(st.source, st.source.replace("_", " ").title()))
                    if row.volume_enabled:
                        parts.append(f"{st.volume}%")
                    row.status = " · ".join(parts)
        if sp.ambiguous:
            row.note = "Two devices share this name"
        elif sp.driver in missing_kinds:
            row.note = "Speaker library missing · omaamp doctor"
        amp = (sp.kind == "sonos" and not speaker_pref(prefs, sp.id, "control_volume")) or (
            d is not None and (d.volume_elsewhere or d.state.fixed_volume))
        if amp:
            row.volume_enabled, row.volume = False, None
            if AMP_NOTE not in row.note and (row.active or not row.note):
                row.note = " · ".join(filter(None, (row.note, AMP_NOTE)))
        elif row.active and not row.volume_enabled and volume_pct is not None and not sp.ambiguous and d is None:
            row.volume_enabled, row.volume = True, volume_pct
        out.append(row)
    return visible_rows(out, prefs, active.id if active else "", show_hidden=True)


def detail_routes(row: Row) -> list:
    return [(route, "AirPlay through Omaamp" if route == "airplay" else label, on)
            for route, label, on in row.routes]


def hidden_count(rows: list[Row], prefs: dict) -> int:
    return sum(1 for r in rows if not r.active and speaker_pref(prefs, r.speaker_id, "hidden"))


def panel_height(window_height: int, content_height: int) -> int:
    return min(max(1, window_height - 48), content_height)


@dataclass
class BtRow:
    address: str
    name: str
    status: str
    connected: bool
    paired: bool
    battery: int | None
    preferred: bool
    codecs: list = field(default_factory=list)
    codec: str = ""
    card: str = ""


def airplay_route(speaker) -> str | None:
    """The PipeWire AirPlay output for a speaker, once discovery has made one."""
    handle = speaker.routes.get("airplay") or ""
    return handle if handle.startswith("raop_sink.") else None


def bt_rows(devices, sinks, cards: dict, prefs: dict) -> list[BtRow]:
    """Bluetooth audio devices: paired ones, ones found by a scan, and whichever has an output now."""
    with_sink = {sink_address(s.name) for s in sinks}
    preferred = (prefs.get("bt_preferred") or "").upper()
    out = []
    for d in devices:
        addr = d.address.upper()
        if not (d.icon.startswith("audio") or addr in with_sink or addr == preferred):
            continue
        if d.connected:
            status = "Connected" + (f" · {d.battery}%" if d.battery is not None else "")
        else:
            status = "Paired" if d.paired else "Not paired"
        card = "bluez_card." + addr.replace(":", "_")
        codecs, codec = bt_codecs(cards.get(card) or {}) if d.connected else ([], "")
        out.append(BtRow(addr, d.name, status, d.connected, d.paired, d.battery, addr == preferred, codecs, codec,
                         card if codecs else ""))
    out.sort(key=lambda r: (not r.connected, not r.paired, r.name.casefold()))
    return out


def preset_for_sink(speakers, sink_name: str, prefs: dict) -> str | None:
    """The EQ preset remembered for the speaker behind a PipeWire sink, if any."""
    sp = speaker_for_sink(speakers, sink_name)
    return speaker_pref(prefs, sp.id, "eq_preset") if sp else None


# ------------------------------------------------------------------- GTK
def _label(text: str, *classes, xalign=0.0, ellipsize=True) -> Gtk.Label:
    lab = Gtk.Label(label=text, xalign=xalign)
    for c in classes:
        lab.add_css_class(c)
    if ellipsize:
        from gi.repository import Pango
        lab.set_ellipsize(Pango.EllipsizeMode.END)
    return lab


def _button(text: str, callback, *classes, tooltip: str = "") -> Gtk.Button:
    b = Gtk.Button(label=text)
    for c in classes:
        b.add_css_class(c)
    if tooltip:
        b.set_tooltip_text(tooltip)
    b.connect("clicked", lambda _b: callback())
    return b


def _choice(label: str, labels: list[str], values: list, current, callback) -> Gtk.Box:
    box = Gtk.Box(spacing=4)
    name = _label(label, "dim")
    name.set_hexpand(True)
    box.append(name)
    dropdown = Gtk.DropDown.new_from_strings(labels)
    dropdown.set_tooltip_text(label)
    if current in values:
        dropdown.set_selected(values.index(current))
    dropdown.connect("notify::selected", lambda dd, _p: callback(values[dd.get_selected()]))
    box.append(dropdown)
    return box


class SpeakerLine:
    def __init__(self, panel: "OutputPanel", row: Row):
        self.panel, self.row = panel, row
        sid = row.speaker_id
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.box.add_css_class("card")
        self.box.add_css_class("speaker-line")
        top = Gtk.Box(spacing=4)
        self.destination = _button("", lambda: panel.play(self.row, self.row.primary_action), "destination")
        self.destination.set_hexpand(True)
        self.destination.set_sensitive(bool(row.primary_action))
        content = Gtk.Box(spacing=4)
        content.append(_label(row.icon, "icon", ellipsize=False))
        self.name = _label(row.name, "name")
        self.name.set_max_width_chars(17)
        self.name.set_hexpand(True)
        content.append(self.name)
        self.status = _label("", "sub", xalign=1)
        self.status.set_max_width_chars(14)
        content.append(self.status)
        self.destination.set_child(content)
        top.append(self.destination)
        top.append(_button("▸", lambda: panel.show_detail(sid), "chip", tooltip="Speaker settings"))
        self.box.append(top)
        self.scale = self.power = self.source = self.play = self.settings = None
        self._drag_until = 0.0
        self._final = 0
        self.note = _label("", "dim", ellipsize=False)
        self.note.set_wrap(True)
        self.note.set_max_width_chars(30)
        self.box.append(self.note)
        if row.expanded:
            self.box.add_css_class("active")
            self._controls()
        self.update(row)

    def _controls(self):
        row, panel, sid = self.row, self.panel, self.row.speaker_id
        app = panel.app
        if row.volume_enabled:
            vol = Gtk.Box(spacing=6)
            vol.append(_label("Volume", "dim", ellipsize=False))
            self.scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
            self.scale.set_hexpand(True)
            self.scale.set_draw_value(False)
            if row.cap is not None:
                self.scale.add_mark(row.cap, Gtk.PositionType.BOTTOM, None)
            self.scale.set_value(row.volume or 0)
            self._handler = self.scale.connect("value-changed", self._volume_changed)
            vol.append(self.scale)
            self.value = _label(f"{row.volume}%", "dim", ellipsize=False)
            vol.append(self.value)
            self.box.append(vol)

        controls = Gtk.Box(spacing=4)
        if row.power is not None:
            self.power = Gtk.Switch(active=row.power, valign=Gtk.Align.CENTER)
            self.power.set_tooltip_text("Power")
            self._power_handler = self.power.connect(
                "notify::active", lambda s, _p: panel.act(app.speaker_action, sid, "power", s.get_active()))
            controls.append(_label("Power", "dim", ellipsize=False))
            controls.append(self.power)
        if len(row.sources) > 1 and not row.line_in:
            labels = [SOURCE_LABELS.get(s, s) for s in row.sources]
            self.source = Gtk.DropDown.new_from_strings(labels)
            self.source.set_tooltip_text("Source")
            self.source.set_hexpand(True)
            if row.source in row.sources:
                self.source.set_selected(row.sources.index(row.source))
            self._source_handler = self.source.connect(
                "notify::selected", lambda dd, _p: panel.act(app.speaker_action, sid, "source",
                                                              row.sources[dd.get_selected()]))
            controls.append(self.source)
        if row.transport:
            controls.append(_button("󰒮", lambda: panel.act(app.speaker_action, sid, "previous"), "chip",
                                    tooltip="Previous"))
            self.play = _button("󰏤" if row.playing else "󰐊",
                                lambda: panel.act(app.speaker_action, sid, "pause" if self.row.playing else "play"),
                                "chip", tooltip="Play or pause")
            controls.append(self.play)
            controls.append(_button("󰒭", lambda: panel.act(app.speaker_action, sid, "next"), "chip", tooltip="Next"))
        if row.line_in:
            self.line_in = _button("Line-in", lambda: panel.act(app.speaker_action, sid, "line_in"), "chip")
            controls.append(self.line_in)
        if controls.get_first_child() is not None:
            self.box.append(controls)
        if row.dsp:
            self.settings = _button("Sound settings", panel.open_settings, "chip")
            self.box.append(self.settings)

    def _volume_changed(self, scale) -> None:
        pct = int(round(scale.get_value()))
        self._drag_until = time.monotonic() + 1.0
        self.value.set_label(f"{pct}%")
        self.panel.app.set_speaker_volume(self.row.speaker_id, pct, final=False)
        if self._final:
            GLib.source_remove(self._final)
        self._final = GLib.timeout_add(300, self._send_final)

    def _send_final(self) -> bool:
        self._final = 0
        if self.panel.active_id == self.row.speaker_id:
            self.panel.app.set_speaker_volume(self.row.speaker_id, int(round(self.scale.get_value())), final=True)
        return GLib.SOURCE_REMOVE

    def update(self, row: Row) -> None:
        self.row = row
        self.name.set_label(row.name)
        status = row.status.split(" · ")[0]
        if status == "Spotify Connect":
            status = "Connect"
        if row.bluetooth and row.kind == "bluetooth" and row.bluetooth in self.panel.bts:
            status = self.panel.bts[row.bluetooth].status
        if row.note and row.note != AMP_NOTE and not row.expanded:
            status = "Same name" if row.note.startswith("Two devices") else "See details"
        self.status.set_label(status)
        self.note.set_label(row.note)
        self.note.set_visible(row.expanded and bool(row.note))
        self.destination.set_tooltip_text("\n".join(filter(None, (row.name, row.status, row.note))))
        if self.scale is not None and row.volume is not None and time.monotonic() > self._drag_until:
            self.scale.handler_block(self._handler)
            self.scale.set_value(row.volume)
            self.scale.handler_unblock(self._handler)
            self.value.set_label(f"{row.volume}%")
        if row.line_in and row.expanded:
            self.line_in.set_sensitive(row.source != "line_in")
        if self.power is not None and row.power is not None and self.power.get_active() != row.power:
            self.power.handler_block(self._power_handler)
            self.power.set_active(row.power)
            self.power.handler_unblock(self._power_handler)
        if self.source is not None and row.source in row.sources:
            self.source.handler_block(self._source_handler)
            self.source.set_selected(row.sources.index(row.source))
            self.source.handler_unblock(self._source_handler)
        if self.play is not None:
            self.play.set_label("󰏤" if row.playing else "󰐊")


class DetailPage:
    def __init__(self, panel: "OutputPanel", row: Row):
        self.panel, self.sid = panel, row.speaker_id
        app, sid = panel.app, self.sid
        self.box = box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7)
        box.add_css_class("card")
        top = Gtk.Box(spacing=6)
        top.append(_button("‹ Back", panel.back, "chip"))
        self.title = _label(row.name, "name")
        top.append(self.title)
        box.append(top)
        self.entry = Gtk.Entry(placeholder_text="Default name", max_length=80)
        self.entry.add_css_class("change-name")
        self.entry.set_text(speaker_pref(app.prefs, sid, "name") or "")
        self.entry.connect("activate", lambda _: self.save_name())
        box.append(_label("Name", "dim"))
        box.append(self.entry)

        self.note = _label("", "dim", ellipsize=False)
        self.note.set_wrap(True)
        self.note.set_max_width_chars(30)
        box.append(self.note)
        self.route_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        box.append(self.route_box)
        self._route_shape = self._bt_shape = None

        caps = [None, 40, 60, 80]
        if row.cap not in caps:
            caps.append(row.cap)  # limits saved by older versions were arbitrary percentages
        box.append(_choice("Volume limit", [f"{cap}%" if cap is not None else "None" for cap in caps],
                           caps, row.cap, lambda cap: panel.act(app.set_speaker_pref, sid, "volume_cap", cap)))
        box.append(_choice("EQ preset", ["None", *EQ_PRESETS], [None, *EQ_PRESETS],
                           speaker_pref(app.prefs, sid, "eq_preset"),
                           lambda preset: panel.act(app.set_speaker_pref, sid, "eq_preset", preset)))
        for key, label in (("pinned", "Pin to top"), ("hidden", "Hide from the list")):
            check = Gtk.CheckButton(label=label, active=bool(speaker_pref(app.prefs, sid, key)))
            check.connect("toggled", lambda c, k=key: panel.act(app.set_speaker_pref, sid, k, c.get_active()))
            box.append(check)
        self.bt_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.append(self.bt_box)
        self.update(row)

    def save_name(self):
        name = self.entry.get_text().strip() or None
        if name != speaker_pref(self.panel.app.prefs, self.sid, "name"):
            self.panel.app.set_speaker_pref(self.sid, "name", name)

    def update(self, row):
        self.title.set_label(row.name)
        self.note.set_label(row.note)
        self.note.set_visible(bool(row.note))
        routes = detail_routes(row)
        if self._route_shape != routes:
            self._route_shape = routes
            _clear(self.route_box)
            if routes:
                self.route_box.append(_label("Play through", "heading"))
            group = None
            buttons = []
            for route, label, active in routes:
                choice = Gtk.CheckButton(label=label)
                if group is not None:
                    choice.set_group(group)
                else:
                    group = choice
                choice.set_active(active)
                if route == "airplay":
                    choice.set_tooltip_text(AIRPLAY_TIP)
                self.route_box.append(choice)
                buttons.append((route, choice))
            for route, choice in buttons:
                choice.connect("toggled", lambda c, r=route: self.panel.play(row, r) if c.get_active() else None)
        bt = self.panel.bts.get(row.bluetooth)
        if self._bt_shape != bt:
            self._bt_shape = bt
            _clear(self.bt_box)
            if bt:
                self._bluetooth(bt)

    def _bluetooth(self, bt: BtRow):
        panel, box = self.panel, self.bt_box
        app = panel.app
        box.append(_label("Bluetooth", "heading"))
        status = Gtk.Box(spacing=4)
        label = _label(bt.status, "dim")
        label.set_hexpand(True)
        status.append(label)
        action = "pair" if not bt.paired else "disconnect" if bt.connected else "connect"
        status.append(_button(action.capitalize(), lambda: panel.act(app.bt_action, bt.address, action), "chip"))
        box.append(status)
        if len(bt.codecs) > 1:
            box.append(_choice("Bluetooth codec", [c.upper() for c in bt.codecs], bt.codecs, bt.codec,
                               lambda codec: panel.act(app.set_bt_codec, bt.card, codec)))
        if bt.paired:
            pref = Gtk.CheckButton(label="Reconnect at start", active=bt.preferred)
            pref.connect("toggled", lambda c: panel.act(app.set_bt_pref, "bt_preferred",
                                                       bt.address if c.get_active() else ""))
            box.append(pref)
        if bt.preferred:
            follow = Gtk.CheckButton(label="Play here when it connects", active=bool(app.prefs.get("bt_follow")))
            follow.connect("toggled", lambda c: panel.act(app.set_bt_pref, "bt_follow", c.get_active()))
            box.append(follow)


def _clear(box: Gtk.Box):
    while child := box.get_first_child():
        box.remove(child)


class OutputPanel:
    def __init__(self, app, drivers: dict | None = None):
        self.app, self._drivers = app, drivers
        self.pop: Gtk.Popover | None = None
        self.lines: dict[str, SpeakerLine] = {}
        self.detail: DetailPage | None = None
        self.active_id = ""
        self.show_hidden = False
        self._shape = None
        self._timer = 0
        self._reading = False
        self._sink, self._cards, self._airplay = "", {}, False
        self._sink_device = None

    def _device(self):
        snap = self.app.model.snapshot
        return snap.get("device"), snap.get("device_id")

    def _poll(self):
        """Read PipeWire on a worker only while the popover is open."""
        if self._reading:
            return GLib.SOURCE_CONTINUE
        self._reading = True
        device = self._device()

        def apply(sink, cards, airplay):
            self._reading = False
            self._sink_device, self._sink, self._cards, self._airplay = device, sink, cards, airplay
            self.refresh()
            return GLib.SOURCE_REMOVE

        def read():
            values = "", {}, False
            try:
                values = self.app.current_local_sink(), self.app.bt_cards(), self.app.airplay_on()
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
            finally:
                GLib.idle_add(apply, *values)

        threading.Thread(target=read, daemon=True, name="omaamp-outputs").start()
        return GLib.SOURCE_CONTINUE

    def rows(self) -> list[Row]:
        app, hub = self.app, self.app.speakers
        snap = app.model.snapshot
        speakers = hub.speakers if hub else merge([], app.connect.devices if app.connect else [],
                                                 app._sink_cache, app.bt_devices())
        missing, drivers = set(), {}
        if self._drivers is not None:
            drivers = self._drivers
        elif hub:
            for sp in speakers:
                if not sp.driver:
                    continue
                if not hub.library_ok(sp.driver):
                    missing.add(sp.driver)
                else:
                    drivers[sp.id] = hub.driver(sp.id)
        sink = self._sink if self._sink_device == self._device() else ""
        return speaker_rows(speakers, snap.get("device") or "", sink, app.prefs, drivers,
                            snap.get("device_type"), snap.get("device_id"), missing, hub.overlay if hub else None,
                            snap.get("volume_pct"), snap.get("state") == "playing")

    def build(self, width=360, height=760) -> Gtk.Widget:
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT,
                               transition_duration=150, vhomogeneous=False)
        self.stack.add_css_class("omaamp-output-body")
        self.stack.set_size_request(min(380, max(1, width - 24)), -1)
        self.pages = {}
        for page in ("list", "detail"):
            scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True,
                                        max_content_height=panel_height(height, height))
            self.pages[page] = scroll
            self.stack.add_named(scroll, page)
        self.detail = None
        self._shape = None
        self._update()
        return self.stack

    def _list(self, rows, hidden):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        self.lines = {}
        groups = {"Speakers": [], "This computer": [], "Bluetooth": []}
        for row in rows:
            section = "Speakers"
            if not row.active and not speaker_pref(self.app.prefs, row.speaker_id, "pinned"):
                if row.kind == "bluetooth":
                    section = "Bluetooth"
                elif row.primary_action == "local":
                    section = "This computer"
            groups[section].append(row)
        for heading, group in groups.items():
            if not group:
                continue
            box.append(_label(heading, "heading"))
            for row in group:
                line = SpeakerLine(self, row)
                self.lines[row.speaker_id] = line
                box.append(line.box)
        if not rows:
            box.append(_label("No speakers found yet", "dim"))
        foot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        foot.add_css_class("foot")
        actions = Gtk.Box(spacing=4)
        self.airplay = _button("", lambda: self.act(self.app.toggle_airplay), "chip")
        if self.app.has_sound:
            actions.append(_button("Find Bluetooth", lambda: self.act(self.app.bt_action, "", "scan"), "chip"))
            actions.append(self.airplay)
        actions.append(_button("↻", self.app.refresh_outputs, "chip", tooltip="Refresh"))
        foot.append(actions)
        if hidden:
            title = "Hide again" if self.show_hidden else f"Show hidden ({hidden})"
            foot.append(_button(title, self._toggle_hidden, "chip"))
        box.append(foot)
        return box

    def _toggle_hidden(self):
        self.show_hidden = not self.show_hidden
        self._update()

    def _update(self):
        rows = self.rows()
        self.active_id = next((r.speaker_id for r in rows if r.active), "")
        hidden = hidden_count(rows, self.app.prefs)
        self.bts = {b.address: b for b in bt_rows(self.app.bt_devices(), self.app._sink_cache, self._cards,
                                                 self.app.prefs)}
        visible = visible_rows(rows, self.app.prefs, self.active_id, self.show_hidden)
        shape = (tuple((r.shape(), speaker_pref(self.app.prefs, r.speaker_id, "pinned")) for r in visible),
                 hidden, self.show_hidden)
        if shape != self._shape:
            self._shape = shape
            self._fill("list", self._list(visible, hidden))
        else:
            for row in visible:
                self.lines[row.speaker_id].update(row)
        self.airplay.set_label("AirPlay…" if host.MAC else "AirPlay on" if self._airplay else "Find AirPlay")
        if self.detail:
            current = next((r for r in rows if r.speaker_id == self.detail.sid), None)
            if current:
                self.detail.update(current)
            else:
                self.back()

    def _fill(self, page, widget):
        old = self.pages[page].get_child()
        self.pages[page].set_child(widget)
        if old:
            release(old)

    def show_detail(self, sid):
        self.detail = DetailPage(self, self.lines[sid].row)
        self._fill("detail", self.detail.box)
        self.stack.set_visible_child_name("detail")

    def back(self):
        detail, self.detail = self.detail, None
        self.stack.set_visible_child_name("list")
        if detail:
            detail.save_name()
            self._update()

    def popup(self, parent: Gtk.Widget, x: float, y: float) -> None:
        if self.pop:
            self.pop.popdown()
            return
        root = parent.get_root()
        pop = Gtk.Popover()
        pop.add_css_class("omaamp-output")
        pop.set_has_arrow(False)
        pop.set_position(Gtk.PositionType.BOTTOM)
        self.show_hidden = False
        if self.app.speakers:
            self.app.speakers.attention(True)
        pop.set_child(self.build(root.get_width(), root.get_height()))
        pop.set_parent(parent)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        pop.set_pointing_to(rect)

        def closed(p):
            if self.pop is p:
                self.pop = None
                if self._timer:
                    GLib.source_remove(self._timer)
                    self._timer = 0
                if self.app.speakers:
                    self.app.speakers.attention(False)
                if self.detail:
                    self.detail.save_name()
                self.detail, self.lines, self.pages, self.stack = None, {}, {}, None
            GLib.idle_add(lambda: (p.unparent(), release(p), GLib.SOURCE_REMOVE)[-1])

        pop.connect("closed", closed)
        self.pop = pop
        self._poll()
        self._timer = GLib.timeout_add(2000, self._poll)
        pop.popup()

    def refresh(self):
        if self.pop:
            self._update()

    def open_settings(self):
        if self.pop:
            self.pop.popdown()
        self.app.show_speaker_settings()

    def play(self, row: Row, route: str):
        if route:
            self.act(self.app.play_on_speaker, row.speaker_id, route)
            if self.detail:
                self.back()

    def act(self, fn, *args):
        def go():
            fn(*args)
            self.refresh()
            return GLib.SOURCE_REMOVE
        GLib.idle_add(go)
