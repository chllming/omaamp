"""The tiles that are not the list: now playing, the stage, the equalizer, and the key overview."""

from __future__ import annotations

import numpy as np
from gi.repository import Gdk, Gtk, Pango

from . import control, dsp, host, macaudio
from .model import fmt_time
from .viz import point, rect, rgba

PREV, PLAY, PAUSE, NEXT = "\U000F04AE", "\U000F040A", "\U000F03E4", "\U000F04AD"
SHUFFLE, REPEAT, REPEAT_ONE, MENU = "\U000F049D", "\U000F0456", "\U000F0458", "\U000F035C"
SPEAKER = "\U000F04C3"
GLYPHS = "▖▗▘▙▚▛▜▝▞▟░▒"
DECODE_S = 0.55
VOLUME_CELLS = 5
GAIN = 12.0
EQ_BANDS_H, EQ_LINE_H, EQ_HEAD_H = 104, 24, 30


def label(css="", text="", **kw):
    w = Gtk.Label(label=text, xalign=0, ellipsize=Pango.EllipsizeMode.END, **kw)
    for name in css.split():
        w.add_css_class(name)
    return w


def fixed(css="", text="", **kw):
    w = label(css, text, **kw)
    w.set_ellipsize(Pango.EllipsizeMode.NONE)
    return w


def button(text, action, css="", tip=""):
    b = Gtk.Button(label=text, focusable=False, valign=Gtk.Align.CENTER)
    for name in css.split():
        b.add_css_class(name)
    if tip:
        b.set_tooltip_text(tip)
    b.connect("clicked", lambda *_: action())
    return b


def lit(widget, on: bool, css="lit") -> None:
    (widget.add_css_class if on else widget.remove_css_class)(css)


def put(widget, text: str) -> None:
    """Set a label only when it changed, so an idle player causes no redraws."""
    if widget.get_label() != text:
        widget.set_label(text)


def decoded(text: str, age: float, tick: int) -> str:
    """The title while it resolves out of block glyphs after a song change."""
    n = int(age / DECODE_S * (len(text) + 4))
    if n >= len(text) + 5:
        return text
    return "".join(c if i < n or c == " " else GLYPHS[(i * 7 + tick) % len(GLYPHS)] if i < n + 5 else " "
                   for i, c in enumerate(text))


def scroll_on(widget, handler) -> None:
    ctrl = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
    ctrl.connect("scroll", lambda _c, _dx, dy: (handler(dy), True)[1])
    widget.add_controller(ctrl)


def on_menu(widget, show) -> None:
    click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
    click.connect("pressed", lambda _g, _n, x, y: show(widget, x, y))
    widget.add_controller(click)


