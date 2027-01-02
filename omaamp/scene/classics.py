"""Demo-scene classics, in three dimensions and driven by the music.

A tunnel of dots, a flight over a landscape, vector balls, a twister and a sine scroller over copper bars.
They use the world's boxes and ribbon, plus one cloud of shaded balls, so they morph like every other mode.
"""

from __future__ import annotations

import math

import numpy as np
import pygfx as gfx

from .calm import CHILL, HALO
from .concert import CLUB, CONCERT
from .shapes import smooth, zeros

TUNNEL, LANDSCAPE, BALLS, TWISTER, SCROLLER = range(6, 11)
DOTTED = (TUNNEL, LANDSCAPE, BALLS, SCROLLER, *CHILL, *CONCERT)
PI = math.pi
RINGS, AROUND, STEP = 96, 64, 0.42  # the tunnel: rings, dots per ring, distance between rings
FAR = 40.0
LIFT = 2.6  # height of the tunnel's axis
ROW = 0.30  # the landscape: distance between its rows
SOLID = 640  # vector balls; the other dots are stars behind them
TEXT_H, TEXT_W = 16, 84  # the scroller's window, in dots
HOLD_S = 7.0  # how long the vector balls keep one shape


def ball_sprite(n=64):
    """A ball lit from the upper left: what the Amiga drew by hand, with a rim light it had no colours for."""
    y, x = np.mgrid[0:n, 0:n] / (n - 1) * 2 - 1
    r2 = x * x + y * y
    z = np.sqrt(np.clip(1 - r2, 0, 1))
    light = np.array([-0.45, -0.62, 0.64])
    facing = np.clip(x * light[0] + y * light[1] + z * light[2], 0, 1)
    value = 0.10 + 0.42 * facing + 0.9 * facing ** 24 + 0.16 * (1 - z) ** 3
    img = np.zeros((n, n, 4), np.uint8)
    img[..., :3] = (np.clip(value, 0, 1) ** (1 / 2.2) * 255)[..., None]
    img[..., 3] = (r2 < 0.96) * 255
    return gfx.Texture(img, dim=2, generate_mipmaps=True)


class Dots:
    """``n`` balls in one draw call, and their reflection in the floor."""

    def __init__(self, n):
        self.pos, self.col, self.size = zeros(n, 3), zeros(n, 4), gfx.Buffer(np.zeros(n, np.float32))
        self.col.data[:, 3] = 1
        geometry = gfx.Geometry(positions=self.pos, colors=self.col, sizes=self.size)
        self.meshes = []
        for flip in (1, -1):
            mat = gfx.PointsSpriteMaterial(sprite=ball_sprite(), color_mode="vertex", size_mode="vertex",
                                           size_space="world", alpha_mode="solid", alpha_test=0.5)
            points = gfx.Points(geometry, mat)
            points.local.scale = (1, flip, 1)
            points.render_order = 0 if flip > 0 else -9
            points.visible = False
            self.meshes.append(points)

    def show(self, on, mirrored):
        self.meshes[0].visible, self.meshes[1].visible = on, on and mirrored

    def put(self, pos, size, rgb):
        self.pos.data[:], self.size.data[:], self.col.data[:, :3] = pos, size, rgb
        self.pos.data[size < 1e-3, 2] = 1e4  # behind the camera: a point of no size would still draw a speck
        for buf in (self.pos, self.size, self.col):
            buf.update_full()


# ------------------------------------------------------------- shapes for the balls
def _fit(points):
    """SOLID points within a unit ball, lowest first, so a morph keeps its colours in layers."""
    p = np.asarray(points, float)
    p = p[np.linspace(0, len(p) - 1, SOLID).astype(int)]
    p = p - (p.max(0) + p.min(0)) / 2
    return p[np.argsort(p[:, 1], kind="stable")] / np.linalg.norm(p, axis=1).max()


