"""The 3D scene. Bars, orbit and prism are arrangements of one swarm of boxes; waterfall, wave and scope
are arrangements of one ribbon; the demo-scene modes in ``classics`` use both and a cloud of balls, and the concerts add
people and stage lights. Every mode can therefore morph into every other one, even half-way."""

from __future__ import annotations

import math
import sys
import time

import numpy as np
import pygfx as gfx
import pylinalg as la
import wgpu
from rendercanvas.offscreen import OffscreenRenderCanvas

from .calm import CHILL, HALO, LANTERNS, LIGHTS, TIDE, Calm
from .concert import CONCERT, Concert
from .classics import BALLS, LANDSCAPE, SCROLLER, TUNNEL, TWISTER, Classics
from .shapes import BOX_P, Boxes, Final, Ribbon, additive, basic, on_top, smooth, studio, up_normals, zeros

COLS, ROWS = 28, 9  # the swarm: columns across, rows deep
M = COLS * ROWS
T = 40  # cover tiles per side
V, U = 48, 128  # the ribbon: rows, points along each
SAMPLES = 2  # rendered pixels per output pixel, each way
MORPH_S = 1.7
EASE_S = 3.6  # the same, on the way to a chill scene
BARS, ORBIT, WATERFALL, WAVE, SCOPE, PRISM = range(6)
MODES = 20
PI = math.pi


STILL_S = 0.1  # requests further apart than this want the picture of now, not the one before


class Ahead:
    """Hands out the previous picture while the GPU works on this one, instead of waiting for it.

    A Mac lowers its clocks when CPU and GPU take turns, and then misses every second refresh. Working at the same
    time costs one frame of delay. It stands in for the pinned rendercanvas' ImageDownloader, which has one buffer.
    """

    def __init__(self, downloader):
        kind = type(downloader)
        self._ring = [downloader, kind(downloader._device, downloader._buffer_usage)]
        self._waiting = None  # (downloader, its action) of the picture in the making
        self._shown = None  # the picture handed out last
        self._at = 0.0

    def do_sync_download(self, texture, params):
        now, last = time.monotonic(), self._waiting
        mine = self._ring[1] if last and last[0] is self._ring[0] else self._ring[0]
        mine._get_awaitable_for_download(texture, params)
        mine._action.cancel()  # as the original does: only this object may resolve it
        action = type(mine._action)(texture, params)
        action.set_buffer(mine._buffer)
        flowing, self._at = now - self._at < STILL_S, now
        same = self._shown is not None and self._shown["data"].shape[:2] == (texture.size[1], texture.size[0])
        self._waiting = mine, action
        if flowing and same:
            if last is not None:
                self._shown = self._finish(*last)
            return dict(self._shown)  # a copy: the canvas takes it apart. The first time it is the same picture twice: that is the frame of delay
        self._waiting = None
        self._shown = self._finish(mine, action)
        return dict(self._shown)

    @staticmethod
    def _finish(downloader, action):
        downloader._awaitable.sync_wait()
        return action.resolve()


def pick_adapter():
    """Prefer a discrete GPU over the integrated one; software renderers last."""
    rank = {"DiscreteGPU": 0, "IntegratedGPU": 1, "VirtualGPU": 2}
    found = sorted((a for a in wgpu.gpu.enumerate_adapters_sync() if a.info["backend_type"] in ("Vulkan", "Metal")),
                   key=lambda a: rank.get(a.info["adapter_type"], 3))
    if found:
        gfx.renderers.wgpu.select_adapter(found[0])
        return found[0].info["device"]
    return "default"