# =========================================================================
class Seek(Gtk.Widget):
    """A hairline with a comet: click or drag to seek, scroll to nudge."""

    __gtype_name__ = "OmaampSeek"

    def __init__(self, win):
        super().__init__(hexpand=True)
        self.win, self.app = win, win.app
        self.hover = None
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", lambda _g, x, _y: self._to(x))
        drag.connect("drag-update", lambda g, dx, _dy: self._to(g.get_start_point()[1] + dx))
        drag.connect("drag-end", lambda *_: self._drop())
        self.add_controller(drag)
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._hover)
        motion.connect("leave", lambda *_: self._hover(None, None, 0))
        self.add_controller(motion)
        scroll_on(self, lambda dy: self.app.nudge_seek(-dy * 5.0))
        self.set_cursor(Gdk.Cursor.new_from_name("pointer"))

    def _to(self, x):
        m = self.app.model
        if m.duration > 0:
            m.drag["seek"] = f = max(0.0, min(1.0, x / max(1, self.get_width())))
            m.say(f"go to {fmt_time(f * m.duration)}", 1.2)
            self.queue_draw()

    def _drop(self):
        m = self.app.model
        f = m.drag.pop("seek", None)
        if f is not None and m.duration > 0:
            self.app.seek_to(f * m.duration)
            self.win.poke(0.5)

    def _hover(self, _ctrl, x, _y):
        self.hover = x
        m = self.app.model
        if x is not None and m.duration > 0:
            m.say(f"go to {fmt_time(max(0, min(1, x / max(1, self.get_width()))) * m.duration)}", 0.8)
        self.queue_draw()

    def do_measure(self, orientation, _f):
        return (50, 100, -1, -1) if orientation == Gtk.Orientation.HORIZONTAL else (14, 14, -1, -1)

    def do_snapshot(self, snap):
        k, m, w = self.win.look, self.app.model, self.get_width()
        snap.append_color(rgba(k.fg, 0.16), rect(0, 6, w, 2))
        if m.duration <= 0:
            return
        x = max(0.0, min(1.0, m.drag.get("seek", m.position() / m.duration))) * w
        beat = self.win.kick * self.win.bling
        snap.append_color(rgba(k.accent), rect(0, 6, x, 2))
        if self.win.bling > 0.05:
            tail = 26 + 30 * beat
            snap.push_blur(5)
            snap.append_color(rgba(k.accent, 0.35 + 0.6 * beat), rect(max(0, x - tail), 4, min(x, tail), 6))
            snap.pop()
        snap.append_color(rgba(k.bright), rect(x - 1, 2 - 2 * beat, 2, 10 + 4 * beat))
        if self.hover is not None:
            snap.append_color(rgba(k.fg, 0.6), rect(self.hover, 3, 1, 8))


class Volume(Gtk.Widget):
    """Five cells; the last one fills by degrees. Drag, scroll or [ and ]."""

    __gtype_name__ = "OmaampVolume"

    def __init__(self, win):
        super().__init__(valign=Gtk.Align.CENTER, tooltip_text="Volume: scroll, drag, or [ and ]")
        self.win, self.app = win, win.app
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", lambda _g, x, _y: self._to(x, False))
        drag.connect("drag-update", lambda g, dx, _dy: self._to(g.get_start_point()[1] + dx, False))
        drag.connect("drag-end", lambda g, dx, _dy: self._to(g.get_start_point()[1] + dx, True))
        self.add_controller(drag)
        self.set_cursor(Gdk.Cursor.new_from_name("pointer"))

    def _to(self, x, final):
        self.app.set_volume(max(0.0, min(1.0, (x - 3) / (self.get_width() - 6))), final=final)
        self.queue_draw()

    def do_measure(self, orientation, _f):
        return (52, 52, -1, -1) if orientation == Gtk.Orientation.HORIZONTAL else (20, 20, -1, -1)

    def do_snapshot(self, snap):
        k, level = self.win.look, self.app.model.volume_frac * VOLUME_CELLS
        cell = (self.get_width() - 6) / VOLUME_CELLS
        for i in range(VOLUME_CELLS):
            x, h = 3 + i * cell, 6 + 2 * i
            y = 17 - h
            snap.append_color(rgba(k.fg, 0.18), rect(x, y, cell - 3, h))
            fill = max(0.0, min(1.0, level - i))
            if fill:
                snap.append_color(rgba(k.accent), rect(x, y + h * (1 - fill), cell - 3, h * fill))


