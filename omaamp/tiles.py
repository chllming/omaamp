"""The window as Hyprland-style tiles over one 3D scene: where each tile goes, and how they are painted.

``plan`` is pure arithmetic (tested on its own); ``Tiles`` animates between plans and composites them.
"""

from __future__ import annotations

import math

from gi.repository import Gdk, Gsk, Gtk

from . import theme
from .viz import point, rect, rgba

NOW_H = 104
WIDE = 640  # from here the list gets its own column
LIST_MIN, STAGE_MIN = 132, 96
LAYOUTS = ("tiles", "full", "mini")
MOVE_S = 0.55


def quint(t: float) -> float:
    """Hyprland's easeOutQuint, as Omarchy uses it for windows."""
    return 1 - (1 - min(1.0, max(0.0, t))) ** 5


def plan(W: int, H: int, gap: int, *, layout="tiles", show_eq=True, show_list=True, eq_h=130, immersed=False,
         keys=False, now_h=NOW_H) -> dict:
    """Tile name -> (x, y, w, h). A tile that is not shown waits just outside the window.

    Short windows give up the EQ first, then the stage, then the list; the transport always stays.
    """
    o, v = gap, 2 * gap
    kw, kh = min(340, W - 4 * o), min(420, H - 4 * o)
    out = {"keys": ((W - kw) / 2, max(2 * o, (H - kh) * 0.3) if keys else -kh - 20, kw, kh)}
    w = W - 2 * o
    if layout == "full":
        below = H + v
        out.update(now=(o, -now_h - 40 if immersed else o, w, now_h), eq=(o, below, w, eq_h),
                   list=(o, below + eq_h + v, w, max(LIST_MIN, H // 2)),
                   stage=(0, 0, W, H) if immersed else (o, o + now_h + v, w, max(1, H - 2 * o - now_h - v)))
        return out
    if W >= WIDE and H >= now_h + STAGE_MIN + v + 2 * o:
        lw = max(300, min(460, int(W * 0.32)))
        side = show_list
        left = W - 2 * o - (lw + v if side else 0)
        out["now"] = (o, o, left, now_h)
        out["list"] = (W - o - lw if side else W + v, o, lw, H - 2 * o)
        top, room = o + now_h + v, H - 2 * o - now_h - v
        with_eq = show_eq and layout != "mini" and room - eq_h - v >= STAGE_MIN
        out["eq"] = (o, H - o - eq_h if with_eq else H + v, left, eq_h)
        out["stage"] = (o, top, left, room - (eq_h + v if with_eq else 0))
        return out
    y, room = o + now_h + v, H - 2 * o - now_h - v
    out["now"] = (o, o, w, now_h)
    want_list = show_list and room >= LIST_MIN
    want_eq = show_eq and layout != "mini" and room - eq_h - v >= STAGE_MIN + (LIST_MIN + v if want_list else 0)
    left = room - (eq_h + v if want_eq else 0)
    if want_list:
        ideal = STAGE_MIN if layout == "mini" else min(int(w * 1.02), int(left * 0.50))
        stage = max(STAGE_MIN, min(ideal, left - v - LIST_MIN)) if left - v - LIST_MIN >= STAGE_MIN else 0
    else:
        stage = left if left >= STAGE_MIN else 0
    out["stage"] = (o, y, w, stage) if stage else (o, y, w, 0)
    y += stage + v if stage else 0
    out["eq"] = (o, y, w, eq_h) if want_eq else (-w - v, y, w, eq_h)
    y += eq_h + v if want_eq else 0
    out["list"] = (o, y, w, H - o - y) if want_list else (o, H + v, w, max(LIST_MIN, H // 2))
    return out


def placed(shot, W: int, H: int, stage) -> tuple:
    """Where a picture drawn for ``shot`` = (width, height, stage) goes in a W x H window.

    Until the scene has drawn the new size, the old picture is cropped, never bent: it covers the window
    with its stage as near to the new stage as that allows.
    """
    if shot is None or tuple(shot[:2]) == (W, H):
        return 0, 0, W, H
    w0, h0, (a, b, c, d) = shot
    k = max(W / w0, H / h0)
    w, h = w0 * k, h0 * k
    x, y = stage[0] + stage[2] / 2 - (a + c / 2) * k, stage[1] + stage[3] / 2 - (b + d / 2) * k
    return min(0, max(W - w, x)), min(0, max(H - h, y)), w, h


def on_window(box, W: int, H: int) -> bool:
    x, y, w, h = box
    return w > 0 and h > 0 and x < W and y < H and x + w > 0 and y + h > 0


class Tiles(Gtk.Widget):
    """``host`` supplies look, scene picture and settings; see OmaampWindow."""

    __gtype_name__ = "OmaampTiles"

    def __init__(self, host, children: dict):
        super().__init__(hexpand=True, vexpand=True, focusable=True)
        self.host, self.children = host, children
        self.texture = None  # the scene, covering the whole window
        self.shot = None  # what it was drawn for: (width, height, stage)
        self.hot = "list"
        self.now = 0.0
        self.angle = 0.0  # of the light that runs round the active border
        self.cur, self._from, self._to, self._t, self._key = {}, {}, {}, 1.0, None
        for child in children.values():
            child.set_parent(self)
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._motion)
        self.add_controller(motion)

    def do_dispose(self):
        for child in self.children.values():
            if child.get_parent() is self:
                child.unparent()
        Gtk.Widget.do_dispose(self)

    _pointer = None

    def _motion(self, _ctrl, x, y):
        if (x, y) == self._pointer:  # GTK repeats the position after every relayout
            return
        self._pointer = x, y
        self.host.woke()
        for name in ("keys", "now", "stage", "eq", "list"):
            a, b, w, h = self.cur.get(name, (0, 0, 0, 0))
            if a <= x < a + w and b <= y < b + h:
                self.heat(name)
                return

    def heat(self, name: str) -> None:
        if name != self.hot:
            self.hot = name
            self.queue_draw()

    def do_measure(self, orientation, _for_size):
        return (220, 560, -1, -1) if orientation == Gtk.Orientation.HORIZONTAL else (56, 960, -1, -1)

    @property
    def moving(self) -> bool:
        return self._t < 1

    def do_size_allocate(self, W, H, _baseline):
        want = self.host.plan(W, H)
        key = (W, H, tuple(sorted(want.items())))
        if key != self._key:
            resized = self._key is None or key[:2] != self._key[:2]
            if resized or not self.host.animate:
                self.cur = self._from = self._to = want
                self._t = 1.0
                self.host.kick_frames()  # also when nothing plays: the scene must fit the new size
            else:
                self._from, self._to, self._t = dict(self.cur), want, 0.0
                self.host.kick_frames()
            self._key = key
        border = self.host.look.metrics.border
        for name, child in self.children.items():
            box = self.cur[name]
            child.set_child_visible(on_window(box, W, H))
            if not child.get_child_visible():
                continue
            x, y, w, h = box
            alloc = Gdk.Rectangle()
            alloc.x, alloc.y = int(x) + border, int(y) + border
            alloc.width, alloc.height = max(1, int(w) - 2 * border), max(1, int(h) - 2 * border)
            child.measure(Gtk.Orientation.HORIZONTAL, -1)
            child.measure(Gtk.Orientation.VERTICAL, alloc.width)
            child.size_allocate(alloc, -1)

    def step(self, now: float, dt: float) -> None:
        self.now = now
        self.angle = (self.angle + dt * (8 if self.host.app.chill else 70)) % 360
        if self._t < 1:
            self._t = min(1.0, self._t + dt / MOVE_S)
            q = quint(self._t)
            self.cur = {n: tuple(a + (b - a) * q for a, b in zip(self._from[n], self._to[n])) for n in self._to}
            self.queue_allocate()

    # ------------------------------------------------------------- painting
    def _ring_stops(self, kick):
        look = self.host.look
        low, mid, high = (c for _o, c in look.stops)
        out = []
        for offset, colour in ((0, mid), (0.25, high), (0.5, mid), (0.75, low), (1, mid)):
            stop = Gsk.ColorStop()
            stop.offset, stop.color = offset, rgba(theme.mix(colour, (1, 1, 1), 0.35 * kick))
            out.append(stop)
        return out

    def do_snapshot(self, snap):
        W, H = self.get_width(), self.get_height()
        if W <= 0 or H <= 0:
            return
        host, look = self.host, self.host.look
        m, full = look.metrics, rect(0, 0, W, H)
        bling, kick, burst = host.bling, host.kick * host.bling, host.burst
        stage = self.cur.get("stage", (0, 0, W, H))
        picture = rect(*placed(self.shot, W, H, stage))
        snap.push_clip(full)
        if self.texture is not None:
            snap.append_texture(self.texture, picture)
        if self.texture is None:
            host.draw_flat(snap, stage)
        stops = self._ring_stops(kick)
        for name in ("stage", "now", "eq", "list", "keys"):
            box = self.cur.get(name)
            if box is None or not on_window(box, W, H):
                continue
            x, y, w, h = box
            # a new song's shockwave rocks the tiles as it passes them
            shove = 0.0
            if name not in ("stage", "keys") and burst < 1.6:
                away = (y + h / 2 - stage[1] - stage[3] / 2) / max(H, 1)
                t = burst - abs(away) * 0.35
                if t > 0:
                    shove = 9 * bling * math.sin(t * 15) * math.exp(-t * 4.2) * (1 if away >= 0 else -1)
            snap.save()
            snap.translate(point(0, shove))
            area, outer = rect(x, y, w, h), Gsk.RoundedRect()
            outer.init_from_rect(area, m.rounding)
            hot = name == self.hot and host.focused
            bare = name == "stage" and host.bare_stage
            if hot and not bare and bling > 0.05:  # the active border glows into the gaps, harder on the beat
                snap.push_opacity(min(1.0, bling * (0.35 + 0.65 * kick)))
                snap.push_blur(9 + 8 * kick)
                self._ring(snap, box, m, 5, stops)
                snap.pop()
                snap.pop()
            if name != "stage":
                snap.push_rounded_clip(outer)
                if self.texture is not None:
                    snap.push_blur(22)
                    snap.push_clip(rect(x - 48, y - 48, w + 96, h + 96))
                    snap.append_texture(self.texture, picture)
                    snap.pop()
                    snap.pop()
                snap.append_color(rgba(look.bg, look.tint(name) if self.texture is not None else 1.0), area)
                snap.pop()
            if hot and not bare:
                self._ring(snap, box, m, m.border, stops)
            elif not bare and m.border:
                snap.append_border(outer, [m.border] * 4, [rgba(m.idle, m.idle_alpha)] * 4)
            self.snapshot_child(self.children[name], snap)
            snap.restore()
        snap.pop()

    def _ring(self, snap, box, m, width, stops):
        if width <= 0:
            return
        x, y, w, h = box
        half = m.border / 2
        inner = Gsk.RoundedRect()
        inner.init_from_rect(rect(x + half, y + half, max(1, w - 2 * half), max(1, h - 2 * half)), m.rounding)
        path = Gsk.PathBuilder.new()
        path.add_rounded_rect(inner)
        snap.push_stroke(path.to_path(), Gsk.Stroke.new(width))
        snap.append_conic_gradient(rect(x - 20, y - 20, w + 40, h + 40), point(x + w / 2, y + h / 2),
                                   self.angle, stops)
        snap.pop()