class World:
    def __init__(self, w, h, ratio=2.0):
        self.ahead = sys.platform == "darwin"
        self.canvas = OffscreenRenderCanvas(size=(w, h), pixel_ratio=ratio)
        self.renderer = gfx.renderers.WgpuRenderer(self.canvas, color_precision="float16", pixel_scale=SAMPLES)
        self.bloom = gfx.renderers.wgpu.PhysicalBasedBloomPass(bloom_strength=0.1, filter_radius=0.006,
                                                               use_karis_average=True)
        self.final = Final()
        self.renderer.effect_passes = [self.bloom, self.final]
        self.scene = scene = gfx.Scene()
        self.cam = gfx.PerspectiveCamera(42, w / h, depth_range=(0.1, 80))
        self.size, self.ratio = (w, h), ratio
        self.bg = gfx.Background.from_color((0.006, 0.004, 0.016, 1), (0.03, 0.012, 0.07, 1))
        self.ground = np.array([0.004, 0.003, 0.010])
        scene.add(self.bg)
        body = gfx.MeshStandardMaterial(color_mode="vertex", metalness=0.92, roughness=0.22)
        body.env_map = studio()
        body.env_map_intensity = 1.1
        self.bars = Boxes(M, [(body, 0), (on_top(additive(basic())), 5)])
        self.caps = Boxes(M, [(basic(), 1)])
        self.ribbon = Ribbon(V, U)
        scene.add(*self.bars.meshes, *self.caps.meshes, *self.ribbon.objects)
        scene.add(gfx.AmbientLight("#fff", 0.15))
        self.lights = [gfx.PointLight("#f0f", 60, decay=2), gfx.PointLight("#0ff", 60, decay=2)]
        scene.add(*self.lights)
        self.rng = np.random.default_rng(3)
        self._build_floor()
        self._build_beams()
        self._build_covers()
        self._build_dust()
        self._build_state()
        self.chill = Calm(self, M, V * U)
        self.classics = Classics(self, V, U)
        self.concert = Concert(self, V * U)
        scene.add(*self.classics.dots.meshes, *self.chill.curtains)

    # ------------------------------------------------------------- building
    def _build_floor(self):
        """A disc whose vertex colours carry the shockwaves."""
        rr, aa = np.meshgrid(np.linspace(0, 1, 110) ** 1.3 * 16, np.linspace(0, 2 * PI, 97), indexing="ij")
        r, a = rr.ravel(), aa.ravel()
        self.floor_r = r.astype(np.float32)
        pos = np.stack([r * np.cos(a), np.zeros(r.size), r * np.sin(a) - 1.6], 1).astype(np.float32)
        q = (np.arange(109)[:, None] * 97 + np.arange(96)[None]).ravel()
        idx = np.concatenate([np.stack([q, q + 1, q + 97], 1), np.stack([q + 1, q + 98, q + 97], 1)])
        self.floor_col = zeros(len(pos), 4)
        mat = basic(side="both")
        mat.alpha_mode = "blend"
        mat.depth_write = False
        floor = gfx.Mesh(gfx.Geometry(indices=idx.astype(np.uint32), positions=pos, colors=self.floor_col,
                                      normals=up_normals(len(pos))), mat)
        floor.render_order = -1
        self.scene.add(floor)

    def _build_beams(self):
        """Soft nested cones of light sweeping from behind the scene, all in one mesh."""
        self.nb, seg = 8, 20
        ang = np.linspace(0, 2 * PI, seg, endpoint=False)
        circle = np.stack([np.cos(ang), 0 * ang, np.sin(ang)], 1)
        a, b = np.arange(seg), (np.arange(seg) + 1) % seg
        tri = np.concatenate([np.stack([a, b, a + seg], 1), np.stack([b, b + seg, a + seg], 1)])
        self.cone = np.stack([np.concatenate([circle * 0.03, circle * q + [0, 11, 0]])
                              for q in (0.55, 0.30, 0.12)]).reshape(-1, 3)
        n = len(self.cone)
        self.cone_lit = np.tile(np.r_[np.ones(seg), np.zeros(seg)], 3) * np.repeat([1, 1.3, 1.3], seg * 2)
        idx = np.concatenate([tri + 2 * seg * q for q in range(3)])
        idx = np.concatenate([idx + n * k for k in range(self.nb)]).astype(np.uint32)
        self.beam_pos, self.beam_col = zeros(n * self.nb, 3), zeros(n * self.nb, 4)
        self.beam_col.data[:, 3] = 1
        self.beam = gfx.Mesh(gfx.Geometry(indices=idx, positions=self.beam_pos, colors=self.beam_col,
                                          normals=up_normals(n * self.nb)), additive(basic(side="both")))
        self.beam.render_order = 3
        self.scene.add(self.beam)

    def _build_covers(self):
        """The cover as T x T tiles, twice: one bursts apart while the next one assembles."""
        j, i = np.mgrid[0:T, 0:T]
        i, j = i.ravel(), j.ravel()
        self.tile_at = np.stack([(i + 0.5) / T - 0.5, 0.5 - (j + 0.5) / T, np.zeros(T * T)], 1)
        self.corner = np.array([(-0.5, -0.5, 0), (0.5, -0.5, 0), (0.5, 0.5, 0), (-0.5, 0.5, 0)]) / T
        uv = np.stack([(i[:, None] + np.array([0, 1, 1, 0])) / T, (j[:, None] + np.array([1, 1, 0, 0])) / T], 2)
        k = np.arange(T * T)[:, None, None] * 4
        idx = (np.array([[0, 1, 2], [0, 2, 3]])[None] + k).reshape(-1, 3).astype(np.uint32)
        d = self.rng.normal(0, 1, (T * T, 3))
        self.fly = d / np.linalg.norm(d, axis=1)[:, None]
        self.spin, self.lag = self.rng.uniform(-9, 9, T * T), self.rng.random(T * T)
        facing = np.tile(np.float32([0, 0, 1]), (T * T * 4, 1))
        self.covers = []
        for _ in range(2):
            pos, pair = zeros(T * T * 4, 3), []
            for flip in (1, -1):
                mesh = gfx.Mesh(gfx.Geometry(indices=idx, positions=pos, normals=facing,
                                             texcoords=uv.reshape(-1, 2).astype(np.float32)),
                                gfx.MeshBasicMaterial(side="both", color="#fff"))
                mesh.local.scale = (1, flip, 1)
                mesh.render_order = 0 if flip > 0 else -9
                mesh.visible = False
                self.scene.add(mesh)
                pair.append(mesh)
            self.covers.append([pos, pair])

    def _build_dust(self):
        self.nd, self.ns = 700, 500  # drifting dust, then sparks
        n = self.nd + self.ns
        self.pp, self.pv = self.rng.uniform((-9, 0.1, -12), (9, 8, 5), (n, 3)), np.zeros((n, 3))
        self.life, self.seed = np.zeros(n), self.rng.random(n)
        self.dust_pos, self.dust_col = gfx.Buffer(self.pp.astype(np.float32)), zeros(n, 4)
        size = np.full(n, 7, np.float32)
        size[:self.nd] = 3 + 4 * self.seed[:self.nd]
        mat = additive(gfx.PointsGaussianBlobMaterial(color_mode="vertex", size_mode="vertex"))
        points = gfx.Points(gfx.Geometry(positions=self.dust_pos, colors=self.dust_col, sizes=gfx.Buffer(size)), mat)
        points.render_order = 8
        self.scene.add(points)

    def _build_state(self):
        i, j = np.meshgrid(np.arange(COLS), np.arange(ROWS))
        self.i, self.j = i.ravel(), j.ravel()
        self.tier = self.j // 3
        around = (self.i + COLS * (self.j % 3)) / (3 * COLS)
        self.theta = PI / 2 + (around + 0.5 / (3 * COLS)) * 2 * PI
        self.ring_band = 1 - np.abs(around * 2 - 1)
        self.turn = around * 2 * PI  # prism: angle round the upright axis, folded six ways like a snowflake
        self.prism_band = np.abs((around * 6) % 1 * 2 - 1)
        mid, last = np.zeros(M, int), 63
        across = (self.i / (COLS - 1) * last * 0.87).astype(int)
        n, half = np.arange(M), np.abs(self.i * 2 / (COLS - 1) - 1)
        rows = np.minimum(self.j * 7, 95)
        # per mode: which history row and band moves a box, where it sits in the gradient, how bright it is,
        # and whether it wears a cap
        flat = (rows, across, self.i / (COLS - 1))
        deep = np.exp(-self.j * 0.2)
        self.tied = {
            BARS: (*flat, deep, 1.0), WATERFALL: (*flat, deep, 0.6),
            WAVE: (*flat, deep + 0.4, 0.0), SCOPE: (*flat, deep + 0.4, 0.0),
            ORBIT: (self.tier * 5, (self.ring_band * last * 0.8).astype(int), self.ring_band,
                    np.exp(-self.tier * 0.5), 1.0),
            PRISM: (self.tier * 4, (self.prism_band * last * 0.8).astype(int), self.prism_band,
                    np.exp(-self.tier * 0.35) * 0.8, 1.0),
            TUNNEL: (mid, (half * last * 0.7).astype(int), self.j / (ROWS - 1), np.full(M, 0.9), 0.0),
            LANDSCAPE: (mid + 2, n * 5 % 50, (n * 5 % 50) / 50, np.full(M, 0.8), 1.0),
            BALLS: (self.tier * 6, (half * last * 0.8).astype(int), half, np.exp(-self.tier * 0.3), 1.0),
            TWISTER: (np.minimum(n // 3, 95), np.array([22, 4, 40])[n % 3], n // 3 / 83, np.full(M, 0.9), 0.0),
            SCROLLER: (mid, 3 + self.j * 5, self.j / (ROWS - 1), np.full(M, 0.55), 0.0),
            LIGHTS: (mid, n * 5 % 46, 0.35 + 0.5 * (n * 5 % 46) / 46, np.full(M, 0.35), 0.0),
            TIDE: (mid, mid, half, np.full(M, 0.3), 0.0), HALO: (mid, mid, half, np.full(M, 0.3), 0.0),
            LANTERNS: (mid, n * 7 % 46, 0.30 + 0.70 * (n * 7 % 46) / 46, np.full(M, 0.9), 0.0),
            **{m: (mid, (half * last * 0.8).astype(int), half, np.zeros(M), 0.0) for m in CONCERT}}  # they paint their own
        delay = np.abs(self.i - (COLS - 1) / 2) / COLS + self.j / ROWS * 0.5
        self.delay = delay / delay.max()
        # weights: how much each mode owns each box, and the scene as a whole
        self.mode, self.p = BARS, 1.0
        self.wbox = np.zeros((MODES, M))
        self.wbox[BARS] = 1
        self.wall = self.wbox[:, 0].copy()
        self.box_from, self.all_from = self.wbox.copy(), self.wall.copy()
        self.peak, self.fall, self.lv = np.zeros(M), np.zeros(M), np.zeros(M)
        self.u = np.linspace(0, 1, U)
        self.rows = np.zeros((V, U))  # waterfall: spectrum rows, newest first
        self.row_max, self.row_t = np.zeros(U), 0.0
        self.trail = np.zeros((V, U))  # scope: recent waveforms, newest first
        self.trail_t = 0.0
        self.silk = np.zeros(U)
        self.clock = 0.0
        self.t0 = None
        self.kick = self.flash = self.last_bass = 0.0
        self.last_kick = -9.0
        self.waves = []
        self.burst = self.fade = 9.0
        self.bling = 0.7
        self.calm = 0.0  # 1 in the chill scenes: no beat, no flash, no burst
        self.heard = np.zeros(64)  # the levels of this frame
        self.drift = 0.0  # a clock for what twinkles; slow when it is calm
        self.yaw = self.pitch = 0.0
        self.stops = self.old = [(0, (0.36, 0.17, 1)), (0.5, (1, 0.17, 0.84)), (1, (0.13, 0.95, 1))]

    # ------------------------------------------------------------- input
    def resize(self, w, h, ratio):
        if ratio != self.ratio:
            self.canvas.set_pixel_ratio(ratio)
            self.ratio = ratio
        if (w, h) != self.size:
            self.canvas.set_logical_size(w, h)
            self.size = (w, h)

    def frame_on(self, x, y, w, h):
        """Compose for this rectangle; the rest of the window shows what lies around it."""
        self.cam.aspect = w / h
        self.cam.set_view_offset(w, h, -x, -y, *self.size)

    def theme(self, bg):
        """Backdrop and floor in the desktop theme's background colour, kept dark enough to glow."""
        b = np.array(bg, float) ** 2.2
        b = b / max(b.max(), 1e-3) * min(b.max(), 0.03)

        def shade(k):
            return tuple((b * k) ** (1 / 2.2)) + (1,)

        self.bg.material = gfx.BackgroundMaterial(shade(0.25), shade(1.1))
        self.ground = b * 0.2

    def recolour(self, stops, fade=True):
        self.old = self.stops if fade else stops
        self.stops = stops
        self.fade = 0.0 if fade else 9.0

    def set_cover(self, img, burst=True):
        """img: H x W x 4 uint8, or None for no cover. The old one bursts, the new one assembles."""
        self.covers.reverse()
        tex = None if img is None else gfx.Texture(np.ascontiguousarray(img), dim=2, generate_mipmaps=True)
        for mesh in self.covers[0][1]:
            mesh.material.map = tex
            mesh.visible = False
        self.burst = 0.0 if burst else 9.0
        if burst and self.mode not in CHILL:
            self.flash = 0.5
            self.waves.append([self.clock, 1.6])

    def go(self, mode, now_=False):
        if mode == self.mode and not now_:
            return
        self.mode, self.p = mode, 1.0 if now_ else 0.0
        self.box_from, self.all_from = self.wbox.copy(), self.wall.copy()
        self.classics.go()
        self.concert.go(mode)

    def poke(self, power=1.0):
        """A click: shockwave, camera kick and a handful of sparks."""
        self.waves.append([self.clock, (0.4 if self.mode in CHILL else 1.4) * power])
        if self.mode in CHILL:
            return
        self.kick = max(self.kick, 0.9 * power)
        self.concert.cue(self.clock)
        self._sparks()

    # ------------------------------------------------------------- frame
    def ramp(self, t):
        """Linear-light colours along the current gradient (cross-fading after a change)."""
        def at(stops):
            offs = [s[0] for s in stops]
            col = np.array([s[1] for s in stops], float) ** 2.2
            return np.stack([np.interp(t, offs, col[:, k]) for k in range(3)], -1)

        m = float(smooth(min(self.fade, 9) / 1.2))
        return at(self.stops) if m >= 1 else at(self.old) * (1 - m) + at(self.stops) * m

    def draw(self, now, feed):
        failed = []

        def frame():
            try:
                self._frame(now, feed)
            except Exception as exc:  # the canvas only logs it and would hand back the previous picture
                failed.append(exc)
                raise

        self.canvas.request_draw(frame)
        context = self.canvas._canvas_context
        if self.ahead and context is not None and context._downloader is not None and not isinstance(context._downloader, Ahead):
            context._downloader = Ahead(context._downloader)
        picture = self.canvas.draw()
        if failed:
            raise failed[0]
        return np.asarray(picture)

    def _frame(self, now, feed):
        dt = 0.016 if self.t0 is None else min(0.05, max(1e-3, now - self.t0))
        self.t0 = now
        self.clock += dt  # scene time: does not jump after a pause
        t = self.clock
        calm = self.calm
        self.drift += dt * (1 - 0.75 * calm)
        self.burst += dt * (1 - 0.5 * calm)
        self.fade += dt * (1 - 0.6 * calm)
        self.p = min(1.0, self.p + dt / (EASE_S if self.mode in CHILL else MORPH_S))
        lay = smooth(self.p * 1.7 - self.delay * 0.7)
        self.wbox = self.box_from * (1 - lay)
        self.wbox[self.mode] += lay
        e = float(smooth(self.p))
        self.wall = self.all_from * (1 - e)
        self.wall[self.mode] += e
        self.calm = calm = float(self.wall[list(CHILL)].sum())
        self.chill.step(dt, feed)
        self.heard = np.asarray(feed["levels"], float)
        bass, kicked = feed["bass"], False
        if self.mode not in CHILL and bass - self.last_bass > 0.035 and bass > 0.3 and t - self.last_kick > 0.28:
            self.kick, self.last_kick, kicked = 1.0, t, True
            self.waves.append([t, 0.8])
            self._sparks()
        self.last_bass = bass
        self.kick *= math.exp(-dt * 6)
        self.flash *= math.exp(-dt * 4)
        if not feed.get("held"):
            self.yaw *= math.exp(-dt * 0.9)
            self.pitch *= math.exp(-dt * 0.9)
        bass = bass * (1 - calm) + self.chill.breath * 0.6 * calm
        self._track_audio(dt, feed)
        self.concert.step(t, dt, kicked)
        self.classics.step(t, dt, feed)
        self._swarm(t, dt, feed)
        self._ribbon(t, dt, feed)
        self.classics.draw(t, feed)
        self.chill.draw()
        self.concert.draw(t)
        self.mirror = self.wall[TUNNEL] + self.concert.mirrored() < 0.3  # no floor under a tunnel, and a crowd covers it
        for mesh in (self.bars.meshes[1], *self.caps.meshes[1::2]):
            mesh.visible = bool(self.mirror)
        self.bars.meshes[3].visible = bool(self.mirror and self.bars.meshes[2].visible)
        self._beams(t, feed)
        self._floor(t)
        self._cover(t)
        self._dust(t, dt, bass)
        self._light(t, bass)
        self._camera(t)
        self.concert.finish(t, self.cam.local.position)
        self.bloom.bloom_strength = 0.03 + 0.13 * self.bling * (1 - 0.35 * calm) + 0.05 * self.kick * self.bling
        self.final.put(kick=self.kick * self.bling * (1 - 0.6 * self.concert.total), flash=self.flash * self.bling)
        self.renderer.render(self.scene, self.cam)

    def shape(self):
        """How the tile's shape changes the composition: half width, bar height, tallness 0..1."""
        asp = self.cam.aspect
        return (2.35 + 1.5 * float(smooth((asp - 0.8) / 1.2)) + 1.5 * float(smooth((asp - 1.7) / 1.3)), 3.1 - 0.7 * float(smooth(asp - 0.9)),
                max(0.0, min(1.0, 1 / asp - 1)))

    # ------------------------------------------------------------- boxes
    def _layout(self, mode, t, feed):
        """Where each box stands in one mode: origin, turn, up, front, half sizes, height, centring."""
        W, Hb, _tall = self.shape()
        i, j, one, nil = self.i, self.j, np.ones(M), np.zeros(M)
        ex, ey, ez = (np.tile(np.float64(v), (M, 1)) for v in ((1, 0, 0), (0, 1, 0), (0, 0, 1)))
        pitch = 2 * W / COLS
        x = (i - (COLS - 1) / 2) * pitch
        if mode == BARS:
            return (np.stack([x, one * 0.02, 1.4 - j * 0.46], 1), ex, ey, ez, one * pitch * 0.37, one * 0.13,
                    Hb * (1 - 0.03 * j), nil)
        if mode == ORBIT:
            a = self.theta + t * 0.12
            up = np.stack([np.cos(a), np.sin(a), nil], 1)
            r = 1.28 + 0.12 * feed["bass"] + self.tier * 0.1
            return (up * r[:, None] + np.stack([nil, one * 2.75, -self.tier * 0.42], 1),
                    np.stack([np.sin(a), -np.cos(a), nil], 1), up, ez, one * 0.037, one * 0.12, one * 1.25, nil)
        if mode == PRISM:
            a = self.turn + t * 0.22 * (1 - 0.35 * self.tier)
            ring, ridge = self.tier, 1 - self.prism_band
            r = 0.20 + 0.40 * ring + 0.30 * ridge * (0.4 + ring) * 0.6 + 0.10 * feed["bass"]
            lean = (0.05 + 0.30 * ring) * (1 + 0.25 * np.sin(t * 0.7))  # shards splay outward like a crystal
            out = np.stack([np.cos(a), nil, np.sin(a)], 1)
            side = np.stack([-np.sin(a), nil, np.cos(a)], 1)
            up = out * lean[:, None] + ey
            up /= np.linalg.norm(up, axis=1)[:, None]
            tall = np.array([4.3, 2.7, 1.5])[ring] * (0.45 + 0.55 * ridge)
            return (out * r[:, None] + np.stack([nil, one * 2.45, nil], 1), side, up, np.cross(side, up),
                    0.010 + 0.014 * ring, one * 0.03, tall, one * 0.5)
        if mode == WATERFALL:  # one low row at the landscape's near edge; the others fold into it
            on = (j == 0).astype(float)
            return (np.stack([x * 1.02, one * 0.02, one * 1.62], 1), ex, ey, ez, pitch * 0.34 * on, 0.05 * on,
                    0.42 * on, nil)
        if mode == WAVE:  # beads riding the silk
            row = np.clip(((j + 0.5) / ROWS * V).astype(int), 0, V - 1)
            at = np.clip(((i + (j % 3) / 3 + (t * 0.35) % 1) / COLS * U).astype(int), 0, U - 1)
            return (self.sheet_w[row, at], ex, ey, ez, one * 0.014, one * 0.014, one * 0.05, one * 0.5)
        if mode == TUNNEL:
            return self.classics.tunnel_gates(t)
        if mode == LANDSCAPE:
            return self.classics.landscape_towers(t)
        if mode == BALLS:
            return self.classics.ball_ring(t, feed)
        if mode == TWISTER:
            return self.classics.twister(t, feed)
        if mode == SCROLLER:
            return self.classics.copper(t)
        if mode == LIGHTS:
            return self.chill.skyline()
        if mode == LANTERNS:
            return self.chill.lanterns()
        if mode in (TIDE, HALO):
            return self.chill.gone()
        if mode in CONCERT:
            return self.concert.boxes(mode, t)
        at = np.clip(((i + 0.5) / COLS * U).astype(int), 0, U - 1)  # SCOPE: rings of ticks round the tube
        a = j / ROWS * 2 * PI + t * 0.8
        up = np.stack([nil, np.cos(a), np.sin(a)], 1)
        return (self.line_s[at] + up * 0.16, ex, up, np.cross(ex, up), one * 0.010, one * 0.010, one * 0.42, nil)

    def _swarm(self, t, dt, feed):
        W, w = self.wbox, self.wall
        if W[WAVE].any():
            self.sheet_w = self._silk(t, feed)
        if w[TIDE] > 0:
            self.chill.sea(V, U)
        if W[SCOPE].any():
            self.line_s = self._tube_line(feed)
        hist, on = feed["history"], [m for m in range(MODES) if W[m].any()]
        target = where = dim = show = 0.0
        for m in on:
            row, band, hue_at, bright, cap = self.tied[m]
            target = target + W[m] * hist[row, band]
            where, dim, show = where + W[m] * hue_at, dim + W[m] * bright, show + W[m] * cap
        rise, sink = (1 - math.exp(-dt * (rate * (1 - self.calm) + 0.6 * self.calm)) for rate in (40, 11))
        self.lv += (target - self.lv) * np.where(target > self.lv, rise, sink)
        lv = self.lv
        parts = [0.0] * 8
        for mode in on:
            for k, value in enumerate(self._layout(mode, t, feed)):
                parts[k] = parts[k] + value * (W[mode][:, None] if value.ndim == 2 else W[mode])
        origin, right, up, front, bw, bd, tall, centre = parts
        right, up, front = (v / (np.linalg.norm(v, axis=1)[:, None] + 1e-9) for v in (right, up, front))
        moving = 4 * self.p * (1 - self.p) * (1 - 0.7 * self.calm)  # boxes leap toward the camera on their way
        hop = np.sin(PI * smooth(self.p * 1.7 - self.delay * 0.7)) * moving
        origin = origin + np.stack([0 * hop, hop * 0.5, hop * 1.3 * np.cos(self.i * 0.7)], 1)
        live = W[list(CONCERT)].sum(0)
        firm = W[LANTERNS] + 0.6 * W[LIGHTS] + live  # these keep their height whatever the music does
        h = np.minimum(0.05, tall) * (1 - firm) + (lv ** 1.25 * (1 - firm) + firm) * tall
        self.bars.place(origin - up * (h * centre)[:, None], right, up, front, bw, bd, h)
        # paint: a dark metal body, brighter where the level has climbed; at a concert the boxes shine by themselves
        B, yy = self.bling, BOX_P[None, :, 1]
        climb = np.where(centre[:, None] > 0.25, np.abs(yy * 2 - 1), yy) * lv[:, None]
        base = self.ramp(np.clip(0.15 + 0.85 * climb, 0, 1))
        hue = self.ramp(where)
        one = np.ones((M, 24, 1))
        skin = 0.18 * base + 0.72 * hue[:, None] + 0.04
        lit, paper = self.concert.on or self.wall[LANTERNS] > 1e-4, W[LANTERNS][:, None, None]
        for mesh in self.bars.meshes[2:]:
            mesh.visible = bool(lit)
        if lit:
            lamp = np.zeros((M, 24, 3))
            if self.wall[LANTERNS] > 1e-4:  # thin paper: dark outside, and the flame inside is at the bottom
                skin = skin * (1 - 0.85 * paper)
                lamp += paper * self.chill.flame(hue, yy, lv)
            if self.concert.on:
                body, light = self.concert.paint(t)
                skin = skin * (1 - live)[:, None, None] + body[:, None]
                lamp += light[:, None]
            self.bars.paint(1, np.concatenate([lamp, one], 2))
        self.bars.paint(0, np.concatenate([skin, one], 2))
        # peak caps float above and fall with gravity
        up_now = lv >= self.peak
        self.fall = np.where(up_now, 0, self.fall + 1.5 * dt)
        self.peak = np.where(up_now, lv, np.maximum(lv, self.peak - self.fall * dt))
        above = 0.05 + self.peak ** 1.25 * tall * (1 - centre) + 0.06
        self.cap_at = origin + up * above[:, None]
        self.caps.place(self.cap_at, right, up, front, bw * show, bd * show, 0.028 * show)
        col = (hue * 0.80 + self.ramp(np.clip(self.peak * 1.1, 0.55, 1)) * 0.20 + 0.05)
        col = col * ((0.35 + 0.95 * B) * dim * (0.3 + self.peak))[:, None]
        self.caps.paint(0, np.repeat(np.concatenate([col, np.ones((M, 1))], 1)[:, None], 24, 1))

    # ------------------------------------------------------------- ribbon
    def _silk(self, t, feed):
        """Wave: a twisting sheet of silk that carries the waveform."""
        half, _h, tall = self.shape()
        W, u, v = half * 1.05, self.u, np.linspace(-0.5, 0.5, V)[:, None]
        env = np.sin(PI * u) ** 0.6
        twist = u * 2.6 * PI - t * 0.55
        width = 0.75 + 0.35 * tall + 0.35 * feed["bass"]
        lag = np.clip((np.arange(U)[None] - (np.abs(v) * 26)).astype(int), 0, U - 1)
        swell = self.silk[lag] * (1.15 + 0.5 * tall) * (1 - 0.6 * np.abs(v))
        y = 2.0 + 0.25 * np.sin(u * 3.1 + t * 0.4) + env * swell + v * width * np.sin(twist)
        z = v * width * 1.5 * np.cos(twist) + 0.3 * np.sin(u * 4 - t * 0.3)
        return np.stack([np.broadcast_to((u - 0.5) * 2 * W, y.shape), np.maximum(y, 0.03),
                         np.broadcast_to(z, y.shape)], 2)

    def _tube_line(self, feed):
        half, _h, tall = self.shape()
        env = np.sin(PI * self.u) ** 0.35
        y = 1.9 + self.trail_now * env * (1.05 + 0.55 * tall)
        return np.stack([(self.u - 0.5) * 2.1 * half, np.maximum(y, 0.05), 0 * y], 1)

    def _track_audio(self, dt, feed):
        """Histories the ribbon needs, at their own steady pace whatever the frame rate."""
        wave = feed["wave"]
        at = np.linspace(0, len(wave) - 1, U)
        self.trail_now = np.interp(at, np.arange(len(wave)), wave)
        soft = np.convolve(np.pad(wave, 24, mode="edge"), np.hanning(49) / 24, mode="valid")
        self.silk += (np.interp(at, np.arange(len(wave)), soft) - self.silk) * (1 - math.exp(-dt * 14))
        self.trail_t += dt
        if self.trail_t > 1 / 30:
            self.trail_t = 0.0
            self.trail = np.roll(self.trail, 1, 0)
            self.trail[0] = self.trail_now
        lv = feed["levels"]
        mirrored = np.interp(np.abs(self.u * 2 - 1) * -0.85 + 0.88, np.linspace(0, 1, len(lv)), lv)
        self.row_max = np.maximum(self.row_max, mirrored)
        self.row_t += dt * 16  # rows per second
        while self.row_t >= 1:
            self.row_t -= 1
            self.rows = np.roll(self.rows, 1, 0)
            self.rows[0] = np.convolve(np.pad(self.row_max, 2, mode="edge"), [0.1, 0.2, 0.4, 0.2, 0.1], "valid")
            self.row_max = mirrored * 0.6

    def _ribbon(self, t, dt, feed):
        w = self.wall
        total = float(w[WATERFALL] + w[WAVE] + w[SCOPE] + w[LANDSCAPE] + w[TIDE])
        self.ribbon.show(total > 0.004, w[WAVE] + w[SCOPE] > 0.004)
        if total <= 0.004:
            return
        half, _h, tall = self.shape()
        B, u, v = self.bling, self.u, np.arange(V)[:, None] / (V - 1)
        sheet, scol, line, lcol = 0.0, 0.0, 0.0, 0.0
        hue = self.ramp(np.abs(u * 2 - 1))
        if w[WATERFALL] > 0:  # a valley: treble low in the middle, bass as mountains on both sides
            x = (u - 0.5) * 2
            z = 1.6 - (np.arange(V)[:, None] + self.row_t) * 0.21
            near = np.clip((np.arange(V)[:, None] + self.row_t) / 2.0, 0, 1)
            lvl = self.rows * near
            y = 0.02 + lvl ** 1.35 * (0.25 + 1.5 * np.abs(x) ** 1.1) * (1.35 + 0.35 * tall)
            spread = half * (1.05 + 0.75 * v)
            p = np.stack([x * spread, y, np.broadcast_to(z, y.shape)], 2)
            far = np.exp(-v * 1.5) * np.clip((1 - v) * 6, 0, 1)
            crest = self.ramp(np.clip(lvl * 1.25, 0, 1))
            mix = hue[None] * 0.45 + crest * 0.55
            body = mix * (lvl ** 2 * 0.22 * far)[..., None] + self.ground * 0.6
            edge = mix * ((0.10 + (0.7 + 1.5 * B) * lvl ** 1.5) * far * (1 + 0.5 * self.kick * B))[..., None]
            k = w[WATERFALL]
            sheet, scol, line, lcol = k * p, k * body, k * (p + [0, 0.012, 0]), k * edge
        if w[LANDSCAPE] > 0:
            k = w[LANDSCAPE]
            sheet, scol, line, lcol = (old + k * new for old, new in
                                       zip((sheet, scol, line, lcol), self.classics.landscape_sheet(t)))
        if w[TIDE] > 0:
            k = w[TIDE]
            sheet, scol, line, lcol = (old + k * new for old, new in zip((sheet, scol, line, lcol), self.chill.water_sheet()))
        if w[WAVE] > 0:
            p = self.sheet_w if self.wbox[WAVE].any() else self._silk(t, feed)
            c = self.ramp(np.clip(0.5 + 0.5 * np.sin(u * 3 + v * 2.2 - t * 0.35), 0, 1))
            edge = np.abs(v * 2 - 1)
            ends = np.clip(np.sin(PI * u) * 3, 0, 1)[None]
            heat = 0.25 + 0.9 * np.abs(self.silk)[None] + 0.4 * self.kick * B
            k = w[WAVE]
            sheet = sheet + k * p
            scol = scol + k * (c * ((0.035 + 0.10 * heat) * ends * (1.2 - 0.5 * edge))[..., None])
            line = line + k * (p + [0, 0.004, 0.004])
            lcol = lcol + k * (c * ((0.10 + (0.35 + 0.8 * B) * heat * (0.25 + edge ** 3)) * ends)[..., None])
        if w[SCOPE] > 0:
            c0 = self._tube_line(feed)
            d = np.gradient(c0, axis=0)
            d /= np.linalg.norm(d, axis=1)[:, None] + 1e-9
            nrm = np.stack([-d[:, 1], d[:, 0], 0 * u], 1)
            a = v[:, 0] * 2 * PI
            r = (0.045 + 0.03 * feed["bass"] + 0.02 * self.kick * B) * np.clip(np.sin(PI * u) * 8, 0.15, 1)
            p = c0[None] + (np.cos(a)[:, None, None] * nrm[None]
                            + np.sin(a)[:, None, None] * np.array([0, 0, 1.0])) * r[None, :, None]
            tint = self.ramp(u)
            hot = (tint * 0.75 + 0.45) * (1.1 + 1.5 * B + 0.8 * self.kick * B)
            env = np.sin(PI * u) ** 0.35
            ty = 1.9 + self.trail * env * (1.05 + 0.55 * tall) * (1 - 0.35 * v)
            ghost = np.stack([np.broadcast_to((u - 0.5) * 2.1 * half * (1 + 0.25 * v), ty.shape),
                              np.maximum(ty, 0.04), np.broadcast_to(-v * 6.5 - self.trail_t * 4, ty.shape)], 2)
            k = w[SCOPE]
            sheet, scol = sheet + k * p, scol + k * np.broadcast_to(hot, p.shape)
            line = line + k * ghost
            lcol = lcol + k * tint[None] * ((0.15 + 0.75 * B) * np.exp(-v * 3.0)
                                            * np.clip((1 - v) * 5, 0, 1))[..., None]
        if total < 0.999:  # it unrolls out of the front row of bars, and folds back into it
            seed = np.zeros((V, U, 3))
            seed[..., 0], seed[..., 1], seed[..., 2] = (u - 0.5) * 2 * half, 0.02, 1.6 - v * 0.4
            sheet, line = sheet + seed * (1 - total), line + seed * (1 - total)
            lcol = lcol * total
        self.ribbon.put(sheet, scol, line, lcol)

    # ------------------------------------------------------------- surroundings
    def _light(self, t, bass):
        col = self.ramp(np.array([0.35, 1.0]))
        ring = float(self.wall[ORBIT])
        for light, c, x in zip(self.lights, col, (-4, 4)):
            light.color = tuple(np.clip(c ** (1 / 2.2), 0, 1))
            light.intensity = (40 + 110 * bass) * (1 - 0.78 * ring)
            at = np.array((x * math.cos(t * 0.3), 3.6, 4.2 + 1.2 * math.sin(t * 0.4)))
            live = self.concert.total  # at a concert they hang over the front of the stage
            light.intensity *= 1 - 0.45 * live
            light.color = tuple(np.clip((c * (1 - 0.6 * live) + 0.5 * live) ** (1 / 2.2), 0, 1))  # and are nearly white
            light.local.position = at * (1 - live) + np.array((x * 0.75, 3.9, -1.9)) * live

    def _beams(self, t, feed):
        on = max(0.0, self.bling - 0.25) / 0.75 * (1 - float(self.wall[TUNNEL])) * (1 - self.calm) * max(0.0, 1 - 2 * self.concert.total)
        self.beam.visible = on > 0
        if on <= 0:
            return
        k = np.arange(self.nb)
        col, u = self.ramp(k / (self.nb - 1)), k / (self.nb - 1) * 2 - 1
        phase = t * (0.5 + 0.13 * (k % 3)) + k * 1.7
        lv = feed["levels"][(k / self.nb * 50).astype(int)]
        g = on * (0.012 + 0.10 * lv ** 2 + 0.16 * self.kick)
        tz, tx = -u * 0.35 + 0.38 * np.sin(phase), 0.12 * np.cos(phase * 0.8)
        cz, sz, cx, sx = (f(a)[:, None] for a in (tz, tx) for f in (np.cos, np.sin))
        p = self.cone[None]
        x, y, z = p[..., 0] * cz - p[..., 1] * sz, p[..., 0] * sz + p[..., 1] * cz, p[..., 2]
        self.beam_pos.data[:] = np.stack([x + (u * 5.2)[:, None], y * cx - z * sx, y * sx + z * cx - 5.4],
                                         2).reshape(-1, 3)
        self.beam_col.data[:, :3] = (col[:, None] * (g[:, None] * self.cone_lit[None])[..., None]).reshape(-1, 3)
        self.beam_pos.update_full()
        self.beam_col.update_full()

    def _floor(self, t):
        r, c = self.floor_r, self.ramp(np.array([0.2, 0.7]))
        out = self.floor_col.data
        out[:, :3] = self.ground + c[0] * (0.05 * np.exp(-((r / 4.5) ** 2)))[:, None]
        self.waves = [w for w in self.waves if t - w[0] < 1.8]
        for born, power in self.waves:
            q = t - born
            ring = np.exp(-(((r - 1 - q * 6.5) / (0.10 + q * 0.22)) ** 2)) * power * math.exp(-q * 2.2) * self.bling
            out[:, :3] += c[1] * (ring * 1.4 * (1 - 0.8 * self.concert.total))[:, None]
        out[:, 3] = (0.56 + 0.44 * smooth((r - 4) / 8)) * (1 - 0.25 * self.wall[LIGHTS]) * (1 - smooth(self.wall[TUNNEL] * 1.5))
        self.floor_col.update_full()

    def _cover_pose(self):
        """Size, centre, roundness and swing of the cover, blended over the modes that are on."""
        tall = self.shape()[2]
        self.cover_y = 3.35 + 0.5 * tall
        poses = {BARS: (3.5, 0, self.cover_y, -3.7, 0, 0.16), ORBIT: (2.0, 0, 2.75, 0.1, 1, 0.35),
                 WATERFALL: (5.2, 0, 1.75 + 0.5 * tall, -8.6, 1, 0.0),  # a sun on the horizon
                 WAVE: (3.0, 0, 2.6 + 0.4 * tall, -3.2, 0, 0.12), SCOPE: (3.0, 0, 2.5 + 0.4 * tall, -3.4, 0, 0.12),
                 PRISM: (3.9, 0, self.cover_y - 0.1, -3.9, 0, 0.10),
                 LANDSCAPE: (6.0, 0, 2.6 + 0.6 * tall, -9.5, 1, 0.0), BALLS: (4.4, 0, self.cover_y, -4.6, 0, 0.12),
                 TWISTER: (3.9, 0, self.cover_y - 0.2, -3.9, 0, 0.12),
                 SCROLLER: (2.3, 0, 4.15 + 0.3 * tall, -1.2, 0, 0.45),
                 LIGHTS: (1.9, 0, 1.12, -1.2, 0, 0.0), TIDE: (4.4, 0, 3.7 + 0.8 * tall, -11.5, 1, 0.0),
                 HALO: (1.85, 0, self.chill.planet_y(), 0, 1, 0.0), LANTERNS: (2.3, 0, 2.3 + 0.3 * tall, 0.3, 0, 0.0),
                 **{m: self.concert.venues[m].cover for m in self.concert.on}}
        if self.wall[TUNNEL] > 0:  # the light at its end
            x, y, z = self.classics._bore(np.float64(24.0))
            poses[TUNNEL] = (4.6, x, y, z, 1, 0.0)
        return sum(np.array(poses[m], float) * self.wall[m] for m in poses)

    def _cover(self, t):
        size, cx, cy, cz, disc, swing = self._cover_pose()
        q = self.burst
        yaw = swing * math.sin(t * 0.7)
        c, s = math.cos(yaw), math.sin(yaw)
        turn = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
        dim = 1 - 0.45 * float(self.wall[WAVE] + self.wall[SCOPE]) - 0.25 * float(self.wall[PRISM] + self.wall[TWISTER]) - 0.5 * float(self.wall[BALLS])
        loose = 1 - 0.92 * self.calm  # in the chill scenes a cover dissolves in place instead of flying apart
        for k, (pos, pair) in enumerate(self.covers):
            if pair[0].material.map is None:
                continue
            if k == 0:  # assembling
                away, alive = 1 - smooth((q - 0.55 - self.lag * 0.55) / 0.9), q > 0.5
            else:  # bursting
                away, alive = np.clip((q - self.lag * 0.12) / 1.25, 0, 1) ** 0.7, q < 1.4
            for mesh in pair:
                mesh.visible = bool(alive and (mesh is pair[0] or self.mirror))
            if not alive:
                if k and q > 2:  # done bursting: let the old cover's texture go
                    for mesh in pair:
                        mesh.material.map = None
                continue
            off = self.fly * (away * (4.2 if k else 3.4) * loose)[:, None]
            swirl = away * 2.2
            x, z = off[:, 0].copy(), off[:, 2].copy()
            off[:, 0], off[:, 2] = x * np.cos(swirl) - z * np.sin(swirl), x * np.sin(swirl) + z * np.cos(swirl)
            if k:
                off[:, 1] -= 2.0 * away ** 2 * loose
            scale = np.clip((1 if k else 1.15) - away, 0, 1)
            a = self.spin * away * loose
            v = self.corner[None] * scale[:, None, None]
            v = np.stack([v[..., 0] * np.cos(a)[:, None], v[..., 1], v[..., 0] * np.sin(a)[:, None]], 2)
            p = self.tile_at[:, None] + v
            if disc > 0:
                rad = np.hypot(p[..., 0], p[..., 1])[..., None]
                p = p * (1 - disc + disc * np.minimum(1, 0.48 / np.maximum(rad, 1e-6)))
            p = (p @ turn.T) * size + np.array([cx, cy, cz]) + off[:, None]
            p[..., 1] = np.maximum(p[..., 1], 0.03)
            pos.data[:] = p.reshape(-1, 3)
            pos.update_full()
            g = dim * (0.85 + 0.22 * self.kick * self.bling) + 1.3 * self.bling * loose * float(np.mean(away))
            for mesh, f in zip(pair, (1, 0.8)):
                mesh.material.color = (g * f, g * f, g * f, 1)

    def _sparks(self):
        if self.bling < 0.15 or self.concert.total > 0.5 or not hasattr(self, "cap_at"):
            return
        dead = np.nonzero(self.life[self.nd:] <= 0)[0][:int(70 * self.bling)] + self.nd
        if not len(dead):
            return
        chance = self.lv ** 3 + 1e-6
        k = self.rng.choice(M, len(dead), p=chance / chance.sum())
        tip = self.cap_at[k]
        round_ = float(self.wall[ORBIT] + self.wall[PRISM] + self.wall[TUNNEL])
        out = tip - np.array([0, 2.7 * round_, 0])
        out /= np.linalg.norm(out, axis=1)[:, None] + 1e-6
        self.pp[dead] = tip
        self.pv[dead] = (self.rng.normal(0, 0.7, (len(dead), 3)) + np.array([0, 2.6, 0.5]) * (1 - round_)
                         + out * 2.4 * round_)
        self.life[dead] = self.rng.uniform(0.6, 1.3, len(dead))

    def _dust(self, t, dt, bass):
        n, p, v = self.nd, self.pp, self.pv
        p[:n, 1] += dt * (1 - 0.6 * self.calm) * (0.10 + 0.5 * bass * self.seed[:n])
        p[:n, 0] += dt * 0.12 * np.sin(self.drift * 0.4 + self.seed[:n] * 40) * (1 - 0.6 * self.calm)
        p[:n, 1] = np.where(p[:n, 1] > 8, 0.1, p[:n, 1])
        p[:n, 2] += dt * (1.6 * float(self.wall[WATERFALL]) + 5 * float(self.wall[TUNNEL] + self.wall[LANDSCAPE]))  # flying over the landscape
        p[:n, 2] = np.where(p[:n, 2] > 5, -12, p[:n, 2])
        v[n:, 1] -= 3.4 * dt
        p[n:] += v[n:] * dt
        self.life[n:] -= dt
        v[n:, 1] = np.where(p[n:, 1] < 0.03, np.abs(v[n:, 1]) * 0.5, v[n:, 1])
        p[n:, 1] = np.maximum(p[n:, 1], 0.03)
        light = np.empty(len(p))
        light[:n] = (0.10 + 0.5 * self.kick * self.bling) * (0.3 + 0.7 * np.sin(self.drift * 1.3 + self.seed[:n] * 90) ** 2)
        light[n:] = np.clip(self.life[n:], 0, 1) * 3.2 * self.bling
        self.dust_pos.data[:] = p
        self.dust_col.data[:, :3] = self.ramp(self.seed) * light[:, None]
        self.dust_col.data[:, 3] = 1
        self.dust_pos.update_full()
        self.dust_col.update_full()

    # ------------------------------------------------------------- camera
    def _view(self, mode, t):
        """(angle, elevation, outline points) for one mode; the camera fits the points in the tile."""
        W, H, tall = self.shape()

        def box(x, y0, y1, z0, z1):
            return [(a, b, c) for a in (-x, x) for b in (y0, y1) for c in (z0, z1)]

        if mode == BARS:
            back = [(x, y, -3.7) for x in (-1.6, 1.6) for y in (1.9, self.cover_y + 1.7)]
            return 0.34 * math.sin(t * 0.23), 0.27 + 0.05 * math.sin(t * 0.17) + 0.14 * tall, \
                box(W, 0, H * 0.62, 1.6, -2.4) + back
        if mode == ORBIT:
            a = np.linspace(0, 2 * PI, 25)
            ring = np.stack([np.cos(a) * 2.5, 2.75 + np.sin(a) * 2.5, 0 * a], 1)
            return 0.8 * math.sin(t * 0.31), 0.13 + 0.10 * math.sin(t * 0.27) + 0.08 * tall, \
                np.concatenate([ring, ring - [0, 0, 0.85], [[0, 0, 0]]])
        if mode == WATERFALL:
            top = 1.75 + 0.5 * tall + 2.4
            return 0.12 * math.sin(t * 0.2), 0.20 + 0.03 * math.sin(t * 0.15) + 0.10 * tall, \
                box(W * 0.80, 0.12, 0.5, 1.7, 1.7) + [(x, top, -8.6) for x in (-1.8, 1.8)]
        if mode == WAVE:
            return 0.42 * math.sin(t * 0.27), 0.10 + 0.06 * math.sin(t * 0.21), \
                box(W * 0.93, 0.2, 3.5 + 0.7 * tall, 0.5, -0.5)
        if mode == SCOPE:
            return 0.38 * math.sin(t * 0.21), 0.09 + 0.05 * math.sin(t * 0.18) + 0.05 * tall, \
                box(W * 0.95, 0.2, 3.3 + 0.8 * tall, 0.2, -0.6)
        if mode == TUNNEL:
            return 0.0, 0.0, box(1.15, 1.45, 3.75, 0, 0)
        if mode == LANDSCAPE:
            return 0.10 * math.sin(t * 0.19), 0.17 + 0.04 * math.sin(t * 0.23) + 0.05 * tall, \
                box(W * 0.72, 0.6, 3.6, 0.0, 0.0)
        if mode == BALLS:
            return 0.35 * math.sin(t * 0.19), 0.16 + 0.10 * math.sin(t * 0.26) + 0.06 * tall, \
                box(1.75, 0.2, 4.4, 1.2, -1.2)
        if mode == TWISTER:
            return 0.30 * math.sin(t * 0.25), 0.08 + 0.10 * math.sin(t * 0.19) + 0.05 * tall, \
                box(1.95 + 0.6 * (W - 2.35), 0.1, 4.6 + 0.5 * tall, 0.5, -0.8)
        if mode == SCROLLER:
            return 0.28 * math.sin(t * 0.33), 0.06 + 0.06 * math.sin(t * 0.27), \
                box(W * 0.98, 0.5, 5.0 + 0.4 * tall, 1.6, -1.0)
        c = self.chill.t
        if mode == LIGHTS:
            return 0.05 * math.sin(c * 0.06), 0.05 + 0.02 * tall, \
                box(W * 0.62, 0.05, 4.7 + 1.3 * tall, 0.0, 0.0)
        if mode == TIDE:
            return 0.04 * math.sin(c * 0.05), 0.13 + 0.01 * math.sin(c * 0.07) + 0.03 * tall, \
                box(W * 0.72, 0.2, 0.6, 1.4, 1.4) + [(x, 6.2 + 1.2 * tall, -11.5) for x in (-2.4, 2.4)]
        if mode == HALO:
            r = 2.55 + 0.30 * (W - 2.35)
            return 0.10 * math.sin(c * 0.05), 0.10 + 0.03 * math.sin(c * 0.06), box(r, 0.7, 4.5 + 0.3 * tall, 0.0, 0.0)
        if mode == LANTERNS:
            return 0.08 * math.sin(c * 0.05), 0.07 + 0.02 * math.sin(c * 0.06), \
                box(W * 0.72, 0.2, 4.6 + 0.8 * tall, 0.6, -0.6)
        return 0.16 * math.sin(t * 0.2), 0.10 + 0.07 * math.sin(t * 0.23) + 0.08 * tall, \
            box(1.45, 0.35, 4.5, 0.6, -0.6) + [(x, self.cover_y + 1.75, -3.9) for x in (-1.5, 1.5)]

    def _fit(self, t, asp, tan, share):
        """The camera for the scenes that stand round the middle: it turns, and keeps their outline in the tile."""
        views = [(float(self.wall[m]) / share, self._view(m, t)) for m in range(MODES) if m not in CONCERT and self.wall[m] > 1e-4]
        ang = sum(w * v[0] for w, v in views) + math.sin(PI * smooth(self.p)) * 0.5 * (self.p < 1) * (1 - 0.85 * self.calm) + self.yaw
        el = sum(w * v[1] for w, v in views) + self.pitch
        fwd = np.array([math.sin(ang) * math.cos(el), math.sin(el), math.cos(ang) * math.cos(el)])
        right = np.array([math.cos(ang), 0, -math.sin(ang)])
        up = np.cross(fwd, right)
        dist = centre = 0.0
        for w, (_a, _e, pts) in views:
            pts = np.asarray(pts, float)
            y, f, x = pts @ up, pts @ fwd, np.abs(pts @ right)
            c = (y.max() + y.min()) / 2
            for _ in range(6):  # recentre vertically at the fitted distance
                d = max((f + x / (tan * asp)).max(), (f + np.abs(y - c) / tan).max())
                n = (y - c) / (d - f)
                c += (n.max() + n.min()) / 2 * d * 0.7
            dist, centre = dist + w * d * 1.05, centre + w * c
        dist *= 1 - 0.03 * self.kick * self.bling
        pos = up * centre + fwd * dist
        pos[1] = max(pos[1], 0.25)
        return pos, up * centre

    def _camera(self, t):
        asp = self.cam.aspect
        tan = math.tan(math.radians(self.cam.fov) / 2) * 2 / (1 + asp)  # pygfx's fov is the mean of both axes
        live = self.concert.total
        pos = look = 0.0
        if live < 1 - 1e-4:
            pos, look = (v * (1 - live) for v in self._fit(t, asp, tan, 1 - live))
        for mode, k in self.concert.on.items():
            p, at = self.concert.view(mode, t, asp, tan, self.yaw, self.pitch)
            pos, look = pos + p * k, look + at * k
        self.cam.local.position = pos
        self.cam.look_at(look)
        if roll := self.classics.roll:
            self.cam.local.rotation = la.quat_mul(self.cam.local.rotation, (0, 0, math.sin(roll / 2), math.cos(roll / 2)))