class NowTile(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, margin_start=10, margin_end=6, margin_top=6,
                         margin_bottom=2)
        self.win, self.app = win, win.app
        app = win.app
        self._title, self._since = "", 0.0
        self.title = label("head", hexpand=True)
        self.time = fixed("acc", valign=Gtk.Align.CENTER)
        flip = Gtk.GestureClick()
        flip.connect("released", lambda *_: app.toggle_time_mode())
        self.time.add_controller(flip)
        self.time.set_tooltip_text("Click: elapsed or remaining time")
        top = Gtk.Box(spacing=8, margin_end=4)
        top.append(self.title)
        top.append(self.time)
        self.sub = label("dim", hexpand=True)
        self.seek = Seek(win)
        self.seek.set_margin_top(3)
        self.seek.set_margin_end(4)
        row = Gtk.Box(vexpand=True)
        self.play = button(PLAY, lambda: app.action("pause"), "icon", "Play or pause (space)")
        self.shuffle = button(SHUFFLE, lambda: app.action("shuffle"), "small quiet", "Shuffle (s)")
        self.repeat = button(REPEAT, lambda: app.action("repeat"), "small quiet", "Repeat (r)")
        self.volume = Volume(win)
        self.output = Gtk.Button(focusable=False, valign=Gtk.Align.CENTER, tooltip_text="Speakers and outputs (o)")
        self.output.add_css_class("quiet")
        inner = Gtk.Box(spacing=5)
        self.output_icon, self.output_name = fixed("", SPEAKER), label("", max_width_chars=18)
        inner.append(self.output_icon)
        inner.append(self.output_name)
        self.output.set_child(inner)
        self.output.connect("clicked", lambda *_: self.show_output())
        self.menu = button(MENU, lambda: app.show_app_menu(self.menu, 0, self.menu.get_height()), "small quiet",
                           "Menu (F10)")
        for w in (button(PREV, lambda: app.action("prev"), "icon", "Previous (p)"), self.play,
                  button(NEXT, lambda: app.action("next"), "icon", "Next (n)"), self.shuffle, self.repeat,
                  Gtk.Box(hexpand=True), self.volume, self.output, self.menu):
            row.append(w)
        for w in (top, self.sub, self.seek, row):
            self.append(w)
        scroll_on(self, lambda dy: app.nudge_volume(-dy * 0.04))
        on_menu(self, app.show_app_menu)

    def show_output(self):
        self.app.show_output_menu(self.output, 0, self.output.get_height())

    def heading(self) -> tuple[str, str]:
        """(title, second line) for whatever state the player is in."""
        app, m = self.app, self.app.model
        track = m.track
        limit = app.limit_note()
        if track:
            line = " · ".join(b for b in (track.get("artist") or track.get("station"), m.source_line() if
                                              self.get_width() >= 420 else track.get("album")) if b)
            return track.get("title") or "Unknown", limit or line
        if app.connect_mode and not m.snapshot:
            return "omaamp", "connecting to Spotify…"
        if not m.connected:
            return "omaamp", m.engine_note.lower()
        if m.needs_auth or (not app.api.connected and not app._demo):
            return "omaamp", "connect Spotify to start: press F10, Spotify"
        return "omaamp", limit or "nothing playing · press / to search"

    def tick(self) -> None:
        app, m = self.app, self.app.model
        title, sub = self.heading()
        if title != self._title:
            self._title, self._since = title, self.win.tiles.now if self.win.animate else -9.0
            self.set_tooltip_text(None)
            self.title.set_tooltip_text(title)
        if not self.win.running:  # no frames: show the plain title
            put(self.title, title)
        put(self.sub, sub)
        lit(self.sub, bool(app.limit_note()), "warn")
        if m.track:
            pos = m.drag["seek"] * m.duration if "seek" in m.drag and m.duration else m.position()
            if app.prefs["time_remaining"] and m.duration:
                text = f"-{fmt_time(max(0, m.duration - pos))}"
            else:
                text = fmt_time(pos) + (f"/{fmt_time(m.duration)}" if m.duration else "")
        else:
            text = ""
        put(self.time, text)
        put(self.play, PAUSE if m.playing else PLAY)
        lit(self.shuffle, m.shuffle)
        lit(self.repeat, m.repeat != "off")
        put(self.repeat, REPEAT_ONE if m.repeat == "one" else REPEAT)
        self.output.set_visible(app.connect_mode or app._demo)
        self.output_name.set_visible(self.get_width() > 430)
        put(self.output_name, control.output_label(app) if app.connect_mode else str(m.snapshot.get("device") or ""))
        key = (round(m.volume_frac, 3), app.prefs["time_remaining"], text)
        if key != getattr(self, "_drawn", None):
            self._drawn = key
            self.volume.queue_draw()
            self.seek.queue_draw()

    def step(self, now: float) -> None:
        put(self.title, decoded(self._title, now - self._since, int(now * 40)))
        self.seek.queue_draw()


