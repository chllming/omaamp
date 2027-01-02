"""The Omaamp window: tiles over the scene, and the one loop that drives every moving thing.

Frames are asked for only while the window is visible and something moves. Hyprland stops the frame
clock of windows on hidden workspaces, so a hidden player draws nothing; paused music settles, then stops.
"""

from __future__ import annotations

import math
import os
import time

import cairo
import gi
import numpy as np

gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GLib, Gsk, Gtk, Pango, PangoCairo  # noqa: E402

from . import host, tiles, viz
from .deck import EqTile, KeysTile, NowTile, StageTile
from .playlist import PlaylistPanel
from .scene import MODES
from .scene.client import Scene

IMMERSE_S = 3.0  # full scene: hide the controls after this long without a movement
SETTLE_S = 2.6  # keep drawing this long after the last thing that moved
AUTO_MIN, AUTO_MAX = 12.0, 22.0  # automatic scene changes wait for a beat inside this window
CONCERT_MIN, CONCERT_MAX = 60.0, 75.0  # a concert has several cameras, so it stays longer
CHILL_AUTO = 180.0  # chill scenes stay longer, and leave without waiting for one
CHILL_S = 0.9  # how slowly the meters move with them


def pixels(texture, limit=640):
    """A texture as H x W x 4 bytes for the scene (large covers are thinned, not resampled)."""
    down = Gdk.TextureDownloader.new(texture)
    down.set_format(Gdk.MemoryFormat.R8G8B8A8)
    data, stride = down.download_bytes()
    w, h = texture.get_width(), texture.get_height()
    img = np.frombuffer(data.get_data(), np.uint8).reshape(h, stride)[:, :w * 4].reshape(h, w, 4)
    step = max(1, max(w, h) // limit)
    return img[::step, ::step].copy()


def letters(text: str, mono: str, height: int = 16):
    """One line of text as ``height`` x W coverage: every dot of it becomes a ball in the scroller."""
    def layout_on(cr):
        layout = PangoCairo.create_layout(cr)
        font = Pango.FontDescription.new()
        font.set_family(mono)
        font.set_weight(Pango.Weight.BOLD)
        font.set_absolute_size(height * Pango.SCALE)
        layout.set_font_description(font)
        layout.set_single_paragraph_mode(True)
        layout.set_text(text, -1)
        return layout

    ink, _logical = layout_on(cairo.Context(cairo.ImageSurface(cairo.FORMAT_A8, 1, 1))).get_pixel_extents()
    width = max(1, min(4000, ink.x + ink.width + 2))
    surface = cairo.ImageSurface(cairo.FORMAT_A8, width, height)
    cr = cairo.Context(surface)
    if ink.height > height:  # accents and descenders: squeeze rather than cut
        cr.scale(1, height / ink.height)
    cr.move_to(0, -ink.y + max(0, height - ink.height) / 2)
    PangoCairo.show_layout(cr, layout_on(cr))
    surface.flush()
    return np.frombuffer(surface.get_data(), np.uint8).reshape(height, surface.get_stride())[:, :width].copy()


class OmaampWindow(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Omaamp")
        self.app = app
        self.bar = None
        if host.MAC:  # no window manager tiles or closes it there: a slim title bar with the Mac's own buttons
            self.bar = Gtk.HeaderBar(title_widget=Gtk.Box(), use_native_controls=True)
            self.set_titlebar(self.bar)
        else:
            self.set_decorated(False)
        self.add_css_class("omaamp")
        self.scene = Scene(self._on_frame, self._on_scene_state)
        self.flat = viz.Renderer()  # draws the stage when the 3D engine cannot
        self.turn = None
        self.immersed = self.show_keys = False
        self._cb = 0
        self._busy = self._drawn = self._active = 0.0
        self.levels, self.bands = np.zeros(viz.N), np.zeros(10)  # what the small meters show
        self._last_mode, self._mode_since = None, 0.0
        self._asked = None
        self._slim = False
        self.cover = None  # the current cover's texture, for the flat stage
        self.now = NowTile(self)
        self.stage = StageTile(self)
        self.eq = EqTile(self)
        self.pl = PlaylistPanel(app)
        self.keys = KeysTile(self)
        self.tiles = tiles.Tiles(self, {"now": self.now, "stage": self.stage, "eq": self.eq, "list": self.pl,
                                        "keys": self.keys})
        self.set_child(self.tiles)
        self.set_default_size(*((1100, 760) if host.MAC else (345, 1040)))
        size = os.environ.get("OMAAMP_TEST_SIZE")  # e.g. "1200x1000" for offscreen checks
        if size:
            self.set_default_size(*(int(v) for v in size.lower().split("x")))
        self.connect("notify::is-active", lambda *_: self.redraw())
        self.connect("map", lambda *_: self.kick_frames())
        self.connect("unmap", lambda *_: self._stop_frames())
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", app.on_key)
        self.add_controller(keys)

    # ------------------------------------------------------------- what the tiles ask
    @property
    def look(self):
        return self.app.look

    @property
    def bling(self) -> float:
        return max(0.0, min(1.0, float(self.app.prefs.get("bling", 0.7))))

    @property
    def kick(self) -> float:
        return float(self.scene.info.get("kick", 0.0)) if self.running else 0.0

    @property
    def burst(self) -> float:
        return float(self.scene.info.get("burst", 9.0)) if self.running else 9.0

    @property
    def focused(self) -> bool:
        return self.is_active() or self.app.rendering

    @property
    def running(self) -> bool:
        return bool(self._cb)

    @property
    def animate(self) -> bool:
        return self.get_mapped() and self.get_settings().get_property("gtk-enable-animations")

    @property
    def bare_stage(self) -> bool:
        return self.immersed

    @property
    def song(self):
        return self.pl.song

    def plan(self, W: int, H: int) -> dict:
        prefs, m = self.app.prefs, self.look.metrics
        return tiles.plan(W, H, m.gap, layout=self.app.layout_preset(), show_eq=prefs["eq_visible"],
                          show_list=prefs["pl_visible"], eq_h=self.eq.wanted_height(), immersed=self.immersed,
                          keys=self.show_keys, now_h=tiles.NOW_H + 5 * (self.look.size - 12))

    # ------------------------------------------------------------- attention
    def woke(self) -> None:
        self._active = time.monotonic()
        if self.immersed:
            self._immerse(False)

    def _immerse(self, on: bool) -> None:
        self.immersed = on
        if self.bar:
            self.bar.set_visible(not on)
        self.set_cursor(Gdk.Cursor.new_from_name("none") if on else None)
        self.tiles.queue_allocate()
        self.kick_frames()

    def toggle_keys(self, on: bool | None = None) -> None:
        self.show_keys = not self.show_keys if on is None else on
        self.tiles.hot = "keys" if self.show_keys else "list"
        self.relayout()

    def poke(self, power: float = 1.0) -> None:
        self.scene.tell("poke", power)
        self.kick_frames()

    def relayout(self) -> None:
        self.tiles.queue_allocate()
        self.tiles.queue_draw()
        self.kick_frames()

    def redraw(self) -> None:
        self.tick()
        self.tiles.queue_draw()

    def tick(self) -> None:
        """Text and lamps, 30 times a second whether or not frames run. Unchanged labels cost nothing."""
        if not self.get_mapped() and not self.app.rendering:
            return
        for tile in (self.now, self.stage, self.eq):
            if tile.get_child_visible():
                tile.tick()
        slim = self.tiles.get_width() < 270
        if slim != self._slim:  # the narrowest tiles: the keys still do what the hidden buttons did
            self._slim = slim
            self.now.shuffle.set_visible(not slim)
            self.now.repeat.set_visible(not slim)
            (self.pl.add_css_class if slim else self.pl.remove_css_class)("slim")
        height = self.eq.wanted_height()
        if height != getattr(self, "_eq_height", None):  # a speaker took over, or gave back
            self._eq_height = height
            self.tiles.queue_allocate()
        full = self.app.layout_preset() == "full"
        if self.immersed and not full:
            self._immerse(False)
        elif full and not self.immersed and not self.show_keys and self.get_mapped():
            if time.monotonic() - self._active > IMMERSE_S:
                self._immerse(True)

    # ------------------------------------------------------------- frames
    def kick_frames(self) -> None:
        self._busy = time.monotonic()
        if not self._cb and self.get_mapped():
            self._drawn = 0.0
            self._cb = self.tiles.add_tick_callback(self._frame)

    def _stop_frames(self) -> None:
        if self._cb:
            self.tiles.remove_tick_callback(self._cb)
            self._cb = 0
            self.tick()
            self.tiles.queue_draw()

    def wants_frames(self) -> bool:
        app = self.app
        return bool(app.model.playing or app.feed.active or self.tiles.moving or self.turn is not None
                    or app.model.drag or app.eq_moving() or self.stale)

    def _shot(self) -> tuple:
        """What a picture of the scene is drawn for now: the window's size and the stage in it."""
        W, H = self.tiles.get_width(), self.tiles.get_height()
        box = tuple(self.tiles.cur.get("stage", (0, 0, W, H)))
        return W, H, (0, 0, W, H) if box[2] < 8 or box[3] < 8 else box  # no stage tile: it still lies behind

    @property
    def stale(self) -> bool:
        """The picture on screen was drawn for another size. The scene may have to start again to replace it."""
        shot = self._shot()
        return (self.app.viz_mode() != "off" and self.scene.state != "failed" and shot[0] > 50 and shot[1] > 50
                and self.tiles.shot != shot)

    def _frame(self, _widget, clock):
        now, real = clock.get_frame_time() / 1e6, time.monotonic()
        gap = now - self._drawn if self._drawn else 1 / 60
        half = int(self.app.prefs.get("scene_fps", 60)) <= 30 or (
            self.app.chill and self.turn is None and not self.tiles.moving)  # slow scenes need fewer pictures
        if half and self._drawn and gap < 1 / 30 - 0.004:  # the first picture never waits
            return GLib.SOURCE_CONTINUE
        self._drawn = now
        self.advance(now, min(gap, 0.05))
        if self.wants_frames():
            self._busy = real
        elif real - self._busy > SETTLE_S:
            self._cb = 0
            GLib.idle_add(lambda: (self.redraw(), GLib.SOURCE_REMOVE)[1])
            return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE

    def advance(self, now: float, dt: float) -> bool:
        """One step of everything that moves; True when the scene took the frame."""
        app = self.app
        app.update_feed(now)
        ease = 1 - math.exp(-dt / CHILL_S) if app.chill else 1.0
        self.levels = self.levels + (app.feed.levels - self.levels) * ease
        self.bands = self.bands + (app.feed.bands - self.bands) * ease
        self.tiles.step(now, dt)
        self.now.step(now)
        self.eq.step(dt)
        self.pl.step(now)
        self._change_scene(now)
        W, H = self.tiles.get_width(), self.tiles.get_height()
        sent = False
        if W > 50 and H > 50 and app.viz_mode() != "off":
            f, shot = app.feed, self._shot()
            sent = self.scene.submit(W, H, self.get_scale_factor() if not app.rendering else 2, shot[2],
                                     MODES.index(app.viz_mode()),
                                     {"now": now, "bling": self.bling, "turn": self.turn, "held": self.turn is not None,
                                      "levels": f.levels.astype(np.float32), "history": f.history,
                                      "wave": f.wave.astype(np.float32), "bass": float(f.bass)})
            if sent:
                self._asked = shot
        self.tiles.queue_draw()
        return sent

    def _change_scene(self, now: float) -> None:
        """Automatic scene changes land on a beat, except the chill ones."""
        app, mode = self.app, self.app.viz_mode()
        if mode != self._last_mode:
            self._last_mode, self._mode_since = mode, now
        elif app.prefs.get("scene_auto") and app.model.playing and mode != "off":
            age = now - self._mode_since
            if app.chill:
                due = age > CHILL_AUTO
            else:
                least, most = (CONCERT_MIN, CONCERT_MAX) if app.concert else (AUTO_MIN, AUTO_MAX)
                due = age > most or (age > least and self.kick > 0.8)
            if due:
                app.auto_scene()

    def _on_frame(self, data: bytes, w: int, h: int) -> None:
        self.tiles.texture = Gdk.MemoryTexture.new(w, h, Gdk.MemoryFormat.R8G8B8A8, GLib.Bytes.new(data), w * 4)
        self.tiles.shot = self._asked
        self.tiles.queue_draw()

    def _on_scene_state(self, state: str) -> None:
        if state == "failed":
            self.tiles.texture = None
            self.app.model.say("3D is unavailable here: showing the flat visualizer", 5)
        self.tiles.queue_draw()

    # ------------------------------------------------------------- cover and colours
    def set_cover(self, texture) -> None:
        self.cover = texture
        self.scene.tell("cover", None if texture is None else pixels(texture), True)
        self.kick_frames()

    def set_text(self, text: str) -> None:
        """What the scroller says."""
        self.scene.tell("text", letters(text, self.app.pal.fonts.mono if self.app.pal else "monospace"))

    def set_colors(self, stops) -> None:
        self.scene.tell("colors", stops, True)
        self.kick_frames()

    def scene_off(self) -> None:
        self.scene.stop()
        self.tiles.texture = None
        self.tiles.queue_draw()

    def draw_flat(self, snap, box) -> None:
        """The stage without the 3D scene: the flat visualizer, or just the cover when it is off."""
        app, (x, y, w, h) = self.app, box
        if w < 8 or h < 8:
            return
        if app.viz_mode() == "off":
            if self.cover is not None:
                side = min(w, h) - 24
                if side > 40:
                    area = viz.rect(x + (w - side) / 2, y + (h - side) / 2, side, side)
                    snap.append_scaled_texture(self.cover, Gsk.ScalingFilter.TRILINEAR, area)
        elif self.scene.state == "failed":
            self.flat.draw(snap, box, app.viz_mode(), app.feed, app.colors, app.viz_colors(), app.pal,
                           self.tiles.now, radius=self.look.metrics.rounding)

    # ------------------------------------------------------------- offscreen
    def pump(self, frames: int, seconds: float = 20.0) -> None:
        """Draw ``frames`` scene frames now, off the frame clock (snapshots and checks)."""
        ctx, end, t = GLib.MainContext.default(), time.monotonic() + seconds, self.tiles.now or 100.0
        while frames > 0 and time.monotonic() < end:
            sent = self.advance(t, 1 / 60)
            t += 1 / 60
            if app_off := (self.app.viz_mode() == "off" or self.scene.state == "failed"):
                frames -= 1
            while not app_off and not self.scene.ready and self.scene.state in ("starting", "on"):
                ctx.iteration(False)
                time.sleep(0.0005)
                if time.monotonic() > end:
                    return
            frames -= 1 if sent else 0