def shapes():
    k = np.arange(SOLID)
    golden = k * PI * (3 - math.sqrt(5))
    h = 1 - 2 * (k + 0.5) / SOLID
    ball = np.stack([np.sqrt(1 - h * h) * np.cos(golden), h, np.sqrt(1 - h * h) * np.sin(golden)], 1)
    g = np.linspace(-1, 1, 11)
    cube = np.stack(np.meshgrid(g, g, g, indexing="ij"), -1).reshape(-1, 3)
    cube = cube[np.abs(cube).max(1) > 0.99]
    a, b = (v.ravel() for v in np.meshgrid(np.arange(40) / 40 * 2 * PI, np.arange(16) / 16 * 2 * PI, indexing="ij"))
    torus = np.stack([(1 + 0.42 * np.cos(b)) * np.cos(a), (1 + 0.42 * np.cos(b)) * np.sin(a), 0.42 * np.sin(b)], 1)
    s = np.arange(128) / 128 * 2 * PI
    line = np.stack([(2 + np.cos(3 * s)) * np.cos(2 * s), (2 + np.cos(3 * s)) * np.sin(2 * s), -np.sin(3 * s)], 1)
    ahead = np.roll(line, -1, 0) - line
    side = np.cross(ahead, [0, 0, 1.0])
    side /= np.linalg.norm(side, axis=1)[:, None]
    over = np.cross(side, ahead)
    over /= np.linalg.norm(over, axis=1)[:, None]
    c = np.arange(5) / 5 * 2 * PI
    knot = (line[:, None] + 0.34 * (np.cos(c)[None, :, None] * side[:, None] + np.sin(c)[None, :, None] * over[:, None]))
    q = np.linspace(0, 1, 250)
    strands = [np.stack([0.5 * np.cos(q * 5 * PI + o), q * 2.4 - 1.2, 0.5 * np.sin(q * 5 * PI + o)], 1) for o in (0, PI)]
    rungs = [(strands[0][m] * (1 - f) + strands[1][m] * f)[None] for m in range(5, 250, 12) for f in np.linspace(.12, .88, 7)]
    u, v = (w.ravel() for w in np.meshgrid(np.arange(40) / 40 * 2 * PI, np.linspace(0.06, PI - 0.06, 16), indexing="ij"))
    heart = np.stack([16 * np.sin(u) ** 3 * np.sin(v), (13 * np.cos(u) - 5 * np.cos(2 * u) - 2 * np.cos(3 * u)
                      - np.cos(4 * u)) * np.sin(v), 7 * np.cos(v)], 1)
    return [_fit(p) for p in (ball, cube, knot.reshape(-1, 3), torus, heart, np.concatenate(strands + rungs))]


def mountains(rows=1024, cols=128, seed=11):
    """Ridged noise that repeats without a seam, so the flight never ends."""
    rng, out = np.random.default_rng(seed), 0
    fy, fx = np.fft.fftfreq(rows, 1 / rows)[:, None] / 8, np.fft.rfftfreq(cols, 1 / cols)[None]
    for power, weight in ((1.7, 0.65), (1.25, 0.35)):
        spec = np.fft.rfft2(rng.normal(size=(rows, cols))) / np.maximum(np.hypot(fy, fx), 1.0) ** power
        spec[0, 0] = 0
        g = np.fft.irfft2(spec, (rows, cols))
        out = out + weight * (1 - np.clip(np.abs(g) / (2 * g.std()), 0, 1))
    return out