# =========================================================================
class StageTile(Gtk.Overlay):
    """An open tile: the scene shows through. Drag turns it, a click makes a shockwave."""

    def __init__(self, win):
        super().__init__()
        self.win, self.app = win, win.app
        app = win.app
        view = Gtk.Box(hexpand=True, vexpand=True)
        view.set_cursor(Gdk.Cursor.new_from_name("grab"))
        self.set_child(view)
        self.info = label("dim", hexpand=True)
        self.ask = button("use mic?", lambda: app.ask_room(self.ask), "accent",
                          "Let the scene react to the real music: it can hear the speaker through your microphone")
        self.ask.set_visible(False)
        self.mode = button("bars", app.cycle_vis, "quiet", "Next scene (v). Right-click for all")
        self.chill = button("chill", app.toggle_chill, "quiet", "Calm scenes for the corner of your eye, or the loud ones (z)")
        self.concert = button("concert", app.toggle_concert, "quiet", "A club, a rock stage, a stadium, a festival or an alien planet, with a crowd (b)")
        self.colors = button("theme", app.cycle_colors, "quiet", "Next colours (c)")
        self.eq = button("eq", app.toggle_eq, "quiet", "Equalizer (e)")
        self.full = button("full", app.toggle_focus, "quiet", "Whole window (f)")
        self.bar = Gtk.Box(valign=Gtk.Align.END)
        self.bar.add_css_class("shade")
        for w in (self.info, self.ask, self.mode, self.chill, self.concert, self.colors, self.eq, self.full):
            self.bar.append(w)
        self.add_overlay(self.bar)
        self._from, self._moved = (0.0, 0.0), 0.0
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._grab)
        drag.connect("drag-update", self._turn)
        drag.connect("drag-end", self._drop)
        view.add_controller(drag)
        twice = Gtk.GestureClick()
        twice.connect("pressed", lambda _g, n, _x, _y: n == 2 and app.toggle_focus())
        view.add_controller(twice)
        scroll_on(view, lambda dy: app.nudge_volume(-dy * 0.04))
        on_menu(self, app.show_viz_menu)

    def _grab(self, _g, _x, _y):
        self._from, self._moved = (self.win.scene.info.get("yaw", 0.0), self.win.scene.info.get("pitch", 0.0)), 0.0
        self.win.turn = self._from
        self.win.kick_frames()

    def _turn(self, _g, dx, dy):
        self._moved = max(self._moved, abs(dx) + abs(dy))
        self.win.turn = (max(-1.4, min(1.4, self._from[0] - dx * 0.008)),
                         max(-0.15, min(0.7, self._from[1] + dy * 0.005)))

    def _drop(self, *_):
        self.win.turn = None
        if self._moved < 4:
            self.win.poke(1.0)

    def note(self) -> str:
        """What the scene listens to, and the way the sound takes: never pretend."""
        app = self.app
        source = {"sim": "simulated", "live": "live", "engine": "live", "room": "room"}.get(app.feed.source, "")
        if self.win.scene.state == "failed":
            source = "flat view: 3D is unavailable"
        path = app.signal_path()
        return " · ".join(b for b in (source, path.text if self.get_width() > 420 else "") if b)

    def tick(self) -> None:
        app = self.app
        flash = app.model.flash()
        put(self.info, flash or (self.note() if not self.win.immersed else ""))
        self.info.set_tooltip_text("\n".join(b for b in (app.signal_path().text, app.room_note()) if b) or None)
        lit(self.info, bool(flash), "acc")
        narrow = self.get_width() < 230
        put(self.mode, app.viz_mode())
        ask = app.prefs.get("room") == "ask" and app.feed.source == "sim" and app.plays_elsewhere() and not flash
        if self.ask.get_visible() != ask:
            self.ask.set_visible(ask)
        tight = ask and self.get_width() < 420  # room for the question
        self.colors.set_visible(not narrow and not tight)
        self.eq.set_visible(not tight)
        self.chill.set_visible(not narrow)
        self.concert.set_visible(self.get_width() >= 330 and not tight)
        put(self.colors, app.viz_colors())
        lit(self.chill, app.chill)
        lit(self.concert, app.concert)
        lit(self.eq, app.panel_visible("eq"))
        lit(self.full, app.layout_preset() == "full")
        self.bar.set_opacity(1.0 if flash or not self.win.immersed else 0.0)


# =========================================================================
class Bands(Gtk.Widget):
    """Preamp and ten bands as flat columns: the live level behind, the gain as a bright line."""

    __gtype_name__ = "OmaampBands"

    def __init__(self, win):
        super().__init__(hexpand=True)
        self.win, self.app = win, win.app
        self.shown, self.speed = np.zeros(11), np.zeros(11)
        self.held, self.over = None, None
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._begin)
        drag.connect("drag-update", lambda g, _dx, dy: self._set(self.held, g.get_start_point()[2] + dy, False))
        drag.connect("drag-end", self._end)
        self.add_controller(drag)
        reset = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        reset.connect("pressed", lambda _g, _n, x, _y: self.set_gain(self.column(x), 0.0, True))
        self.add_controller(reset)
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", lambda _c, x, _y: self._hover(self.column(x)))
        motion.connect("leave", lambda *_: self._hover(None))
        self.add_controller(motion)
        scroll_on(self, self._scroll)
        self.names = ["pre", *dsp.LABELS]
        self.layouts = [self.create_pango_layout(n) for n in self.names]
        self.set_cursor(Gdk.Cursor.new_from_name("ns-resize"))

    def column(self, x) -> int:
        return max(0, min(10, int((x - 8) / max(1, self.get_width() - 16) * 11)))

    def gain_at(self, y) -> float:
        h = self.get_height() - 28
        db = max(-GAIN, min(GAIN, round((1 - 2 * (y - 6) / h) * GAIN * 2) / 2))
        return 0.0 if abs(db) < 0.75 else db

    def gains(self) -> list[float]:
        st = self.app.eq_state()
        return [st["preamp"], *st["bands"]]

    def set_gain(self, i, db, final):
        if i is None:
            return
        db = max(-GAIN, min(GAIN, db))
        self.app.set_preamp(db, final) if i == 0 else self.app.set_eq_band(i - 1, db, final)
        self.win.kick_frames()
        self.queue_draw()

    def _set(self, i, y, final):
        self.set_gain(i, self.gain_at(y), final)

    def _begin(self, _g, x, y):
        self.held = self.column(x)
        self._set(self.held, y, False)

    def _end(self, g, _dx, dy):
        self._set(self.held, g.get_start_point()[2] + dy, True)
        self.held = None

    def _hover(self, i):
        if i != self.over:
            self.over = i
            self.queue_draw()

    def _scroll(self, dy):
        if self.over is not None:
            self.set_gain(self.over, self.gains()[self.over] - dy * 0.5, True)

    def step(self, dt):
        """The lines are on springs."""
        goal = np.array(self.gains())
        self.speed += (goal - self.shown) * 260 * dt - self.speed * min(1.0, 22 * dt)
        self.shown += self.speed * dt
        self.queue_draw()

    def settle(self):
        goal = np.array(self.gains())
        if np.abs(goal - self.shown).max() > 0.01:
            self.shown, self.speed = goal, np.zeros(11)
            self.queue_draw()

    def do_measure(self, orientation, _f):
        return (180, 290, -1, -1) if orientation == Gtk.Orientation.HORIZONTAL else (80, EQ_BANDS_H, -1, -1)

    def do_snapshot(self, snap):
        k, st = self.win.look, self.app.eq_state()
        w, h = self.get_width() - 16, self.get_height() - 28
        if w <= 0 or h <= 0:
            return
        col, on, gains = w / 11, st["on"], [st["preamp"], *st["bands"]]
        bar = max(5.0, col * 0.62)
        font = Pango.FontDescription.from_string(f"{k.font} {max(6.5, k.size * 0.58):.1f}")
        for i in range(11):
            x = 8 + col * i + (col - bar) / 2
            snap.append_color(rgba(k.fg, 0.07 if i else 0.03), rect(x, 6, bar, h))
            if i:
                level = float(self.win.bands[i - 1]) * h
                snap.append_color(rgba(k.accent, 0.38 if on else 0.16), rect(x, 6 + h - level, bar, level))
            y = 6 + h / 2 - max(-GAIN, min(GAIN, float(self.shown[i]))) / GAIN * (h / 2)
            hot = i in (self.held, self.over)
            colour = k.bright if hot else k.accent if gains[i] and on else k.fg
            grow = 2 if hot else 0
            snap.append_color(rgba(colour, 1 if (gains[i] and on) or hot else 0.55),
                              rect(x - grow, y - 1, bar + 2 * grow, 2))
            text = f"{gains[i]:+.0f}" if hot and gains[i] else self.names[i]
            lay = self.layouts[i]
            lay.set_text(text, -1)
            lay.set_font_description(font)
            tw = lay.get_pixel_size()[0]
            snap.save()
            snap.translate(point(8 + col * (i + 0.5) - tw / 2, h + 10))
            snap.append_layout(lay, rgba(k.accent if hot else k.dim))
            snap.restore()