class Classics:
    def __init__(self, world, rows, cols):
        self.w, self.V, self.U = world, rows, cols
        self.n = n = rows * cols
        assert RINGS * AROUND == n
        self.dots = Dots(n)
        rng = np.random.default_rng(5)
        self.seed = rng.random(n)
        away = rng.normal(size=(n, 3))
        self.fly = away / np.linalg.norm(away, axis=1)[:, None]
        self.weight = np.zeros((len(DOTTED), n))
        self.weight_from = self.weight.copy()
        self.travel, self.flown = 0.0, 0.0
        self.ring, self.at = (v.ravel() for v in np.meshgrid(np.arange(RINGS), np.arange(AROUND), indexing="ij"))
        self.fold = np.abs(((self.at + 0.5) / AROUND * 4) % 2 - 1)  # bass and treble twice round the ring
        self.stars_at = rng.uniform((-1, 0.02, 0), (1, 1, 1), (n, 3))
        self.shapes, self.shape, self.since = shapes(), 0, 0.0
        self.ball_from, self.ball_to = self.shapes[0], self.shapes[0]
        self.noise = mountains(cols=cols)
        self.text = np.zeros((TEXT_H, TEXT_W), np.float32)
        self.scroll = 0.0
        self.ground = None
        self.roll = 0.0

    # ------------------------------------------------------------- frame
    def go(self):
        self.weight_from = self.weight.copy()
        if self.w.mode == SCROLLER:
            self.scroll = TEXT_W * 0.45  # the line starts again, and is on its way in

    def _tint(self, x, least=0.20):
        """The gradient with its dark blues and purples lifted: small dots and thin lines need the light."""
        c = self.w.ramp(x)
        bright = c @ np.array([0.2126, 0.7152, 0.0722])
        return c + (np.clip(least - bright, 0, None)[..., None]) * (0.45 + 0.55 * c)

    def write(self, bitmap):
        """The scroller's text as H x W coverage, 0..255; it enters from the right."""
        img = np.asarray(bitmap, np.float32) / 255
        out = np.zeros((TEXT_H, max(1, img.shape[1]) + TEXT_W), np.float32)
        rows = min(TEXT_H, img.shape[0])
        out[:rows, TEXT_W:] = img[:rows]
        self.text, self.scroll = out, 0.0

    def step(self, t, dt, feed):
        """Move along; before the world lays out its boxes, which stand on what is computed here."""
        w = self.w
        lay = smooth(w.p * 1.6 - self.seed * 0.6)
        self.weight = self.weight_from * (1 - lay)
        if w.mode in DOTTED:
            self.weight[DOTTED.index(w.mode)] += lay
        self.on = {m: self.weight[k] for k, m in enumerate(DOTTED) if self.weight[k].any()}
        if TUNNEL in self.on:
            self.travel += dt * (3.6 + 7.0 * feed["bass"] + 5.0 * w.kick * w.bling)
        if LANDSCAPE in self.on:
            self.flown += dt * (2.6 + 2.6 * feed["bass"]) / ROW
            self._terrain(t, feed)
        self.roll = float(w.wall[TUNNEL]) * 0.35 * math.sin(t * 0.37) - float(w.wall[LANDSCAPE]) * self.bank()
        self.scroll += dt * 34
        self.since += dt
        if BALLS in self.on and (self.since > HOLD_S + 3 or (self.since > HOLD_S and w.kick > 0.9)):
            self.ball_from, self.since = self.ball_to, 0.0
            self.shape = (self.shape + 1) % len(self.shapes)
            self.ball_to = self.shapes[self.shape]

    def draw(self, t, feed):
        total = self.weight.sum(0)
        w = self.w.wall
        self.dots.show(bool(self.on), bool(w[BALLS] + w[SCROLLER] + w[HALO] + w[CLUB] > 0.01))
        if not self.on:
            return
        make = {TUNNEL: self._tunnel, LANDSCAPE: self._flight, BALLS: self._balls, SCROLLER: self._scroller,
                **self.w.chill.makers(), **self.w.concert.makers()}
        pos, size, rgb = 0.0, 0.0, 0.0
        for m, k in self.on.items():
            p, s, c = make[m](t, feed)
            pos, size, rgb = pos + p * k[:, None], size + s * k, rgb + c * k[:, None]
        share = np.maximum(total, 1e-4)[:, None]
        pos = pos / share
        stir = 4 * self.w.p * (1 - self.w.p)  # on the way from one shape to the next they scatter
        pos = pos + self.fly * ((1 - total) * 1.6 + stir * 0.35)[:, None]
        self.dots.put(pos, size * smooth(total), rgb / share)

    # ------------------------------------------------------------- tunnel
    def _path(self, s):
        return np.stack([1.7 * np.sin(s * 0.125) + 1.0 * np.sin(s * 0.071 + 1), 1.0 * np.sin(s * 0.105 + 2)
                         + 0.6 * np.sin(s * 0.19)], -1)

    def _bore(self, depth):
        """The tunnel's axis ``depth`` ahead of the camera; it bends, but starts where the camera is."""
        s0 = self.travel
        here, slope = self._path(np.float64(s0)), self._path(np.float64(s0 + 1)) - self._path(np.float64(s0))
        off = self._path(s0 + depth) - here - 0.75 * slope * depth[..., None]
        front = float(self.w.cam.local.position[2]) - 0.2
        return np.stack([off[..., 0], LIFT + off[..., 1], front - depth], -1)

    def _pulse(self, t, depth):
        """Each beat sends a light down the tunnel."""
        out = 0.0
        for born, power in self.w.waves:
            q = t - born
            out = out + power * math.exp(-q * 1.4) * np.exp(-((depth - q * 24) / (0.8 + q)) ** 2)
        return out

    def _tunnel(self, t, feed):
        w, B, hist = self.w, self.w.bling, feed["history"]
        n, part = divmod(self.travel / STEP, 1)
        depth = (self.ring + 1 - part) * STEP
        world_ring = self.ring + int(n)
        lv = hist[np.minimum(self.ring, len(hist) - 1), (self.fold * (hist.shape[1] - 1) * 0.85).astype(int)]
        a = (self.at + 0.5 * (world_ring % 2)) / AROUND * 2 * PI + 0.35 * np.sin(world_ring * 0.06) + t * 0.10
        r = 2.05 - 0.85 * lv ** 1.4 * np.clip(depth / 3, 0, 1) + 0.10 * np.sin(world_ring * 0.35)
        pos = self._bore(depth) + np.stack([np.cos(a) * r, np.sin(a) * r, 0 * a], 1)
        fog = np.exp(-depth / 13) * np.clip((FAR - depth) / 6, 0, 1)
        spiral = ((self.at * 2 + world_ring) % 16 < 3)
        pulse = self._pulse(t, depth) * B
        light = (0.50 + 0.95 * spiral + (1.2 + 2.6 * B) * lv ** 1.6 + 2.2 * pulse) * fog
        hue = 0.5 + 0.5 * np.sin(world_ring * 0.045 + self.fold * 1.8)
        return pos, 0.054 + 0.075 * lv + 0.03 * pulse + 0.012 * spiral, self._tint(hue) * light[:, None]

    def tunnel_gates(self, t):
        """Nine rings of light, standing in the tunnel, as frames for the world's boxes."""
        w = self.w
        gap = FAR / 9
        depth = (w.j * gap - self.travel) % FAR
        a = (w.i + 0.5) / 28 * 2 * PI + np.floor((w.j * gap - self.travel) / FAR) * 0.7
        out = np.stack([np.cos(a), np.sin(a), 0 * a], 1)
        side = np.stack([-np.sin(a), np.cos(a), 0 * a], 1)
        ez = np.tile(np.float64((0, 0, 1)), (len(a), 1))
        seen = np.clip((FAR - depth) / 8, 0, 1) * np.clip((depth - 1) / 4, 0, 1)
        return (self._bore(depth) + out * 2.25, side, -out, ez, 0.225 * seen, 0.022 * seen, 0.30 * seen, 0 * a)

    # ------------------------------------------------------------- landscape
    def _valley(self, n):
        return 0.24 * np.sin(n * 0.050) + 0.13 * np.sin(n * 0.021 + 1.3)

    def bank(self):
        n = self.flown
        return float(np.clip((self._valley(n + 9) - self._valley(n + 1)) * 1.5, -0.35, 0.35))

    def _terrain(self, t, feed):
        w, V, U, hist = self.w, self.V, self.U, feed["history"]
        half, _h, tall = w.shape()
        n, part = divmod(self.flown, 1)
        k = np.arange(V)[:, None]
        row, u = k + int(n), np.linspace(-1, 1, U)[None]
        ahead = (k - part) * ROW * (1 + k * 0.012)
        across = np.abs(u - (self._valley(row) - self._valley(self.flown + 3)))
        wall = smooth((across - 0.03) / 0.42)
        rock = self.noise[row % len(self.noise), np.arange(U)[None]]
        band = np.clip((np.abs(u) * 0.9 * hist.shape[1] * 0.75).astype(int), 0, hist.shape[1] - 1)
        lv = hist[np.minimum(k * 2, len(hist) - 1), band]
        beat = 1 + 0.16 * w.kick * w.bling
        y = 0.03 + wall * (0.10 + 6.2 * rock ** 2.4 * (0.55 + 0.45 * np.abs(u))) * beat * (0.85 + 0.25 * tall) + lv ** 1.4 * (0.05 + 0.75 * wall)
        front = float(w.cam.local.position[2]) - 0.6
        x = np.broadcast_to(u * (half * 2.0 + 2.6), y.shape)
        self.ground = np.stack([x, y, np.broadcast_to(front - ahead, y.shape)], 2)
        self.ground_lv, self.ground_rock = lv, rock
        self.ground_far = (np.exp(-k / V * 1.1) * np.clip((V - 1 - k + part) / 9, 0, 1))

    def landscape_sheet(self, t):
        """Lit faces, and a line of light along every row: vector mountains with real slopes."""
        w, B, p, lv, far = self.w, self.w.bling, self.ground, self.ground_lv, self.ground_far
        y = p[..., 1]
        dx, dz = np.gradient(y, axis=1) / max(1e-6, p[0, 1, 0] - p[0, 0, 0]), np.gradient(y, axis=0) / ROW
        size = np.sqrt(dx * dx + dz * dz + 1)
        sun = np.clip((-0.55 * dx + 0.45 + 0.70 * dz) / size, 0, 1)  # light from the cover, low over the horizon
        high = np.clip(y / 4.2, 0, 1)
        tint = self._tint(np.clip(0.08 + high * 0.75 + lv * 0.35, 0, 1))
        body = tint * ((0.004 + 0.34 * sun ** 2.2 * (0.25 + high) + 0.14 * lv ** 2) * far)[..., None] + w.ground * 0.5
        glow = (0.10 + 0.30 * sun * (0.3 + high) + (0.45 + 1.3 * B) * lv ** 1.6 + 0.9 * high ** 3 + 0.25 * w.kick * B * high) * far
        return p, body, p + [0, 0.012, 0], tint * glow[..., None]

    def _flight(self, t, feed):
        """A light on every other corner of the grid; most of it on the ridges."""
        lv, far, y = self.ground_lv, self.ground_far, self.ground[..., 1]
        pick = (np.arange(self.U)[None] + np.arange(self.V)[:, None] + int(self.flown)) % 2 == 0
        tint = self._tint(np.clip(0.35 + y / 3 + lv * 0.4, 0, 1))
        light = (0.50 + (1.0 + 2.6 * self.w.bling) * lv ** 1.5) * far
        size = (0.018 + 0.045 * lv) * pick
        return ((self.ground + [0, 0.02, 0]).reshape(-1, 3), np.broadcast_to(size, y.shape).ravel(),
                (tint * light[..., None]).reshape(-1, 3))

    def landscape_towers(self, t):
        """The boxes as a city on the slopes: each keeps its place on the ground while you fly past."""
        w, V, U = self.w, self.V, self.U
        k = np.arange(len(w.i))
        row = (k * 7 - int(self.flown)) % V
        far_side = np.where(k % 2, 1, -1)
        col = np.clip((U / 2 + far_side * (9 + (k * 37 % 41))).astype(int), 0, U - 1)
        ex, ey, ez = (np.tile(np.float64(v), (len(k), 1)) for v in ((1, 0, 0), (0, 1, 0), (0, 0, 1)))
        seen = np.clip((V - 1 - row) / 9, 0, 1) * np.clip((row - 3) / 5, 0, 1)
        return (self.ground[row, col], ex, ey, ez, 0.030 * seen, 0.030 * seen, (0.35 + (k % 5) * 0.18) * seen, 0.0 * k)

    # ------------------------------------------------------------- stars and balls
    def _stars(self, t, start):
        """Everything not needed in front flies past as a star field."""
        half = self.w.shape()[0]
        s = self.stars_at[start:]
        z = (s[:, 2] + t * 0.05 * (0.6 + self.seed[start:])) % 1
        pos = np.stack([s[:, 0] * (half * 3 + 4), s[:, 1] * 9, z * 20 - 15], 1)
        light = np.clip(z * 3, 0, 1) * np.clip((1 - z) * 8, 0, 1) * (0.5 + 1.2 * self.seed[start:] ** 4)
        keep = self.seed[start:] < 0.35
        return pos, (0.018 + 0.022 * self.seed[start:]) * keep, (0.35 + 0.65 * self.w.ramp(self.seed[start:])) * light[:, None]

    def _with_stars(self, t, front):
        back = self._stars(t, len(front[0]))
        return tuple(np.concatenate([a, b]) for a, b in zip(front, back))

    def _balls(self, t, feed):
        w, lv = self.w, feed["levels"]
        k = np.arange(SOLID) / SOLID
        move = smooth((self.since - 0.7 * self.seed[:SOLID]) / 0.9)[:, None]
        p = self.ball_from * (1 - move) + self.ball_to * move
        p = p + self.fly[:SOLID] * (np.sin(PI * move) * 0.35)
        loud = lv[(np.abs(k * 2 - 1) * (len(lv) - 1) * 0.8).astype(int)]
        p = p * (1.62 * (1 + 0.30 * loud + 0.10 * w.kick * w.bling))[:, None]
        for i, j, a in ((0, 2, t * 0.55), (1, 2, 0.45 * math.sin(t * 0.31)), (0, 1, 0.30 * math.sin(t * 0.23))):
            c, s = math.cos(a), math.sin(a)
            p[:, [i, j]] = np.stack([p[:, i] * c - p[:, j] * s, p[:, i] * s + p[:, j] * c], 1)
        p = p + [0, 2.55, 0]
        rgb = w.ramp(np.clip(0.06 + 0.9 * k, 0, 1)) * (0.62 + (0.5 + 1.1 * w.bling) * loud ** 1.5 + 0.25 * w.kick * w.bling)[:, None]
        return self._with_stars(t, (p, 0.135 + 0.10 * loud, rgb + 0.03))

    def ball_ring(self, t, feed):
        """Three rings of bars on the floor round the balls."""
        w = self.w
        a = (w.i + 0.5 * (w.tier % 2) + 28 * (w.j % 3) / 3 * 0) / 28 * 2 * PI + (w.j % 3) * 2 * PI / 84 + t * 0.15
        out = np.stack([np.cos(a), 0 * a, np.sin(a)], 1)
        side = np.stack([-np.sin(a), 0 * a, np.cos(a)], 1)
        ey = np.tile(np.float64((0, 1, 0)), (len(a), 1))
        one = np.ones(len(a))
        return (out * (1.95 + 0.42 * w.tier)[:, None] + [0, 0.02, 0], side, ey, out, 0.045 * one, 0.07 * one,
                1.05 - 0.25 * w.tier, 0 * one)

    # ------------------------------------------------------------- twister
    def twister(self, t, feed):
        """Three columns of 84 slabs. Each slab turns a little later than the one below: bass wrings them."""
        w, hist = self.w, feed["history"]
        n = np.arange(len(w.i))
        col, layer = n % 3, n // 3
        up = layer / 83
        half, _h, tall = w.shape()
        push = hist[np.minimum(layer, len(hist) - 1), 3]
        a = (t * 0.7 * np.array([-1, 1, -1])[col] + (up - 0.5) * (4.2 * np.sin(t * 0.45 + col * 1.1)
             + 1.6 * np.sin(t * 0.21)) + 1.1 * push)
        size = np.array([0.19, 0.33, 0.19])[col] * (1 + 0.25 * np.sin(up * 5 + t * 1.1 + col * 2)) + 0.24 * w.lv
        nil, one = 0 * up, np.ones(len(n))
        x = np.array([-1.0, 0.0, 1.0])[col] * (1.05 + 0.45 * (half - 2.35)) * 1.25
        sway = 0.22 * np.sin(up * 3.2 + t * 0.9 + col)
        ey = np.tile(np.float64((0, 1, 0)), (len(n), 1))
        right = np.stack([np.cos(a), nil, np.sin(a)], 1)
        high = 4.3 + 0.5 * tall
        return (np.stack([x + sway, 0.12 + up * high, np.array([-0.5, 0.35, -0.5])[col]], 1), right, ey,
                np.stack([-np.sin(a), nil, np.cos(a)], 1), size, size, one * (high / 84 * 0.50), nil)

    # ------------------------------------------------------------- scroller
    def _scroller(self, t, feed):
        """The song's name in balls, on two sine waves at once."""
        w, lv = self.w, feed["levels"]
        half, _h, tall = w.shape()
        pitch = min(2.5 * half / TEXT_W, 0.105)
        n, part = divmod(self.scroll, 1)
        r, c = (v.ravel() for v in np.meshgrid(np.arange(TEXT_H), np.arange(TEXT_W), indexing="ij"))
        ink = self.text[r, (c + int(n)) % self.text.shape[1]]
        x = (c - part - TEXT_W / 2) * pitch
        loud = lv[(c / TEXT_W * (len(lv) - 1) * 0.8).astype(int)]
        y = (2.35 + 0.1 * tall + (TEXT_H / 2 - r) * pitch * 1.1 + (0.34 + 0.2 * tall) * np.sin(x * 1.15 + t * 2.0)
             + 0.30 * loud + 0.08 * w.kick)
        z = 1.3 + 0.55 * np.cos(x * 0.9 + t * 1.35)
        copper = np.abs(((r / TEXT_H + t * 0.22) % 1) * 2 - 1)
        ends = np.clip(np.minimum(c, TEXT_W - 1 - c) / 8, 0, 1)
        rgb = (0.35 + 0.65 * w.ramp(copper)) * (1.05 + 1.4 * w.bling * loud + 0.8 * w.kick * w.bling)[:, None]
        return self._with_stars(t, (np.stack([x, y, z], 1), pitch * 1.35 * np.sqrt(ink) * (ink > 0.18) * ends, rgb))

    def copper(self, t):
        """Raster bars: nine rows of touching boxes, swinging behind the text in depth as well as height."""
        w = self.w
        half, _h, tall = w.shape()
        pitch = 3.0 * half / 28
        a = t * 1.25 + w.j * 0.42
        nil, one = np.zeros(len(w.i)), np.ones(len(w.i))
        x = (w.i - 13.5) * pitch
        swing = 0.03 * np.sin(x * 0.8 + t * 1.1 + w.j * 0.3)
        ex, ey, ez = (np.tile(np.float64(v), (len(x), 1)) for v in ((1, 0, 0), (0, 1, 0), (0, 0, 1)))
        y = 2.35 + 0.1 * tall + (1.25 + 0.45 * tall) * np.sin(a) + swing
        return (np.stack([x, y, -0.6 + 0.9 * np.cos(a)], 1), ex, ey, ez, one * pitch * 0.502, 0.09 * one, 0.17 * one,
                nil + 0.5)