def setting_text(c) -> str:
    """A speaker setting's value, as the speaker's own app would say it."""
    v = c.value
    if isinstance(v, str):
        return v.replace("_", " ")
    if c.key == "balance":
        return "centre" if v == 0 else (f"L {abs(v):g}" if v < 0 else f"R {v:g}")
    return f"{f'{v:+g}' if c.unit == 'dB' and v != 0 else f'{v:g}'} {c.unit}".strip()


class Setting(Gtk.Box):
    """One of the speaker's own settings: a toggle, or a stepped slider."""

    def __init__(self, win, c):
        super().__init__(spacing=8)
        self.win, self.app, self.c = win, win.app, c
        self.add_css_class("step-row")
        self.name = label("dim", c.label.lower(), width_chars=13, max_width_chars=13)
        self.append(self.name)
        self.preview = None
        self.value = fixed("", width_chars=8)
        self.value.set_xalign(1)
        if c.kind == "toggle":
            self.append(Gtk.Box(hexpand=True))
            self.toggle = button("", lambda: self.app.set_speaker_dsp(self.c.key, not bool(self.c.value)))
            self.append(self.toggle)
        else:
            self.track = Gtk.DrawingArea(hexpand=True, height_request=EQ_LINE_H)
            self.track.set_draw_func(self._draw)
            self.track.set_cursor(Gdk.Cursor.new_from_name("pointer"))
            drag = Gtk.GestureDrag()
            drag.connect("drag-begin", lambda _g, x, _y: self._to(x))
            drag.connect("drag-update", lambda g, dx, _dy: self._to(g.get_start_point()[1] + dx))
            drag.connect("drag-end", self._end)
            self.track.add_controller(drag)
            reset = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
            reset.connect("pressed", lambda *_: self.reset())
            self.track.add_controller(reset)
            scroll_on(self, self.nudge)
            self.append(self.track)
            self.append(self.value)
        self.update(c)

    def update(self, c):
        self.c = c
        if c.kind == "toggle":
            put(self.toggle, "on" if c.value else "off")
            lit(self.toggle, bool(c.value))
            return
        shown = self.shown()
        put(self.value, setting_text(shown))
        lit(self.value, shown.value != c.default, "acc")
        self.track.queue_draw()

    def shown(self):
        c = self.c
        return c if self.preview is None else type(c)(c.key, c.label, c.kind, c.values, self.preview, c.unit, c.default)

    def value_at(self, x, width):
        n = len(self.c.values)
        return self.c.values[max(0, min(n - 1, int(round(x / max(1, width) * (n - 1)))))]

    def _to(self, x):
        self.preview = self.value_at(x, self.track.get_width())
        self.update(self.c)

    def _end(self, *_):
        value, self.preview = self.preview, None
        if value is not None and value != self.c.value:
            self.app.set_speaker_dsp(self.c.key, value)

    def reset(self):
        if self.c.default is not None and self.c.value != self.c.default:
            self.app.set_speaker_dsp(self.c.key, self.c.default)

    def nudge(self, dy):
        c = self.c
        if c.value in c.values:
            i = c.values.index(c.value) + (1 if dy < 0 else -1)
            if 0 <= i < len(c.values):
                self.app.set_speaker_dsp(c.key, c.values[i])

    def _draw(self, _area, cr, w, h):
        k, c = self.win.look, self.shown()
        n = max(1, len(c.values) - 1)

        def at(value):
            return (c.values.index(value) if value in c.values else 0) / n * (w - 2)

        cr.set_source_rgba(*k.fg, 0.16)
        cr.rectangle(0, h / 2 - 1, w, 2)
        cr.fill()
        base = at(c.default) if c.default in c.values else 0
        x = at(c.value)
        cr.set_source_rgba(*k.accent, 1)
        cr.rectangle(min(base, x), h / 2 - 1, abs(x - base), 2)
        cr.fill()
        cr.set_source_rgba(*k.bright, 1)
        cr.rectangle(x, h / 2 - 5, 2, 10)
        cr.fill()


class EqTile(Gtk.Box):
    """The equalizer where it can act, the speaker's own settings where it cannot, and an honest line otherwise."""

    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.win, self.app = win, win.app
        app = win.app
        self.on = button("eq", app.toggle_eq_on, "", "Equalizer on or off")
        self.preset = button("", lambda: app.show_preset_menu(self.preset, 0, self.preset.get_height()), "",
                             "Presets")
        self.note = label("dim", hexpand=True)
        self.clip = fixed("error", "clip", tooltip_text="The EQ curve may clip. Auto headroom prevents it")
        self.reset = button("flat", app.reset_eq, "quiet", "Reset to flat")
        self.here = button("play here", app.use_local, "accent", "Move the music to this computer: the EQ works here")
        self.allow = button("allow…", macaudio.allow_listening, "accent", "Let Omaamp hear the Spotify app: Privacy & Security, System Audio Recording")
        head = Gtk.Box(height_request=EQ_HEAD_H - 2, margin_start=3, margin_end=3)
        for w in (self.on, self.preset, self.note, self.clip, self.reset, self.here, self.allow):
            head.append(w)
        self.bands = Bands(win)
        self.speaker = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.append(head)
        self.append(self.bands)
        self.append(self.speaker)
        self.rows: dict[str, Setting] = {}
        self._shape = None
        on_menu(head, lambda w, x, y: app.show_app_menu(w, x, y))

    def wanted_height(self) -> int:
        edge = 2 * self.win.look.metrics.border
        mode = self.app.eq_mode()
        if mode in ("remote", "plain"):
            return EQ_HEAD_H + edge
        if mode == "speaker":
            return EQ_HEAD_H + edge + 6 + EQ_LINE_H * max(1, len(self.app.eq_state().get("dsp") or []))
        return EQ_HEAD_H + EQ_BANDS_H + edge

    def tick(self) -> None:
        app, st = self.app, self.app.eq_state()
        mode, target = st["mode"], st.get("target") or ""
        own = mode in ("local", "engine", "none")
        for w, show in ((self.on, own), (self.preset, own), (self.reset, own), (self.bands, own),
                        (self.speaker, mode == "speaker"), (self.here, mode == "remote"),
                        (self.allow, mode == "plain" and app.has_sound),
                        (self.clip, own and st.get("clip", False))):
            if w.get_visible() != show:
                w.set_visible(show)
        if own:
            lit(self.on, st["on"])
            put(self.preset, f"{st['preset'].lower()} ▾" if st["on"] else "off ▾")
            room = st.get("headroom") or 0.0
            bits = [target if self.get_width() > 360 else "", f"headroom -{room:.1f} dB" if room > 0.05 else ""]
            put(self.note, " · ".join(b for b in bits if b))
            if not self.win.running:
                self.bands.settle()
        elif mode == "speaker":
            put(self.note, f"{target or 'speaker'} · its own settings" + ("" if st.get("dsp") else " · reading…"))
            self._speaker(st.get("dsp") or [])
        elif mode == "plain":
            put(self.note, "macOS lets no sound through" if app.has_sound else "the eq needs macOS 14.2")
        else:
            put(self.note, f"no eq on {target or 'this speaker'}")
        self.note.set_margin_start(0 if own else 7)  # in line with the search box below
        self.note.set_tooltip_text("The EQ works on this computer. play here moves the music to it"
                                   if mode == "remote" else self.note.get_text().strip() or None)

    def _speaker(self, controls) -> None:
        shape = tuple((c.key, c.kind, tuple(c.values or ())) for c in controls)
        if shape != self._shape:
            self._shape = shape
            while child := self.speaker.get_first_child():
                self.speaker.remove(child)
            self.rows = {c.key: Setting(self.win, c) for c in controls}
            for row in self.rows.values():
                self.speaker.append(row)
        for c in controls:
            if c != self.rows[c.key].c:
                self.rows[c.key].update(c)

    def step(self, dt) -> None:
        if self.bands.get_mapped():
            self.bands.step(dt)


# =========================================================================
KEYS = (("space", "play, pause"), ("n  p", "next, previous"), ("← →", "seek 5 seconds"), ("[ ]", "volume"),
        ("/", "search everything"), ("tab", "songs, albums… in a search"), ("j  k", "move in the list"), ("enter", "play or open"), ("q", "add to queue"),
        ("1 – 4", "queue, library, for you, song"), ("v  c", "scene, colours"), ("z  b", "chill scenes, concerts"), ("-  +", "bling"),
        ("a", "change scenes by itself"), ("f  m", "full scene, mini"), ("e  o", "equalizer, speakers"),
        ("s  r", "shuffle, repeat"), ("drag", "turn the scene"), ("esc", "back"), ("cmd q" if host.MAC else "ctrl q", "quit"))


class KeysTile(Gtk.ScrolledWindow):
    def __init__(self, win):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_start=14, margin_end=14, margin_top=10,
                      margin_bottom=10, spacing=3)
        head = label("head", "keys")
        head.set_margin_bottom(4)
        box.append(head)
        for keys, what in KEYS:
            row = Gtk.Box(spacing=8)
            row.append(fixed("key", keys, width_chars=7))
            row.append(label("", what))
            box.append(row)
        self.set_child(box)


class LiveBars(Gtk.Widget):
    """Three live bars beside the song that is playing."""

    __gtype_name__ = "OmaampLiveBars"

    def __init__(self, app):
        super().__init__(valign=Gtk.Align.CENTER)
        self.app = app

    def do_measure(self, orientation, _f):
        return (13, 13, -1, -1) if orientation == Gtk.Orientation.HORIZONTAL else (12, 12, -1, -1)

    def do_snapshot(self, snap):
        levels, colour = self.app.window.levels, rgba(self.app.look.accent)
        for i, band in enumerate((4, 24, 46)):
            h = 2 + 10 * float(levels[band])
            snap.append_color(colour, rect(i * 5, 12 - h, 3, h))

