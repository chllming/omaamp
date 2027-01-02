"""Concerts: a house club, a hard rock stage, a stadium, a festival and a far planet, each with a crowd that hears the music.

``Show`` is what the crowd feels: it finds the beat and keeps counting through gaps, notices a quiet passage and the
moment the beat returns, and changes what people do every 32 beats. A ``Venue`` says where everything stands. The
boxes become video walls, amplifiers and lamps, and the dots become a mirror ball, the stands, fireworks or confetti,
so a concert still morphs into every other scene. The people and the light beams are in ``crowd``.
"""

from __future__ import annotations

import math
from collections import deque

import numpy as np
import pygfx as gfx

from . import crowd as c
from .shapes import BOX_I, BOX_N, BOX_P, basic, smooth, up_normals, zeros

CLUB, ROCK, STADIUM, FESTIVAL, ALIEN = range(15, 20)
CONCERT = (CLUB, ROCK, STADIUM, FESTIVAL, ALIEN)
PI = math.pi
PEOPLE, BEAMS = 3600, 1200
BAND = 8  # the first people in the list are on stage
SPARE = 90  # places for those who sit on shoulders, are carried, or are no people at all
NEAR = 170  # so many of the nearest people are drawn with more care
PHRASE = 32  # beats before the crowd and the lights do something else
SHOT_S = (9.0, 16.0)  # a camera stays at least this long, and changes on a beat before the other

# what people do:       bounce jump sway bang   up  fist clap phone
QUIET = np.array([0.15, 0.00, 1.0, 0.0, 0.15, 0.00, 0.0, 0.70])
WILD = np.array([1.00, 0.85, 0.2, 0.3, 0.80, 0.60, 0.0, 0.10])


class Show:
    def __init__(self):
        self.beats, self.period, self.slip = 0.0, 0.5, 0.0
        self.gaps = deque(maxlen=8)
        self.last = -9.0
        self.quiet = self.hype = self.drop = 0.0
        self.moves = np.zeros(8)
        self.fires = []  # when something last went off: (seconds, a number that differs each time)
        self.count = 0
        self.hit = False  # a beat was heard in this frame

    def step(self, t, dt, kicked, song, plan):
        self.hit = kicked
        if kicked:
            gap = t - self.last
            self.last = t
            if 0.25 < gap < 2.4:
                while gap < 0.4:
                    gap *= 2
                while gap >= 0.8:
                    gap /= 2
                self.gaps.append(gap)
                self.period += (float(np.median(self.gaps)) - self.period) * 0.4
            off = (self.beats + self.slip + 0.5) % 1 - 0.5
            self.slip -= 0.4 * off  # let in over a few frames: nobody jumps in mid-air
        ease = self.slip * min(1.0, dt * 8)
        self.slip -= ease
        before = self.beats
        self.beats += max(0.0, dt / self.period + ease)
        silent = t - self.last > 2.6
        if kicked and self.quiet > 0.55:
            self.hype, self.drop = 1.0, t  # the beat is back
        if song:
            self.hype = max(self.hype, 0.8)  # a new song gets a cheer
        self.quiet += ((1.0 if silent else 0.0) - self.quiet) * (1 - math.exp(-dt * (0.8 if silent else 2.5)))
        self.hype *= math.exp(-dt / 5.0)
        want = plan[int(self.beats // PHRASE) % len(plan)]
        want = want * (1 - self.quiet) + QUIET * self.quiet
        want = want + (np.maximum(want, WILD) - want) * smooth(self.hype * 1.6)
        self.moves += (want - self.moves) * (1 - math.exp(-dt * 2.2))
        bar = int(self.beats // 4) != int(before // 4)
        big = int(self.beats // (PHRASE // 2)) != int(before // (PHRASE // 2))
        if (big and self.quiet < 0.3) or (bar and self.hype > 0.35) or (song and self.hype > 0.5):
            self.fire(t)

    def fire(self, t):
        self.count += 1
        self.fires = [*self.fires[-7:], (t, self.count)]

    @property
    def clap(self):
        """1 when the hands meet, on the second and fourth beat."""
        return float(smooth(1 - abs(self.beats % 2 - 1) / 0.30))

    def pulse(self, every=1.0, sharp=5.0, shift=0.0):
        """1 on the beat, then falling."""
        return np.exp(-(((self.beats + shift) / every) % 1) * sharp)


# ------------------------------------------------------------- building
class Kit:
    """Things that stand still, collected into one mesh."""

    def __init__(self):
        self.p, self.n, self.c, self.i, self.at = [], [], [], [], 0

    def add(self, points, normals, index, color):
        self.p.append(points)
        self.n.append(normals)
        self.c.append(np.broadcast_to(np.float64(color), points.shape))
        self.i.append(np.asarray(index) + self.at)
        self.at += len(points)

    def box(self, at, size, color=(0.05, 0.05, 0.06)):
        """``at`` is the middle of its foot; ``size`` is width, height and depth."""
        w, h, d = size
        self.add(BOX_P * [w / 2, h, d / 2] + at, BOX_N, BOX_I, color)

    def tube(self, a, b, r0, r1=None, color=(0.25, 0.25, 0.28), sides=8):
        a, b, r1 = np.float64(a), np.float64(b), r0 if r1 is None else r1
        axis = (b - a) / np.linalg.norm(b - a)
        u = np.cross(axis, (0, 0, 1) if abs(axis[2]) < 0.8 else (0, 1, 0))
        u /= np.linalg.norm(u)
        v = np.cross(u, axis)
        q = np.arange(sides) / sides * 2 * PI
        out = np.cos(q)[:, None] * u + np.sin(q)[:, None] * v
        k, m = np.arange(sides), (np.arange(sides) + 1) % sides
        self.add(np.concatenate([a + out * r0, b + out * r1]), np.concatenate([out, out]),
                 np.concatenate([np.stack([k, m, k + sides], 1), np.stack([m, m + sides, k + sides], 1)]), color)
        for end, r, way in ((a, r0, -axis), (b, r1, axis)):
            if r > 1e-4:
                self.add(np.concatenate([end + out * r, end[None]]), np.tile(way, (sides + 1, 1)),
                         np.stack([k, m, 0 * k + sides], 1), color)

    def truss(self, a, b, r=0.09, color=(0.30, 0.30, 0.34)):
        """A lattice girder."""
        a, b = np.float64(a), np.float64(b)
        long = np.linalg.norm(b - a)
        axis = (b - a) / long
        u = np.cross(axis, (0, 0, 1) if abs(axis[2]) < 0.8 else (0, 1, 0))
        u /= np.linalg.norm(u)
        v = np.cross(u, axis)
        rails = [u * r + v * r, u * r - v * r, -u * r - v * r, -u * r + v * r]
        for off in rails:
            self.tube(a + off, b + off, 0.014, color=color, sides=4)
        steps = max(2, int(long / (r * 2.4)))
        for k in range(steps):
            p, q = a + axis * long * k / steps, a + axis * long * (k + 1) / steps
            for s in range(4):
                e, f = rails[s], rails[(s + 1) % 4]
                self.tube(p + (e if k % 2 else f), q + (f if k % 2 else e), 0.007, color=color, sides=3)

    def grid(self, points, color):
        """A surface through rows of points."""
        rows, cols = points.shape[:2]
        across, along = np.gradient(points, axis=1), np.gradient(points, axis=0)
        n = np.cross(along, across)
        n /= np.linalg.norm(n, axis=2)[..., None] + 1e-9
        n *= np.where(n[..., 1:2] < 0, -1, 1)
        q = (np.arange(rows - 1)[:, None] * cols + np.arange(cols - 1)[None]).ravel()
        self.add(points.reshape(-1, 3), n.reshape(-1, 3),
                 np.concatenate([np.stack([q, q + 1, q + cols], 1), np.stack([q + 1, q + cols + 1, q + cols], 1)]), color)

    def speakers(self, x, y, z, count, size, lean=0.0, color=(0.035, 0.035, 0.04)):
        """A column of cabinets, each with two cones."""
        w, h, d = size
        for k in range(count):
            at = (x, y + k * h * 1.03, z + lean * k * k)
            self.box(at, size, color)
            for cx, r in ((-0.22 * w, 0.36 * h), (0.24 * w, 0.28 * h)):
                f = np.float64((x + cx, at[1] + h / 2, at[2] + d / 2))
                self.tube(f, f + [0, 0, 0.012], min(r, 0.2 * w), color=(0.13, 0.13, 0.14), sides=12)
                self.tube(f + [0, 0, 0.012], f + [0, 0, 0.02], min(r, 0.2 * w) * 0.4, color=(0.35, 0.35, 0.38), sides=10)

    def drums(self, at, k=1.0):
        x, y, z = at
        red, steel, brass = (0.35, 0.03, 0.04), (0.55, 0.55, 0.6), (0.70, 0.48, 0.14)

        def put(a, b, r, color, sides=14):
            self.tube(np.float64(a) * k + (x, y, z), np.float64(b) * k + (x, y, z), r * k, color=color, sides=sides)

        put((0, 0.13, 0.20), (0, 0.13, 0.36), 0.13, red)
        put((0, 0.13, 0.36), (0, 0.13, 0.365), 0.115, (0.75, 0.75, 0.78))
        for tx, ty, tz, r in ((-0.09, 0.30, 0.20, 0.06), (0.09, 0.30, 0.20, 0.06), (-0.24, 0.12, 0.08, 0.08), (0.20, 0.20, 0.04, 0.07)):
            put((tx, ty, tz), (tx, ty + 0.08, tz - 0.01), r, red)
            put((tx, ty + 0.08, tz - 0.01), (tx, ty + 0.084, tz - 0.01), r * 0.95, (0.75, 0.75, 0.78))
        for tx, ty, tz, r in ((-0.30, 0.46, 0.22, 0.10), (0.30, 0.48, 0.22, 0.11), (0.38, 0.34, 0.02, 0.07), (-0.16, 0.55, 0.30, 0.08)):
            put((tx, ty, tz), (tx, ty + 0.006, tz - 0.004), r, brass)
            put((tx, 0, tz - 0.02), (tx, ty, tz), 0.006, steel, 4)

    def mesh(self, **look):
        mat = gfx.MeshStandardMaterial(color_mode="vertex", side="both", **{"metalness": 0.55, "roughness": 0.5, **look})
        n = len(rgb := np.concatenate(self.c))
        mesh = gfx.Mesh(gfx.Geometry(indices=np.concatenate(self.i).astype(np.uint32),
                                     positions=np.concatenate(self.p).astype(np.float32),
                                     normals=np.concatenate(self.n).astype(np.float32),
                                     colors=np.concatenate([rgb, np.ones((n, 1))], 1).astype(np.float32)), mat)
        mesh.visible = False
        return mesh


def bell():
    """A bell, turned on a lathe; its rim is at the bottom and it hangs from 0."""
    profile = np.array([(0.0, 0.0), (0.07, 0.0), (0.10, -0.03), (0.13, -0.12), (0.145, -0.24), (0.175, -0.36),
                        (0.235, -0.44), (0.25, -0.48), (0.22, -0.48), (0.15, -0.34)])
    a = np.linspace(0, 2 * PI, 29)
    kit = Kit()
    kit.grid(np.stack([profile[:, :1] * np.cos(a), np.broadcast_to(profile[:, 1:], (10, 29)), profile[:, :1] * np.sin(a)], 2),
             (0.55, 0.38, 0.13))
    kit.tube((0, 0.0, 0), (0, 0.07, 0), 0.03, color=(0.4, 0.3, 0.15))
    kit.tube((0, -0.10, 0), (0, -0.50, 0), 0.012, 0.035, color=(0.2, 0.2, 0.2))
    return kit.mesh(metalness=0.9, roughness=0.28)


def audience(rng, step, x, near, far, free=None):
    """People on a loose grid, the front rows closest together. Returns x and z."""
    xs, zs = np.arange(-x, x + 1e-6, step), near + (far - near) * np.linspace(0, 1, max(2, int((far - near) / step))) ** 1.06
    gx, gz = (v.ravel() for v in np.meshgrid(xs, zs))
    row = np.repeat(np.arange(len(zs)), len(xs))
    gx = gx + (row % 2) * step / 2 + rng.normal(0, step * 0.16, len(gx))
    gz = gz + rng.normal(0, step * 0.16, len(gx))
    keep = np.ones(len(gx), bool) if free is None else ~free(gx, gz)
    return gx[keep][:PEOPLE - BAND - SPARE], gz[keep][:PEOPLE - BAND - SPARE]


class Venue:
    """One concert. Everything is in scene units; the stage is at -z and the camera looks from +z."""

    plan = np.zeros((1, 8))
    tall = 0.4  # a person
    style = c.RAVERS  # how they dress and dance
    riders = 0  # people on shoulders
    lamp = 1.0  # how much light falls on them
    star = 1.32  # people on stage are larger than life
    mirror = False
    band = ()  # role, x, y, z, heading
    cover = (2.0, 0, 2.5, -6.0, 0, 0.0)  # size, centre, roundness, swing: as the world wants them
    screens = None  # where the cover shows again: x, y, z, size, turn

    def __init__(self, world, show):
        self.w, self.show = world, show
        self.rng = np.random.default_rng(40)
        n = len(world.i)
        self.one, self.nil = np.ones(n), np.zeros(n)
        self.ex, self.ey, self.ez = (np.tile(np.float64(v), (n, 1)) for v in ((1, 0, 0), (0, 1, 0), (0, 0, 1)))
        kit = Kit()
        self.build(kit)
        self.set = kit.mesh()
        x, z = self.floor()
        self.at, self.who = np.zeros((PEOPLE, 4)), np.zeros((PEOPLE, 4))
        k = slice(BAND, BAND + len(x))
        self.at[k] = np.stack([x, 0 * x, z, self.tall * self.rng.uniform(0.86, 1.10, len(x))], 1)
        self.who[k] = np.stack([self.rng.random(len(x)), 0 * x, PI + np.arctan2(x * 0.5, z + 7.5) + self.rng.normal(0, 0.12, len(x)), 0 * x + self.style], 1)
        self.at[BAND + len(x):, 2] = 8
        self.used = BAND + len(x)
        self.extras = []  # meshes that move
        self.people()
        self.place(0.0)

    def people(self):
        """After the floor has filled: some climb on others. A rider has the number of the one below and so moves along."""
        if self.riders:
            front = BAND + np.nonzero((self.at[BAND:self.used, 2] > -3.6) & (self.at[BAND:self.used, 2] < 3.5) & (np.abs(self.at[BAND:self.used, 0]) < 5.5))[0]
            below = self.rng.choice(front, self.riders, replace=False)
            at, who = self.at[below].copy(), self.who[below].copy()
            at[:, 1], at[:, 3], who[:, 1] = at[:, 3] * 0.80, at[:, 3] * 0.94, c.RIDER
            self.more(at, who)

    def more(self, at, who):
        """Put some more in the spare places; returns where they are."""
        k = slice(self.used, self.used + len(at))
        self.at[k], self.who[k] = at, who
        self.used += len(at)
        return k

    def place(self, t):
        for k, (role, x, y, z, turn) in enumerate(self.act(t)):
            self.at[k] = x, y, z, self.tall * self.star
            self.who[k] = 0.13 + k * 0.31 % 1, role, turn, self.style
        self.wander(t)

    def wander(self, t):
        """Those on the floor who do not stay in one place."""

    def bounce(self, balls, t, x, z, every=2.0, high=1.5):
        """Balls that the crowd keeps in the air: each goes from hand to hand, and lands on a beat."""
        n = np.arange(balls.stop - balls.start)
        hop, part = np.divmod(self.show.beats / every + n * 0.37, 1)

        def spot(k):
            return np.stack([np.sin(k * 2.1 + n * 1.7) * x, z + np.cos(k * 1.3 + n * 2.6) * 1.9], 1)

        flat = spot(hop) * (1 - part)[:, None] + spot(hop + 1) * part[:, None]
        self.at[balls, 0], self.at[balls, 2] = flat[:, 0], flat[:, 1]
        self.at[balls, 1] = self.tall * 1.12 + high * 4 * part * (1 - part) * (0.75 + 0.5 * ((n * 0.61) % 1))

    def act(self, t):
        return self.band

    def level(self, where):
        """How loud the note at 0..1 along the spectrum is."""
        lv = self.w.heard
        return lv[np.clip((np.asarray(where) * 52).astype(int), 0, len(lv) - 1)]

    def tint(self, x, least=0.16):
        return self.w.classics._tint(np.asarray(x, float), least)

    def grid(self, x, y, z, w, h, d, **axes):
        """Boxes that keep the size they are given, whatever the music does."""
        return (np.stack([x, y, z], 1), axes.get("right", self.ex), axes.get("up", self.ey), axes.get("front", self.ez),
                w * self.one, d * self.one, h * self.one, self.nil)

    def aims(self, n, spread, rate=0.25):
        """``n`` beams that move together, and do it differently in every phrase. Returns angles across and forward."""
        s, u = self.show, np.linspace(-1, 1, n)
        now, part = divmod(s.beats / PHRASE, 1)

        def pose(k):
            a = s.beats * PI * rate
            return ((u * spread + 0.35 * np.sin(a * 0.5), 0.35 + 0.25 * np.sin(a + 0 * u)),
                    (-u * spread * 0.9 * np.cos(a * 0.5), 0.45 + 0.20 * np.sin(a * 0.5 + np.abs(u) * 2)),
                    (0.55 * np.sin(a * 0.5 + np.arange(n) * PI), 0.30 + 0.35 * np.abs(u)),
                    (u * spread + 0.30 * np.sin(a * 0.5 + u * 3), 0.30 + 0.45 * np.sin(a * 0.5 + u * 2.5) ** 2))[int(k) % 4]

        m = float(smooth(part * PHRASE / 3))  # three beats to reach the new pose
        (x0, z0), (x1, z1) = pose(now - 1), pose(now)
        return x0 * (1 - m) + x1 * m, z0 * (1 - m) + z1 * m

    def bowl(self, count, x0, z0, rows, rise=0.26, step=0.36, low=0.9, middle=0.0):
        """Seats round the venue. Returns places, the way round (0..1, both sides alike), and the row (0..1)."""
        radius = np.arange(rows) * step
        long = 2 * PI * (x0 + z0) / 2 + 2 * PI * radius
        ends = np.round(np.concatenate([[0], np.cumsum(long)]) / long.sum() * count).astype(int)
        row = np.searchsorted(ends, np.arange(count), side="right") - 1
        a = (np.arange(count) - ends[row]) / (ends[row + 1] - ends[row]) * 2 * PI + row * 0.37
        r = radius[row]
        y = low + row * rise + (row >= rows // 2 + 1) * 0.55
        a = a + self.rng.uniform(-0.5, 0.5, count) * 2 * PI / (ends[row + 1] - ends[row])
        r, y = r + self.rng.uniform(-0.10, 0.10, count), y + self.rng.uniform(-0.04, 0.06, count)
        return (np.stack([np.sin(a) * (x0 + r), y + 0.10, middle + np.cos(a) * (z0 + r)], 1),
                np.abs(((a / PI) % 2) - 1), row / (rows - 1))

    def stands(self, kit, x0, z0, rows, rise=0.26, step=0.36, low=0.9, middle=0.0, sides=72):
        a = np.linspace(0, 2 * PI, sides + 1)
        rings = [(0.0, 0.0), (0.0, low - 0.05)]
        for k in range(rows):
            y = low + k * rise + (k >= rows // 2 + 1) * 0.55
            rings += [(k * step - step * 0.5, y), (k * step + step * 0.5, y)]
        rings.append((rows * step, rings[-1][1] + 1.2))
        r, y = (np.array(v)[:, None] for v in zip(*rings))
        kit.grid(np.stack([np.sin(a) * (x0 + r), np.broadcast_to(y, (len(r), sides + 1)), middle + np.cos(a) * (z0 + r)], 2),
                 (0.028, 0.028, 0.036))

    def fans(self, seats, way, row, seed, t):
        """People in the stands: dark, until their wristbands draw the spectrum or send rings round the stadium."""
        s, B = self.show, self.w.bling
        loud = self.level(way * 0.85)
        bars = smooth((loud * 1.15 - row) * 7) * (0.35 + row)
        rings = (0.5 + 0.5 * np.cos(s.beats * PI * 0.5 - row * 5 - way * 3)) ** 6
        sides = (0.5 + 0.5 * np.cos(s.beats * PI - way * 14)) ** 4 * (0.3 + 0.7 * loud)
        kinds = (bars, rings, sides)
        now, part = divmod(s.beats / PHRASE, 1)
        m = smooth(part * PHRASE / 4)
        glow = kinds[int(now - 1) % 3] * (1 - m) + kinds[int(now) % 3] * m
        glow = glow * (1 - 0.8 * s.quiet) * (0.25 + 1.1 * B)
        phones = (seed > 0.90 - 0.35 * s.quiet) * (0.7 + 0.3 * np.sin(t * 1.3 + seed * 300))
        flash = ((seed * 977 + np.floor(t * 9) * 0.377) % 1 < 0.0015 + 0.010 * s.hype) * 5.0 * B
        leap = np.abs(np.sin(s.beats * PI + seed * 0.5)) * 0.05 * (0.3 * s.moves[0] + s.moves[1])
        mexican = np.exp(-(((way - (s.beats / 16) % 1.6) / 0.07) ** 2)) * 0.10 * (1 - s.quiet)
        rgb = (0.030 + 0.075 * ((seed * 7) % 1) ** 2)[:, None] * np.float64((1.0, 0.85, 0.8))
        rgb = rgb + self.tint(0.15 + 0.8 * row) * (glow * (0.6 + 0.8 * seed))[:, None]
        rgb = rgb + np.float64((0.75, 0.85, 1.0)) * (0.55 * phones + flash + 1.2 * mexican)[:, None]
        pos = seats + np.stack([0 * seed, leap + mexican, 0 * seed], 1)
        return pos, 0.055 + 0.025 * ((seed * 53) % 1), rgb

    def confetti(self, rig, t, count, x, top, z):
        """Paper that falls after something went off."""
        age = t - (self.show.fires[-1][0] if self.show.fires else -99.0)
        if not 0 <= age < 10 or self.w.bling < 0.05:
            return
        seed, more = self.w.concert.seed[:count], self.w.concert.more[:count]
        up = min(age * 3, 1) ** 0.5
        y = top * (0.25 + 0.75 * more[:, 1] ** 0.5) * up - (0.30 + 0.25 * seed) * max(0.0, age - 0.4)
        pos = np.stack([(more[:, 0] * 2 - 1) * x * (0.4 + 0.6 * up) + 0.22 * np.sin(t * 1.9 + seed * 50), y,
                        z[0] + (z[1] - z[0]) * ((seed * 13) % 1) + 0.18 * np.cos(t * 1.7 + seed * 80)], 1)
        turn = np.sin(t * (4 + 5 * seed) + seed * 99)  # it flutters
        a = t * 2 * (seed - 0.5) + seed * 60
        half = np.stack([np.cos(a), np.sin(a) * 0.8, 0 * a], 1) * 0.026
        rgb = (0.2 + 0.8 * self.tint((seed * 31) % 1)) * ((0.25 + 0.75 * np.abs(turn)) * (y > 0.05) * min(1, (10 - age) / 2))[:, None]
        rig.add(pos - half, pos + half, 0.016 * np.abs(turn), 0.016 * np.abs(turn), rgb, c.PAPER)

    def blasts(self, t, places, high, width, hold=0.55):
        """Flames and jets: rows for the lights, one for each place, for the last few times they went off."""
        rows = []
        for born, k in self.show.fires[-2:]:
            q = t - born
            if 0 <= q < hold * 1.8:
                grow = float(smooth(q / 0.12) * (1 - smooth((q - hold) / (hold * 0.8))))
                for n, (x, y, z, dx, dz) in enumerate(places):
                    if (n + k) % 3 or len(places) <= 4:
                        h = high * grow * (0.85 + 0.3 * ((n * 0.37 + k * 0.61) % 1))
                        rows.append(((x, y, z), (x + dx * h, y + h, z + dz * h), width, width * 1.5, grow))
        return rows

    # each venue says these
    def build(self, kit): ...
    def floor(self): ...
    def boxes(self, t): ...
    def paint(self, t): ...
    def dots(self, t, seed, more): ...
    def lights(self, t, rig): ...
    def shots(self, W): ...
    def move(self, t, k): ...  # the extras, when this much of the venue is there


class Rig:
    """The lights of one frame."""

    def __init__(self):
        self.rows = []

    def add(self, a, b, wa, wb, rgb, kind):
        a, b, rgb = (np.atleast_2d(np.asarray(v, float)) for v in (a, b, rgb))
        n = max(len(a), len(b), len(rgb))
        wide = [np.broadcast_to(np.asarray(v, float).reshape(-1, 1), (n, 1)) for v in (wa, wb, kind)]
        self.rows.append(np.concatenate([np.broadcast_to(a, (n, 3)), wide[0], np.broadcast_to(b, (n, 3)), wide[1],
                                         np.broadcast_to(rgb, (n, 3)), wide[2]], 1))

    def glow(self, at, size, rgb, kind=c.GLOW):
        self.add(at, at, size, size, rgb, kind)

    def beams(self, at, across, ahead, long, width, rgb, kind=c.BEAM, down=True):
        """From ``at``, tilted by two angles away from straight down (or up)."""
        way = np.stack([np.sin(across), (-1 if down else 1) * np.cos(across) * np.cos(ahead), np.cos(across) * np.sin(ahead)], 1)
        self.add(at, np.asarray(at) + way * long, width * 0.12 if kind == c.BEAM else width, width, rgb, kind)
        return way


# ------------------------------------------------------------- the club
class Club(Venue):
    """House music: a low ceiling, a mirror ball, lasers in the haze, and the DJ in front of a wall of light."""

    tall, mirror, style = 0.66, True, c.RAVERS
    cover = (1.55, 0, 2.20, -5.0, 0, 0.0)
    #                 bounce jump sway bang up   fist clap phone
    plan = np.array([[1.0, 0.10, 0.3, 0.0, 0.10, 0.25, 0.0, 0.05], [1.0, 0.45, 0.2, 0.0, 0.45, 0.30, 0.0, 0.03],
                     [1.0, 0.10, 0.4, 0.0, 0.10, 0.15, 0.6, 0.03], [1.0, 0.25, 0.3, 0.0, 0.20, 0.65, 0.0, 0.06]])
    BALL = np.float64((0, 3.02, -2.0))

    def build(self, kit):
        dark = (0.030, 0.030, 0.036)
        kit.box((0, 0, -4.5), (3.6, 0.34, 1.7), dark)
        kit.box((0, 0.34, -4.02), (1.7, 0.46, 0.44), (0.02, 0.02, 0.024))
        kit.box((0, 0.80, -4.02), (1.8, 0.03, 0.52), (0.10, 0.10, 0.12))
        for x in (-0.58, 0.58):  # two decks and a mixer
            kit.box((x, 0.83, -4.02), (0.40, 0.03, 0.34), (0.06, 0.06, 0.07))
            kit.tube((x, 0.86, -4.02), (x, 0.875, -4.02), 0.14, color=(0.30, 0.30, 0.34), sides=20)
        kit.box((0, 0.83, -4.02), (0.34, 0.05, 0.34), (0.08, 0.08, 0.10))
        for s in (-1, 1):
            kit.speakers(s * 2.55, 0.0, -4.35, 2, (0.95, 0.52, 0.7))
            kit.speakers(s * 2.55, 1.10, -4.35, 2, (0.70, 0.42, 0.55))
            kit.truss((s * 4.4, 0, -4.6), (s * 4.4, 3.9, -4.6))
            kit.truss((s * 4.4, 3.8, -4.6), (s * 4.4, 3.8, 3.5))
        for z in (-3.1, -2.0, -0.9, 1.3):
            kit.truss((-4.4, 3.8, z), (4.4, 3.8, z))
        kit.tube((0, 3.8, -2.0), (0, 3.25, -2.0), 0.008)

    band = ((c.DJ, 0, 0.44, -4.42, 0.0),)

    def floor(self):
        return audience(self.rng, 0.36, 5.4, -3.15, 8.0)

    def boxes(self, t):
        w = self.w
        i, j, one = w.i, w.j, self.one
        n = np.arange(len(i))
        u = i / 27 * 2 - 1
        # a wall of 28 x 6 panels; then the front of the booth, the ceiling, and both side walls
        x, y, z = u * 3.45, 0.72 + j * 0.46, -5.25 - 0.25 * np.cos(u * 1.3) * 0 + 0.55 * np.abs(u) ** 2
        W, H, D = 0.118 * one, 0.42 * one, 0.02 * one
        up, front = self.ey.copy(), self.ez.copy()
        f, ceil, side = j == 6, j == 7, j == 8
        x[f], y[f], z[f] = u[f] * 0.80, 0.37, -3.78
        W[f], H[f], D[f] = 0.022, 0.04 + 0.36 * self.level(np.abs(u[f]) * 0.9), 0.012
        x[ceil], y[ceil], z[ceil] = np.round(u[ceil] * 3.5) * 1.1, 3.66, -3.9 + (n[ceil] % 4) * 1.9
        up[ceil], front[ceil] = (0, 0, 1), (0, 1, 0)
        W[ceil], H[ceil], D[ceil] = 0.022, 1.45, 0.022
        k = n[side] % 14
        x[side], y[side], z[side] = np.where(n[side] % 28 < 14, -1, 1) * 4.55, 0.5, -4.0 + k * 0.62
        W[side], H[side], D[side] = 0.02, 2.7, 0.02
        return self.grid(x, y, z, W, H, D, up=up, front=front)

    def paint(self, t):
        w, s, B = self.w, self.show, self.w.bling
        i, j = w.i, w.j
        u = np.abs(i / 27 * 2 - 1)
        now = int(s.beats // PHRASE)
        loud = self.level(u * 0.9)
        bars = smooth((loud * 6.6 - j) * 1.5)
        rings = (0.5 + 0.5 * np.cos(np.hypot(i - 13.5, (j - 2.5) * 1.9) * 0.75 - s.beats * PI)) ** 5
        check = ((i // 2 + j + int(s.beats)) % 2) * s.pulse(1, 3)
        part = smooth((s.beats / PHRASE % 1) * PHRASE / 2)
        kinds = (bars, rings, 0.7 * bars + 0.6 * check)
        wall = kinds[(now - 1) % 3] * (1 - part) + kinds[now % 3] * part
        hue = np.clip(0.10 + 0.75 * u + 0.12 * np.sin(s.beats * 0.2), 0, 1)
        k = 0.02 + (0.12 + 0.34 * B) * wall * (1 - 0.6 * s.quiet)
        f, ceil, side = j == 6, j == 7, j == 8
        run = np.arange(len(i))
        k[f] = 0.3 + 0.6 * loud[f]
        chase = (0.5 + 0.5 * np.cos(s.beats * PI - (run % 4) * 1.2 - u * 2)) ** 6
        k[ceil] = (0.05 + (0.25 + 1.2 * B) * chase[ceil])
        pour = (0.5 + 0.5 * np.cos(s.beats * PI * 0.5 - (run % 14) * 0.9)) ** 6
        k[side] = (0.05 + (0.20 + 1.0 * B) * pour[side])
        hue[ceil], hue[side] = (0.5 + 0.5 * np.sin(s.beats * 0.1 + u[ceil] * 2)), 0.15 + 0.7 * (run[side] % 14) / 14
        return np.full((len(i), 3), 0.02), self.tint(hue) * k[:, None]

    def dots(self, t, seed, more):
        """A mirror ball of 640 facets, and the specks it throws round the room."""
        w, s = self.w, self.show
        n, ball = len(seed), w.classics.shapes[0]
        a = t * 0.35
        turn = np.array([[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]])
        face = ball @ turn.T
        shine = np.clip(np.sin(face @ np.float64((7, 11, 5)) * 3 + s.beats), 0, 1) ** 8
        pos = np.full((n, 3), 2.0)
        size, rgb = np.zeros(n), np.zeros((n, 3))
        m = len(ball)
        pos[:m] = self.BALL + face * 0.25
        size[:m] = 0.031
        rgb[:m] = 0.20 + 0.30 * self.tint(0.5 + 0.5 * face[:, 0]) + (1.0 + 2.2 * w.bling) * shine[:, None]
        k = slice(m, m + 1500)
        way = np.stack([more[k, 0] * 2 - 1, more[k, 1] * 1.7 - 1, seed[k] * 2 - 1], 1)
        way = way / np.linalg.norm(way, axis=1)[:, None] @ turn.T
        with np.errstate(divide="ignore", invalid="ignore"):
            hit = np.stack([np.where(way[:, 0] > 0, 4.6, -4.6) / way[:, 0],
                            (np.where(way[:, 1] > 0, 3.85, 0.02) - self.BALL[1]) / way[:, 1],
                            (np.where(way[:, 2] > 0, 9.0, -5.0) - self.BALL[2]) / way[:, 2]]).min(0)
        pos[k] = self.BALL + way * hit[:, None]
        size[k] = (0.022 + 0.018 * seed[k]) * ~((pos[k][:, 2] < -4.9) & (np.abs(pos[k][:, 0]) < 1.0))  # not on the cover
        rgb[k] = (0.5 + 0.5 * self.tint(seed[k])) * (0.5 + 1.4 * w.bling * (0.35 + 0.65 * s.quiet + 0.4 * w.kick))
        return pos, size, rgb

    def lights(self, t, rig):
        w, s, B = self.w, self.show, self.w.bling
        on = 0.25 + 0.75 * B
        across, ahead = self.aims(10, 0.75)
        u = np.linspace(-1, 1, 10)
        at = np.stack([u * 3.9, 0 * u + 3.68, np.where(np.arange(10) % 2, -3.1, -0.9)], 1)
        beat = np.where(np.arange(10) % 2, s.pulse(2, 3), s.pulse(2, 3, 1))
        power = on * (0.10 + 0.55 * beat) * (1 - 0.6 * s.quiet)
        rig.beams(at, across, ahead - 0.15, 4.6, 0.42, self.tint(np.abs(u)) * power[:, None])
        rig.glow(at, 0.22, self.tint(np.abs(u)) * (power * 1.5)[:, None])
        # two fans of lasers over the heads; they open and close with the phrase
        open_ = 0.25 + 0.75 * (0.5 + 0.5 * math.sin(s.beats * PI / 8))
        k = np.linspace(-1, 1, 14)
        lit = B * (0.10 + 0.90 * smooth(s.moves[1] * 1.5 + s.hype)) * (0.45 + 0.55 * s.pulse(1, 2))
        for side in (-1, 1):
            a = -side * 0.25 + k * 0.85 * open_ + 0.25 * math.sin(s.beats * PI / 16 + side)
            tilt = 0.10 + 0.10 * math.sin(s.beats * PI / 8 + side) + 0.04 * np.abs(k)
            way = np.stack([np.sin(a), 0 * k - tilt, np.cos(a)], 1)
            start = np.float64((side * 2.55, 2.35, -4.0))
            rig.add(start, start + way * 13, 0.010, 0.022, self.tint(0.5 + 0.5 * side * 0 + 0.5 * np.abs(k)) * lit * 1.9, c.LASER)
            rig.glow(start, 0.35, self.tint(0.5) * lit * 0.8)
        # pin spots on the ball, and the needles of light it sends out
        for side in (-1, 1):
            rig.add((side * 3.9, 3.6, 1.2), self.BALL, 0.02, 0.24, np.float64((1, 1, 1)) * (0.10 + 0.20 * s.quiet) * on, c.BEAM)
        q = np.arange(18) * 2.39996 + t * 0.35
        lift = (np.arange(18) / 17 * 2 - 1) * 0.75 - 0.15
        way = np.stack([np.cos(q) * np.sqrt(1 - lift ** 2), lift, np.sin(q) * np.sqrt(1 - lift ** 2)], 1)
        rig.add(self.BALL + way * 0.26, self.BALL + way * 4.2, 0.012, 0.05, np.float64((0.9, 0.95, 1)) * (0.10 + 0.22 * s.quiet + 0.10 * w.kick) * on, c.BEAM)
        haze = self.tint(np.array([0.1, 0.5, 0.9, 0.3, 0.7]))
        rig.glow([(-2.8, 1.5, -3.6), (0, 1.9, -4.4), (2.8, 1.5, -3.6), (-1.6, 2.6, -1.5), (1.8, 2.5, -1.0)], 2.2,
                 haze * (0.05 + 0.10 * w.kick * B), c.SMOKE)
        if s.hype > 0.25:  # cold smoke when the beat comes back
            for a, b, wa, wb, g in self.blasts(t, [(x, 0.36, -3.55, 0.15 * np.sign(x), 0.25) for x in (-1.5, -1.1, 1.1, 1.5)], 2.6, 0.07, 0.9):
                rig.add(a, b, wa, wb * 3.5, np.float64((0.75, 0.8, 0.9)) * g * 0.55, c.JET)

    def shots(self, W):
        return [((0, 1.55, -4.0), 0.16, 0.10, W * 0.92, 1.95, 11.0), ((0, 1.45, -4.2), -0.42, 0.02, W * 0.52, 1.15, 7.0),
                ((0, 0.85, 1.0), PI + 0.28, 0.17, W * 1.0, 0.8, 5.2), ((0.0, 2.1, -2.5), 0.10, -0.06, W * 0.80, 1.6, 8.0),
                ((0, 1.1, -4.4), 0.70, 0.13, W * 0.36, 0.72, 3.6)]


# ------------------------------------------------------------- hard rock
class Rock(Venue):
    """A wall of amplifiers, a bell, flames and cannons, and a front row that bangs its heads."""

    tall, style, lamp = 0.46, c.ROCKERS, 1.7
    cover = (2.05, 0, 3.25, -6.45, 0, 0.0)
    plan = np.array([[0.7, 0.05, 0.1, 0.65, 0.05, 0.50, 0.0, 0.03], [0.5, 0.05, 0.1, 1.00, 0.05, 0.30, 0.0, 0.03],
                     [0.9, 0.55, 0.1, 0.20, 0.20, 0.85, 0.0, 0.03], [0.8, 0.05, 0.2, 0.15, 0.10, 0.20, 0.8, 0.04]])
    DECK = 0.62

    def build(self, kit):
        dark, y = (0.030, 0.030, 0.034), self.DECK
        kit.box((0, 0, -5.0), (9.4, y, 3.5), dark)
        kit.box((0, y, -5.55), (1.7, 0.30, 1.15), (0.05, 0.05, 0.055))
        kit.drums((0, y + 0.30, -5.50), 0.85)
        for s in (-1, 1):
            kit.truss((s * 4.9, 0, -3.5), (s * 4.9, 4.6, -3.5), 0.12)
            kit.truss((s * 4.9, 0, -6.6), (s * 4.9, 4.6, -6.6), 0.12)
            kit.truss((s * 4.9, 4.5, -6.6), (s * 4.9, 4.5, -3.5), 0.12)
            kit.speakers(s * 5.75, 1.3, -3.6, 8, (0.95, 0.30, 0.5), lean=-0.012)
            kit.speakers(s * 5.75, 0.0, -3.3, 2, (1.1, 0.5, 0.7))
            for k in range(3):  # cannons at the corners of the stage
                x = s * (3.35 + 0.42 * k)
                kit.tube((x, y + 0.10, -3.75), (x + s * 0.07, y + 0.36, -3.30), 0.085, 0.065, (0.20, 0.17, 0.13), 14)
                for e in (-0.10, 0.10):
                    kit.tube((x + e - 0.012, y + 0.10, -3.62), (x + e + 0.012, y + 0.10, -3.62), 0.10, color=(0.16, 0.10, 0.06), sides=12)
        for u in np.arange(28) / 27 * 2 - 1:  # four cones in the front of every cabinet
            x = math.copysign(0.98 + abs(u) * 3.45, u)
            for row in range(4):
                for dx, dy in ((-0.052, 0.085), (0.052, 0.085), (-0.052, 0.235), (0.052, 0.235)):
                    f = np.float64((x + dx, y + row * 0.345 + dy, -6.022))
                    kit.tube(f, f + [0, 0, 0.006], 0.045, color=(0.16, 0.16, 0.17), sides=10)
                    kit.tube(f + [0, 0, 0.006], f + [0, 0, 0.012], 0.016, color=(0.45, 0.45, 0.48), sides=8)
        for z in (-3.5, -5.0, -6.6):
            kit.truss((-4.9, 4.5, z), (4.9, 4.5, z), 0.12)
        for x in (-2.2, 0.0, 2.2):  # wedges for the singers
            kit.box((x, y, -3.45), (0.42, 0.13, 0.22), (0.02, 0.02, 0.02))
        self.stands(kit, 9.5, 9.5, 12, middle=0.5, low=0.8)

    def act(self, t):
        y, b = self.DECK, self.show.beats
        walk = math.sin(b * PI / 24)
        return ((c.SINGER, 0.55 * math.sin(b * PI / 32), y, -3.75, 0.2 * walk), (c.GUITAR, 1.55 + 0.75 * walk, y, -3.9 - 0.25 * abs(walk), 0.35 - 0.5 * walk),
                (c.GUITAR, -1.95, y, -4.35, 0.25), (c.GUITAR, 2.95, y, -4.75, -0.35), (c.DRUMS, 0.0, y + 0.30, -5.72, 0.0))

    PIT = np.float64((0.5, 0.2))  # in the middle of the floor they run in a circle

    def floor(self):
        return audience(self.rng, 0.235, 7.2, -2.95, 7.6)

    def people(self):
        self.extras = [bell()]
        k = np.arange(BAND, self.used)
        off = self.at[k][:, [0, 2]] - self.PIT
        r = np.hypot(*off.T)
        self.pit = k[r < 1.30]
        self.pit_r, self.pit_a = 0.52 + 0.74 * (r[r < 1.30] / 1.30) ** 1.5, np.arctan2(off[:, 1], off[:, 0])[r < 1.30]
        self.pit_tall = self.at[self.pit, 3].copy()
        n = np.arange(6)
        self.carried = self.more(np.stack([0 * n, 0 * n, 0 * n + 3.0, 0 * n + self.tall], 1),
                                 np.stack([self.rng.random(6), 0 * n + c.SURFER, 0 * n, 0 * n + self.style], 1))

    def wander(self, t):
        b, s = self.show.beats, self.show
        a = self.pit_a + b * 0.34 * (0.85 + 0.3 * (self.pit_r - 0.5))
        r = self.pit_r * (1 + 0.05 * np.sin(b * PI + self.pit_a * 3))
        self.at[self.pit, 0], self.at[self.pit, 2] = self.PIT[0] + np.cos(a) * r, self.PIT[1] + np.sin(a) * r
        self.who[self.pit, 2] = -a - 0.25  # the way they run
        n = np.arange(6)
        way = (b / 44 + n / 6 + 0.07 * np.sin(n * 5)) % 1  # from the back to the barrier, over the heads
        k = self.carried
        self.at[k, 0] = (n - 2.5) * 1.15 + 0.5 * np.sin(way * 5 + n * 2)
        self.at[k, 2] = 3.4 - 6.2 * way
        self.at[k, 1] = self.tall * (1.10 + 0.05 * np.sin(b * PI + n))
        self.at[k, 3] = self.tall * smooth(way * 9) * smooth((1 - way) * 9) * (1 - 0.7 * s.quiet)
        self.who[k, 2] = 0.5 * np.sin(way * 7 + n)

    def move(self, t, k):
        swing, down = self.toll(t)
        m = self.extras[0]
        m.local.position = (-2.95, 4.35 - 1.05 * down + 1.6 * (1 - k), -4.35)
        m.local.rotation = (0, 0, math.sin(swing / 2), math.cos(swing / 2))
        m.local.scale = 1.35

    def boxes(self, t):
        w = self.w
        i, j, one = w.i, w.j, self.one
        u, n = i / 27 * 2 - 1, np.arange(len(i))
        y0 = self.DECK
        # four rows of cabinets with their heads on top, then lamps on two girders, the edge of the stage, and two towers
        cab = np.where(u < 0, -1, 1) * (0.98 + np.abs(u) * 3.45)
        x, y, z = cab, y0 + np.minimum(j, 3) * 0.345, -6.15 + 0.0 * one
        W, H, D = 0.117 * one, 0.325 * one, 0.13 * one
        top = j == 4
        y[top], H[top], W[top], D[top] = y0 + 4 * 0.345, 0.12, 0.112, 0.10
        lamp = (j == 5) | (j == 6)
        x[lamp], y[lamp], z[lamp] = u[lamp] * 4.6, 4.26, np.where(j[lamp] == 5, -3.5, -5.0)
        W[lamp], H[lamp], D[lamp] = 0.065, 0.13, 0.065
        edge = j == 7
        x[edge], y[edge], z[edge], W[edge], H[edge], D[edge] = u[edge] * 4.55, y0 - 0.10, -3.23, 0.145, 0.055, 0.012
        post = j == 8
        k = n[post] % 14
        x[post], y[post], z[post] = np.where(n[post] % 28 < 14, -1, 1) * 4.9, 0.25 + k * 0.305, -3.36
        W[post], H[post], D[post] = 0.10, 0.20, 0.012
        return self.grid(x, y, z, W, H, D)

    def paint(self, t):
        w, s, B = self.w, self.show, self.w.bling
        i, j = w.i, w.j
        u, run = np.abs(i / 27 * 2 - 1), np.arange(len(i))
        loud = self.level(u * 0.9)
        k = (0.006 + (0.04 + 0.13 * B) * smooth((loud * 4.6 - j) * 1.4)) * np.ones(len(i))
        hue = np.clip(0.25 + j * 0.16 + 0.1 * u, 0, 1)
        body = np.full((len(i), 3), 0.045)
        white = np.zeros(len(i))
        top, lamp, edge, post = j == 4, (j == 5) | (j == 6), j == 7, j == 8
        body[top] = (0.45, 0.34, 0.16)
        white[top], k[top] = 0.5, 0.05 + 0.10 * w.kick
        k[lamp] = 0.10 + (0.2 + 0.8 * B) * np.where((run[lamp] + j[lamp]) % 2, s.pulse(2, 4), s.pulse(2, 4, 1)) + 1.5 * B * s.hype * w.kick
        hue[lamp], white[lamp] = np.where(run[lamp] % 4 < 2, 0.15, 0.85), 0.25
        k[edge], hue[edge] = 0.12 + (0.3 + 0.8 * B) * loud[edge], 0.5 + 0.5 * u[edge]
        k[post], hue[post] = 0.04 + (0.2 + 1.0 * B) * smooth((self.level(0.05) * 15 - run[post] % 14) * 1.2), (run[post] % 14) / 13
        rgb = self.tint(hue) * (1 - white)[:, None] + np.float64((1.0, 0.72, 0.42)) * white[:, None]
        return body, rgb * k[:, None]

    def dots(self, t, seed, more):
        """Sparks above the flames; everyone else sits in the stands."""
        n = 900
        if not hasattr(self, "seats"):
            self.seats = self.bowl(len(seed) - n, 9.5, 9.5, 12, middle=0.5, low=0.8)
        age = (seed[:n] * 3.1 + t * (0.20 + 0.25 * more[:n, 0])) % 1
        last = t - (self.show.fires[-1][0] if self.show.fires else -99)
        side = np.where(more[:n, 1] > 0.5, 1, -1)
        x = side * (1.1 + 3.0 * ((seed[:n] * 17) % 1)) + 0.35 * np.sin(age * 9 + seed[:n] * 40) * age
        pos = np.stack([x, self.DECK + age * (1.6 + 2.4 * more[:n, 0]), -3.4 - 0.5 * ((seed[:n] * 29) % 1) + 0.3 * age], 1)
        hot = (1 - age) ** 1.5 * (0.15 + 0.85 * math.exp(-max(0.0, last - 0.3) * 0.7)) * min(1.0, self.w.bling * 1.8)
        embers = pos, 0.017 * (hot > 0.03), np.float64((2.4, 0.85, 0.20)) * hot[:, None]
        rest = self.fans(*self.seats, seed[n:], t)
        return tuple(np.concatenate([a, b]) for a, b in zip(embers, rest))

    def toll(self, t):
        """How far the bell swings, and how low it hangs: it comes down for a new scene, a new song and a quiet passage."""
        s = self.show
        since = t - self.w.concert.began
        down = max(float(1 - smooth((since - 13) / 3)), float(smooth(s.quiet * 1.5 - 0.3)))
        return 0.42 * math.sin(s.beats * PI / 2) * down, down

    def lights(self, t, rig):
        w, s, B = self.w, self.show, self.w.bling
        on = 0.25 + 0.75 * B
        warm = np.float64((1.0, 0.66, 0.34))
        across, ahead = self.aims(14, 0.65, 0.25)
        u = np.linspace(-1, 1, 14)
        at = np.stack([u * 4.5, 0 * u + 4.28, 0 * u - 3.5], 1)
        beat = np.where(np.arange(14) % 2, s.pulse(2, 2.6), s.pulse(2, 2.6, 1))
        power = on * (0.07 + 0.42 * beat) * (1 - 0.5 * s.quiet)
        rgb = self.tint(np.where(np.arange(14) % 4 < 2, 0.12, 0.88))
        rig.beams(at, across, ahead + 0.1, 5.4, 0.46, rgb * power[:, None])
        rig.glow(at, 0.24, rgb * (power * 1.2)[:, None])
        # from behind the amplifiers, a fan that stands still and only breathes
        v = np.linspace(-1, 1, 12)
        rig.beams(np.stack([v * 3.9, 0 * v + 2.1, 0 * v - 6.5], 1), v * 0.75, 0 * v + 0.28, 6.5, 0.5,
                  (0.6 * self.tint(0.5 + 0.5 * np.abs(v)) + 0.4 * warm) * on * (0.10 + 0.35 * self.level(np.abs(v) * 0.8))[:, None], down=False)
        for x in (-3.3, -1.1, 1.1, 3.3):  # blinders
            rig.glow((x, 4.05, -3.4), 0.95, warm * (1.5 * B * smooth(s.hype * 1.6) + 0.35 * B) * w.kick)
        follow = self.at[:2, :3] + [0, 0.3, 0]
        rig.add([(-4.6, 4.4, 2.5), (4.6, 4.4, 2.5)], follow, 0.03, 0.34, np.float64((0.9, 0.9, 1.0)) * 0.22 * on, c.BEAM)
        if B > 0.1:
            for a, b, wa, wb, g in self.blasts(t, [(x, self.DECK, -3.45, 0, 0) for x in (-4.5, -2.75, -1.45, 1.45, 2.75, 4.5)], 2.5, 0.27):
                rig.add(a, b, wa, wb, np.float64((1, 1, 1)) * g * (0.5 + 0.7 * B), c.FLAME)
                rig.glow(np.float64(a) + [0, 0.8, 0], 1.9, np.float64((1.0, 0.42, 0.10)) * g * 0.30 * B)
            for born, k in s.fires[-1:]:  # every other time the cannons join in
                q = t - born
                if k % 2 == 0 and q < 3.5:
                    for side in (-1, 1):
                        for e in range(3):
                            p = np.float64((side * (3.35 + 0.42 * e) + side * 0.09, self.DECK + 0.42, -3.2))
                            bang = math.exp(-max(0.0, q - 0.09 * e) * 9) * (q > 0.09 * e)
                            rig.glow(p, 1.2, np.float64((1.0, 0.75, 0.4)) * 4.0 * bang * B)
                            out = 1 - math.exp(-q * 1.8)
                            rig.glow(p + np.float64((side * 0.5, 0.7, 1.5)) * out, 0.25 + 1.1 * out, np.float64((0.5, 0.42, 0.38)) * 0.55 * math.exp(-q * 1.1), c.SMOKE)
        rig.glow([(-3, 1.4, -4.2), (0, 1.3, -4.6), (3, 1.4, -4.2), (0, 3.4, -5.2)], 2.4,
                 self.tint(np.array([0.1, 0.5, 0.9, 0.3])) * (0.05 + 0.10 * w.kick * B), c.SMOKE)

    def shots(self, W):
        return [((0, 1.80, -4.6), 0.14, 0.12, W * 1.05, 2.45, 13.0), ((0.3, 1.25, -4.2), -0.50, 0.04, W * 0.60, 1.3, 7.5),
                ((0.3, 0.95, 1.5), PI + 0.20, 0.13, W * 1.3, 1.6, 6.5), ((0.6, 1.2, -4.0), 0.50, 0.06, W * 0.34, 0.75, 4.2),
                ((0, 1.5, -4.0), 0.0, 0.27, W * 1.10, 2.3, 13.0)]


# ------------------------------------------------------------- the stadium
class Stadium(Venue):
    """Everyone claps on two and four. The stands light up with the spectrum, and a long runway reaches into the crowd."""

    tall, style, riders = 0.34, c.FANS, 26
    cover = (2.55, 0, 2.05, -7.25, 0, 0.0)
    screens = ((-3.75, 1.95, -6.9, 1.75, 0.22), (3.75, 1.95, -6.9, 1.75, -0.22))
    plan = np.array([[0.7, 0.05, 0.2, 0.0, 0.05, 0.05, 1.00, 0.04], [0.4, 0.05, 1.0, 0.0, 0.85, 0.10, 0.0, 0.05],
                     [0.9, 0.60, 0.2, 0.0, 0.50, 0.50, 0.0, 0.05], [0.3, 0.00, 1.0, 0.0, 0.25, 0.05, 0.0, 0.60]])
    DECK, PIER = 0.50, -1.35  # where the runway ends

    def build(self, kit):
        dark, y = (0.030, 0.030, 0.036), self.DECK
        kit.box((0, 0, -6.1), (10.2, y, 3.0), dark)
        kit.box((0, 0, (self.PIER - 4.6) / 2), (0.80, y - 0.004, 4.6 + self.PIER), dark)
        kit.tube((0, 0, self.PIER), (0, y, self.PIER), 0.78, color=dark, sides=28)
        kit.box((0, y, -6.45), (1.4, 0.24, 1.0), (0.05, 0.05, 0.055))
        kit.drums((0, y + 0.24, -6.45), 0.66)
        # a grand piano, lid up
        kit.box((-1.75, y + 0.16, -5.35), (0.62, 0.10, 0.50), (0.012, 0.012, 0.014))
        kit.box((-1.40, y + 0.16, -5.35), (0.14, 0.09, 0.50), (0.75, 0.75, 0.72))
        for x, z in ((-2.0, -5.35), (-1.5, -5.15), (-1.5, -5.55)):
            kit.tube((x, y, z), (x, y + 0.16, z), 0.018, color=(0.02, 0.02, 0.02))
        kit.grid(np.float64([[(-2.06, y + 0.27, -5.60), (-1.50, y + 0.27, -5.60)], [(-2.06, y + 0.62, -5.78), (-1.50, y + 0.62, -5.78)]]), (0.03, 0.03, 0.035))
        for s in (-1, 1):
            kit.truss((s * 5.3, 0, -5.0), (s * 5.3, 4.9, -5.0), 0.13)
            kit.truss((s * 5.3, 0, -7.4), (s * 5.3, 4.9, -7.4), 0.13)
            kit.speakers(s * 6.05, 1.5, -5.0, 9, (0.95, 0.28, 0.5), lean=-0.011)
        for z in (-5.0, -7.4):
            kit.truss((-5.3, 4.85, z), (5.3, 4.85, z), 0.13)
        self.stands(kit, 9.6, 11.0, 17, middle=0.5)
        a = np.linspace(0, 2 * PI, 49)
        for b, e in zip(a, a[1:]):  # the rim of the roof
            kit.tube((math.sin(b) * 15.4, 7.6, 0.5 + math.cos(b) * 16.8), (math.sin(e) * 15.4, 7.6, 0.5 + math.cos(e) * 16.8), 0.08, sides=5)

    def act(self, t):
        y, b = self.DECK, self.show.beats
        walk = float(smooth(0.5 + 0.9 * math.sin(b * PI / 40)))  # out to the end of the runway, and back
        return ((c.SINGER, 0.12 * math.sin(b * PI / 12), y, -4.9 + walk * (self.PIER + 4.9), 0.5 * math.sin(b * PI / 16)),
                (c.GUITAR, 1.55 + 0.3 * math.sin(b * PI / 20), y, -5.1, -0.1), (c.GUITAR, 2.9, y, -5.7, -0.3), (c.DRUMS, 0.0, y + 0.24, -6.62, 0.0))

    def floor(self):
        return audience(self.rng, 0.185, 8.4, -4.35, 7.4, lambda x, z: ((np.abs(x) < 0.52) & (z < self.PIER)) | (np.hypot(x, z - self.PIER) < 0.92))

    def boxes(self, t):
        w, s = self.w, self.show
        i, j, one = w.i, w.j, self.one
        u, n = i / 27 * 2 - 1, np.arange(len(i))
        # seven banks of lamps hang over the stage and tilt in a slow wave; the rest edge the stage and the runway
        tilt = 0.75 + 0.22 * np.sin(s.beats * PI / 8 + j * 0.7)
        x, y, z = u * 4.95, 3.75 + j * 0.155, -5.3 - j * 0.05 + 0.20 * np.cos(u * PI / 2)
        up = np.stack([self.nil, np.cos(tilt), np.sin(tilt)], 1)
        front = np.stack([self.nil, -np.sin(tilt), np.cos(tilt)], 1)
        W, H, D = 0.125 * one, 0.105 * one, 0.035 * one
        edge, pier = j == 7, j == 8
        for m in (edge, pier):
            up[m], front[m] = (0, 1, 0), (0, 0, 1)
        x[edge], y[edge], z[edge], W[edge], H[edge], D[edge] = u[edge] * 4.9, self.DECK - 0.10, -4.58, 0.155, 0.055, 0.012
        k = n[pier] % 28
        side = np.where(k < 14, -1, 1)
        x[pier], y[pier], z[pier] = side * 0.415, self.DECK - 0.08, -4.35 + (k % 14) * 0.19
        W[pier], H[pier], D[pier] = 0.012, 0.045, 0.080
        return self.grid(x, y, z, W, H, D, up=up, front=front)

    def paint(self, t):
        w, s, B = self.w, self.show, self.w.bling
        i, j = w.i, w.j
        u, run = np.abs(i / 27 * 2 - 1), np.arange(len(i))
        loud = self.level(u * 0.9)
        now, part = int(s.beats // PHRASE), smooth((s.beats / PHRASE % 1) * PHRASE / 2)
        colour = ((i // 4 + j) % 3) / 2.2
        blocks = np.where((i // 4 + j + int(s.beats)) % 2, 1.0, 0.25) * (0.45 + 0.55 * s.pulse(1, 2.5))
        sweep = (0.5 + 0.5 * np.cos(u * 6 + j * 0.5 - s.beats * PI * 0.5)) ** 3
        bars = smooth((loud * 7.5 - (6 - j)) * 1.4)
        kinds = (blocks, sweep, bars)
        k = (kinds[(now - 1) % 3] * (1 - part) + kinds[now % 3] * part) * (0.15 + 0.75 * B) * (1 - 0.65 * s.quiet) + 0.02
        hue = np.clip(0.08 + colour * 0.9, 0, 1)
        edge, pier = j == 7, j == 8
        k[edge], hue[edge] = 0.15 + (0.3 + 0.8 * B) * loud[edge], u[edge]
        k[pier] = 0.10 + (0.3 + 1.0 * B) * (0.5 + 0.5 * np.cos(s.beats * PI - (run[pier] % 14) * 0.6)) ** 4
        hue[pier] = (run[pier] % 14) / 13
        return np.full((len(i), 3), 0.04), self.tint(hue) * k[:, None]

    def dots(self, t, seed, more):
        if not hasattr(self, "seats"):
            self.seats = self.bowl(len(seed), 9.6, 11.0, 17, middle=0.5)
        return self.fans(*self.seats, seed, t)

    def lights(self, t, rig):
        w, s, B = self.w, self.show, self.w.bling
        on = 0.25 + 0.75 * B
        across, ahead = self.aims(22, 0.80, 0.125)
        u = np.linspace(-1, 1, 22)
        at = np.stack([u * 5.1, 0 * u + 4.72, 0 * u - 5.0], 1)
        power = on * (0.10 + 0.30 * s.pulse(1, 2) + 0.25 * self.level(np.abs(u) * 0.8)) * (1 - 0.45 * s.quiet)
        rig.beams(at, across, ahead + 0.45, 8.5, 0.60, self.tint(np.abs(u)) * power[:, None] * 0.75)
        rig.glow(at, 0.26, self.tint(np.abs(u)) * power[:, None])
        # floodlights round the roof, and four follow spots that stay with the singer
        a = np.arange(36) / 36 * 2 * PI
        rim = np.stack([np.sin(a) * 15.2, 0 * a + 7.55, 0.5 + np.cos(a) * 16.6], 1)
        chase = (0.5 + 0.5 * np.cos(s.beats * PI * 0.25 - a * 2)) ** 4
        rig.glow(rim, 0.75, (0.5 + 0.5 * self.tint(0.5 + 0.5 * np.sin(a))) * (0.18 + 0.9 * B * chase)[:, None])
        up = np.arange(0, 36, 3)
        rig.add(rim[up], rim[up] * [0.25, 1, 0.25] + [0, 5.5, 0], 0.08, 1.0, self.tint(0.5 + 0.5 * np.sin(a[up])) * 0.16 * on * (0.3 + chase[up])[:, None], c.BEAM)
        singer = self.at[0, :3] + [0, 0.2, 0]
        corners = np.float64([(-9, 6.6, 8), (9, 6.6, 8), (-12, 6.8, -2), (12, 6.8, -2)])
        rig.add(corners, singer, 0.05, 0.30, np.float64((0.95, 0.95, 1.0)) * (0.13 + 0.22 * s.quiet) * on, c.BEAM)
        if B > 0.1 and s.hype > 0.2:
            for a_, b_, wa, wb, g in self.blasts(t, [(x, self.DECK, -4.75, 0, 0.1) for x in (-4.4, -3.1, 3.1, 4.4)], 2.2, 0.22):
                rig.add(a_, b_, wa, wb, np.float64((1, 1, 1)) * g * (0.4 + 0.6 * B), c.FLAME)
        if s.hype > 0.12:
            self.confetti(rig, t, 800, 6.5, 4.6, (-5.0, 4.0))
        rig.glow([(-3, 1.6, -5.6), (0, 1.5, -5.9), (3, 1.6, -5.6), (0, 4.0, -4.0)], 2.6,
                 self.tint(np.array([0.1, 0.5, 0.9, 0.3])) * (0.05 + 0.08 * w.kick * B), c.SMOKE)

    def shots(self, W):
        return [((0, 2.05, -5.5), 0.16, 0.13, W * 1.15, 2.85, 14.0), ((0, 1.1, -3.0), -0.55, 0.10, W * 0.62, 1.25, 7.0),
                ((0, 1.45, 2.5), PI + 0.13, 0.08, W * 1.5, 2.1, 7.4), ((0, 1.9, -3.0), 0.55, 0.28, W * 1.35, 2.9, 13.0),
                ((0, 1.3, -5.0), 0.05, 0.03, W * 0.80, 1.5, 9.0)]


# ------------------------------------------------------------- the festival
class Festival(Venue):
    """Outdoors at night: a sun of light bars behind the stage, flags, confetti and fireworks."""

    tall, style, riders = 0.37, c.CAMPERS, 64
    cover = (2.35, 0, 2.55, -6.75, 1, 0.0)
    plan = np.array([[1.0, 0.75, 0.2, 0.0, 0.50, 0.20, 0.0, 0.05], [0.8, 0.10, 0.5, 0.0, 0.20, 0.40, 0.0, 0.05],
                     [0.5, 0.05, 1.0, 0.0, 0.90, 0.00, 0.0, 0.10], [0.9, 0.20, 0.2, 0.0, 0.10, 0.10, 0.9, 0.03]])
    DECK, SUN = 0.55, np.float64((0, 2.55, -6.95))
    band = ((c.DJ, 0, 0.95, -5.55, 0.0), (c.SINGER, -1.9, 0.55, -4.7, 0.25), (c.SINGER, 1.9, 0.55, -4.7, -0.25))

    def build(self, kit):
        dark, y = (0.030, 0.030, 0.036), self.DECK
        kit.box((0, 0, -5.7), (9.6, y, 2.9), dark)
        kit.box((0, y, -5.45), (2.6, 0.40, 1.0), dark)
        kit.box((0, y + 0.40, -5.15), (1.5, 0.15, 0.30), (0.02, 0.02, 0.024))
        for x in (-0.45, 0.45):
            kit.tube((x, y + 0.55, -5.15), (x, y + 0.565, -5.15), 0.09, color=(0.3, 0.3, 0.34), sides=16)
        for s in (-1, 1):
            kit.truss((s * 5.0, 0, -5.6), (s * 5.0, 3.6, -5.6), 0.13)
            kit.speakers(s * 5.75, 1.0, -5.2, 9, (0.95, 0.28, 0.5), lean=-0.011)
            kit.truss((s * 4.5, 0, 1.8), (s * 4.5, 2.9, 1.8), 0.09)  # delay towers in the field
            kit.speakers(s * 4.5, 2.0, 1.95, 3, (0.5, 0.2, 0.3))
        a = np.linspace(-0.12, PI + 0.12, 25)
        for r in (3.55, 3.75):
            for b, e in zip(a, a[1:]):  # the arch round the sun
                kit.tube((math.cos(b) * r * 1.33, 1.55 + math.sin(b) * r, -6.9), (math.cos(e) * r * 1.33, 1.55 + math.sin(e) * r, -6.9), 0.022, sides=4)
        for x, z, h in self.poles():
            kit.tube((x, 0, z), (x, h, z), 0.010, color=(0.3, 0.3, 0.33), sides=5)

    def poles(self):
        k = np.arange(28)
        return np.stack([((k * 0.618) % 1 * 2 - 1) * 5.6, -3.4 + (k * 0.382 * 1.7) % 1 * 8.0, 0.98 + 0.42 * ((k * 0.77) % 1)], 1)

    def floor(self):
        return audience(self.rng, 0.20, 8.6, -4.0, 7.4)

    def people(self):
        super().people()
        n = np.arange(6)
        self.balls = self.more(np.stack([0 * n, 0 * n, 0 * n, 0.24 + 0.05 * (n % 3)], 1), np.stack([n / 6, 0 * n + c.BALL, 0 * n, 0 * n + self.style], 1))

    def wander(self, t):
        self.bounce(self.balls, t, 3.6, -0.4)

    def boxes(self, t):
        w, s = self.w, self.show
        i, j, one = w.i, w.j, self.one
        u, n = i / 27 * 2 - 1, np.arange(len(i))
        a = PI * (0.5 - u * 0.56) + 0.05 * math.sin(s.beats * PI / 16)
        r = 1.36 + j * 0.30
        up = np.stack([np.cos(a), np.sin(a), self.nil], 1)
        right = np.stack([np.sin(a), -np.cos(a), self.nil], 1)
        front = self.ez.copy()
        x, y, z = up[:, 0] * r * (1 + 0.05 * j) + self.SUN[0], up[:, 1] * r + self.SUN[1], self.SUN[2] + 0.06 * j
        W, H, D = 0.030 + 0.011 * j, 0.255 * one, 0.02 * one
        flag, edge = j == 7, j == 8
        px, pz, ph = self.poles().T
        sway = np.sin(t * 2.2 + px[i[flag]] * 2)
        x[flag], y[flag], z[flag] = px[i[flag]] + 0.15, ph[i[flag]] - 0.16, pz[i[flag]]
        right[flag] = np.stack([np.cos(0.45 * sway), 0.10 * sway, np.sin(0.45 * sway)], 1)
        up[flag], front[flag] = (0, 1, 0), np.stack([-np.sin(0.45 * sway), 0 * sway, np.cos(0.45 * sway)], 1)
        W[flag], H[flag], D[flag] = 0.145, 0.17, 0.004
        right[edge], up[edge] = (1, 0, 0), (0, 1, 0)
        x[edge], y[edge], z[edge], W[edge], H[edge], D[edge] = u[edge] * 4.65, self.DECK - 0.10, -4.23, 0.145, 0.055, 0.012
        return self.grid(x, y, z, W, H, D, right=right, up=up, front=front)

    def paint(self, t):
        w, s, B = self.w, self.show, self.w.bling
        i, j = w.i, w.j
        u = np.abs(i / 27 * 2 - 1)
        loud = self.level(u * 0.9)
        now, part = int(s.beats // PHRASE), smooth((s.beats / PHRASE % 1) * PHRASE / 2)
        rays = smooth((loud * 7.6 - j) * 1.5)
        rings = (0.5 + 0.5 * np.cos(j * 0.9 - s.beats * PI)) ** 4
        wheel = (0.5 + 0.5 * np.cos((i / 28 * 4 - s.beats / 4) * 2 * PI + j * 0.35)) ** 5
        kinds = (rays, rings, wheel)
        k = (kinds[(now - 1) % 3] * (1 - part) + kinds[now % 3] * part) * (0.15 + 0.65 * B) * (1 - 0.6 * s.quiet) + 0.04
        hue = np.clip(0.06 + j / 7 + 0.1 * np.sin(s.beats * 0.15), 0, 1)
        flag, edge = j == 7, j == 8
        k[flag], hue[flag] = 0.10, (i[flag] * 0.37) % 1
        k[edge], hue[edge] = 0.15 + (0.3 + 0.8 * B) * loud[edge], u[edge]
        rgb = self.tint(hue)
        body = np.where(flag[:, None], rgb * 0.8, 0.03)
        return body, rgb * k[:, None]

    def dots(self, t, seed, more):
        """Stars, then fireworks."""
        s, n = self.show, len(seed)
        a, b = 1700, n
        q = more[:a, 0] * 2 * PI
        high = 0.10 + 0.9 * more[:a, 1]
        sky = np.stack([np.sin(q) * 30, 1.0 + high * 19, -np.abs(np.cos(q)) * 30 - 3], 1)
        twinkle = (0.25 + 1.0 * seed[:a] ** 5) * (0.75 + 0.25 * np.sin(t * 1.1 + seed[:a] * 90))
        pos, size = [sky], [0.045 + 0.07 * seed[:a] ** 6]
        rgb = [(0.6 + 0.4 * self.tint(seed[:a])) * twinkle[:, None]]
        shell = np.arange(b - a) * 8 // (b - a)
        born, tag = np.full(8, -99.0), np.zeros(8)
        for m, (when, k) in enumerate(reversed(s.fires[-4:])):  # two shells for each, one after the other
            born[m * 2:m * 2 + 2], tag[m * 2:m * 2 + 2] = (when, when + 0.45), (k, k + 0.5)
        age = (t - born)[shell]
        mid = np.stack([(tag * 0.618 % 1 * 2 - 1) * 7.5, 5.6 + (tag * 0.37 % 1) * 2.6, -11 - (tag * 0.73 % 1) * 3], 1)[shell]
        way = self.w.classics.fly[a:b]
        up = np.clip(age / 0.45, 0, 1)
        out = np.clip(age - 0.45, 0, 6)
        spread = (1.0 + 1.3 * (tag[shell] * 0.53 % 1)) * (1 - np.exp(-2.4 * out)) * (0.86 + 0.14 * seed[a:b])
        p = mid * np.stack([0 * up + 1, 0.15 + 0.85 * up, 0 * up + 1], 1) + way * spread[:, None] * 1.5
        p[:, 1] -= 0.28 * out ** 2
        light = np.where(age < 0, 0, np.where(age < 0.45, 0.5 * (seed[a:b] < 0.03), np.exp(-1.25 * out) * 3.2)) * min(1.0, self.w.bling * 1.6)
        light = light * (0.55 + 0.45 * np.sin(t * 30 * (0.5 + seed[a:b]) + seed[a:b] * 90)) * (age < 5)
        pos.append(p)
        size.append(0.050 * (light > 0.02))
        rgb.append((0.25 + 0.75 * self.tint((tag[shell] * 0.41 + 0.25 * seed[a:b]) % 1)) * light[:, None])
        return np.concatenate(pos), np.concatenate(size), np.concatenate(rgb)

    def lights(self, t, rig):
        w, s, B = self.w, self.show, self.w.bling
        on = 0.25 + 0.75 * B
        across, ahead = self.aims(18, 0.85, 0.25)
        u = np.linspace(-1, 1, 18)
        arch = PI * (0.5 - u * 0.5)
        at = np.stack([np.cos(arch) * 4.85, 1.55 + np.sin(arch) * 3.65, 0 * u - 6.8], 1)
        beat = np.where(np.arange(18) % 2, s.pulse(2, 2.5), s.pulse(2, 2.5, 1))
        power = on * (0.08 + 0.42 * beat) * (1 - 0.5 * s.quiet)
        rig.beams(at, across + u * 0.3, 0.9 + ahead * 0.6, 9.0, 0.55, self.tint(np.abs(u)) * power[:, None] * 0.8)
        rig.glow(at, 0.26, self.tint(np.abs(u)) * power[:, None])
        v = np.linspace(-1, 1, 12)  # searchlights into the sky
        rig.beams(np.stack([v * 4.8, 0 * v + 0.6, 0 * v - 7.2], 1), v * 0.55 + 0.3 * np.sin(s.beats * PI / 16 + v * 2), 0 * v - 0.12, 11, 0.55,
                  self.tint(0.5 + 0.5 * v) * on * (0.10 + 0.22 * self.level(np.abs(v)))[:, None], down=False)
        lit = B * (0.10 + 0.90 * smooth(s.moves[1] * 1.3 + s.hype)) * (0.5 + 0.5 * s.pulse(1, 2))
        k = np.linspace(-1, 1, 16)
        for side in (-1, 1):
            a = -side * 0.35 + k * (0.35 + 0.35 * math.sin(s.beats * PI / 8))
            way = np.stack([np.sin(a), 0.06 + 0.10 * math.sin(s.beats * PI / 8 + side) + 0 * k, np.cos(a)], 1)
            rig.add((side * 4.6, 1.5, -5.3), np.float64((side * 4.6, 1.5, -5.3)) + way * 16, 0.010, 0.03, self.tint(0.5 + 0.5 * k) * lit * 1.5, c.LASER)
        if B > 0.1:
            places = [(x, self.DECK, -4.4, 0, 0.05) for x in (-4.2, -3.0, -1.1, 1.1, 3.0, 4.2)]
            cold = int(s.beats // PHRASE) % 2
            for a_, b_, wa, wb, g in self.blasts(t, places, 2.3, 0.07 if cold else 0.22, 0.8):
                if cold:
                    rig.add(a_, b_, wa, wb * 3.5, np.float64((0.75, 0.8, 0.9)) * g * 0.6, c.JET)
                else:
                    rig.add(a_, b_, wa, wb, np.float64((1, 1, 1)) * g * (0.4 + 0.7 * B), c.FLAME)
        self.confetti(rig, t, 950, 6.0, 4.6, (-4.5, 4.0))
        rig.glow([(-3, 1.3, -4.8), (0, 1.3, -5.0), (3, 1.3, -4.8)], 2.4,
                 self.tint(np.array([0.1, 0.5, 0.9])) * (0.05 + 0.10 * w.kick * B), c.SMOKE)

    def shots(self, W):
        return [((0, 2.0, -5.5), 0.16, 0.12, W * 1.10, 2.6, 14.0), ((0, 1.5, -5.0), -0.45, 0.02, W * 0.60, 1.3, 8.0),
                ((0, 1.2, 2.0), PI + 0.25, 0.20, W * 1.3, 1.4, 6.6), ((0, 3.2, -5.5), 0.10, -0.05, W * 1.25, 3.3, 13.0),
                ((0, 1.6, -3.5), 0.60, 0.25, W * 1.20, 2.4, 12.0)]


# ------------------------------------------------------------- a far planet
def saucer(env):
    """Turned on a lathe: a hull, a dome of glass, and a rim for the lamps."""
    a = np.linspace(0, 2 * PI, 41)

    def turned(profile, color):
        r, y = np.float64(profile).T[:, :, None]
        kit.grid(np.stack([r * np.cos(a), np.broadcast_to(y, (len(r), len(a))), r * np.sin(a)], 2), color)

    kit = Kit()
    turned([(0.0, -0.13), (0.22, -0.13), (0.30, -0.10), (0.62, -0.02), (0.70, 0.02), (0.62, 0.06), (0.34, 0.13), (0.26, 0.16)], (0.42, 0.44, 0.50))
    turned([(0.27, 0.15), (0.26, 0.22), (0.20, 0.30), (0.11, 0.35), (0.0, 0.37)], (0.10, 0.30, 0.34))
    mesh = kit.mesh(metalness=0.9, roughness=0.25)
    mesh.material.env_map = env
    return mesh


class Alien(Venue):
    """Another world: a gate of turning hoops, saucers for lamps, a ringed planet in the sky, and nobody from here."""

    tall, style, star, lamp = 0.50, c.TALL, 1.28, 0.75
    cover = (1.80, 0, 3.20, -6.7, 1, 0.0)
    plan = np.array([[1.0, 0.15, 0.6, 0.0, 0.25, 0.10, 0.0, 0.10], [0.8, 0.60, 0.3, 0.0, 0.40, 0.30, 0.0, 0.05],
                     [0.4, 0.05, 1.0, 0.1, 0.80, 0.00, 0.0, 0.45], [0.9, 0.20, 0.4, 0.3, 0.10, 0.50, 0.4, 0.10]])
    DECK, HUB = 0.46, np.float64((0, 3.20, -6.7))
    WORLD, MOON = np.float64((-15.0, 13.5, -40.0)), np.float64((15.5, 15.5, -42.0))
    KINDS = np.array([c.TALL, c.BLOB, c.SQUID, c.IMP])
    HEIGHT = np.array([1.16, 0.98, 1.06, 0.84])

    @staticmethod
    def ground(a, r):
        """How high the hills round the valley are; lower behind the stage, so that the sky shows."""
        ridge = (1.5 + 0.55 * np.sin(a * 3 + 1) + 0.45 * np.sin(a * 7 + 2) + 0.30 * np.sin(a * 13) + 0.22 * np.sin(a * 29 + r)
                 + 0.16 * np.sin(a * 17 - r * 1.9))
        return smooth((r - 8.6) / 6.5) * ridge * (1.15 + 0.85 * np.cos(a)) + 0.10 * np.sin(a * 23 + r * 2.3) * smooth((r - 8.6) / 2)

    def build(self, kit):
        y = self.DECK
        rock, dark = (0.075, 0.050, 0.110), (0.030, 0.026, 0.046)
        kit.tube((0, 0, -5.9), (0, y, -5.9), 3.7, 3.4, dark, 56)
        kit.tube((0, y, -5.75), (0, y + 0.22, -5.75), 1.05, 0.90, (0.06, 0.05, 0.09), 40)
        # a console that grew
        kit.tube((0, y + 0.22, -5.25), (0, y + 0.58, -5.20), 0.14, 0.30, (0.10, 0.07, 0.14), 14)
        kit.tube((0, y + 0.58, -5.20), (0, y + 0.62, -5.20), 0.52, 0.48, (0.12, 0.10, 0.18), 28)
        for x in (-0.28, 0.28):
            kit.tube((x, y + 0.62, -5.16), (x, y + 0.65, -5.16), 0.15, color=(0.30, 0.28, 0.38), sides=20)
        # drums that grew too
        for dx, dz, h, r in ((-0.26, 0.28, 0.26, 0.13), (0.06, 0.34, 0.20, 0.16), (0.34, 0.22, 0.34, 0.10), (-0.42, 0.04, 0.40, 0.09)):
            kit.tube((-2.35 + dx, y, -5.55 + dz), (-2.35 + dx, y + h, -5.55 + dz), 0.03, 0.05, (0.20, 0.16, 0.24))
            kit.tube((-2.35 + dx, y + h, -5.55 + dz), (-2.35 + dx, y + h + 0.06, -5.55 + dz), r, r * 0.55, (0.45, 0.14, 0.34), 16)
        # horns of rock lean over the stage and stand about the valley
        for x, z, high, lean, r in ((4.5, -5.3, 5.4, 2.6, 0.42), (5.9, -6.8, 4.2, 1.6, 0.36), (7.6, -3.0, 3.4, 1.0, 0.40), (8.3, 0.8, 2.7, 0.9, 0.34)):
            for side in (-1, 1):
                u = np.linspace(0, 1, 15)
                wob = 0.10 * np.sin(u * 9 + x + side)
                path = np.stack([side * (x - lean * u ** 2.2 + 0.5 * np.sin(u * PI) + wob), high * np.sin(u * 1.45), z + 0.9 * u ** 2 + wob], 1)
                for k in range(14):
                    kit.tube(path[k], path[k + 1], r * (1 - u[k]) ** 0.8 + 0.02, r * (1 - u[k + 1]) ** 0.8 + 0.015, np.float64(rock) * (1 + 0.5 * (k % 2)), 9)
        a, r = np.linspace(0, 2 * PI, 145), np.array([8.2, 8.8, 9.5, 10.3, 11.2, 12.2, 13.4, 14.8, 16.5, 19, 23])
        aa, rr = np.meshgrid(a, r)
        kit.grid(np.stack([np.sin(aa) * rr, self.ground(aa, rr) - 0.02, np.cos(aa) * rr], 2), (0.050, 0.032, 0.085))

    def people(self):
        k = slice(BAND, self.used)
        self.folk = self.rng.choice(4, self.used - BAND, p=(0.34, 0.20, 0.20, 0.26))
        self.who[k, 3] = self.KINDS[self.folk]
        self.at[k, 3] *= self.HEIGHT[self.folk]
        self.home = self.at[k].copy()
        n = np.arange(5)
        self.balls = self.more(np.stack([0 * n, 0 * n, 0 * n, 0.20 + 0.06 * (n % 3)], 1), np.stack([n / 5 + 0.07, 0 * n + c.BALL, 0 * n, 0 * n + self.style], 1))
        self.extras = [saucer(self.w.bars.meshes[0].material.env_map) for _ in range(3)]
        self.extras.append(self.garden())
        self.ships = np.zeros((3, 3))

    def garden(self):
        """Mushrooms that shine from below."""
        kit, rng = Kit(), np.random.default_rng(5)
        a = np.linspace(0, 2 * PI, 17)
        self.caps = []
        for n in range(26):
            side, z = (-1 if n % 2 else 1), -4.6 + n * 0.40
            x, h, r = side * (7.15 + 1.5 * rng.random()), 0.45 + 1.5 * rng.random() ** 1.6, 0.20 + 0.34 * rng.random()
            hue = np.float64([(0.25, 1.0, 0.85), (0.95, 0.35, 1.0), (0.45, 0.55, 1.0)][n % 3])
            lean = 0.12 * rng.normal()
            kit.tube((x, 0, z), (x + lean, h, z), 0.055 + 0.03 * r, 0.035, hue * 0.10, 7)
            pr = np.float64([(0.05, -0.02), (0.72, -0.05), (1.0, -0.06), (0.95, 0.10), (0.66, 0.34), (0.30, 0.47), (0.0, 0.50)]) * r
            kit.grid(np.stack([x + lean + pr[:, :1] * np.cos(a), np.broadcast_to(h + pr[:, 1:], (7, 17)), z + pr[:, :1] * np.sin(a)], 2)[:4], hue * 0.55)
            kit.grid(np.stack([x + lean + pr[:, :1] * np.cos(a), np.broadcast_to(h + pr[:, 1:], (7, 17)), z + pr[:, :1] * np.sin(a)], 2)[3:], hue * 0.16)
            self.caps.append((x + lean, h, z, r, *hue))
        self.caps = np.array(self.caps)
        y, b = self.DECK + 0.006, np.linspace(0, 2 * PI, 97)  # lines in the floor of the stage
        for r0, r1, k in ((3.22, 3.28, 0.5), (2.55, 2.58, 0.32), (1.55, 1.60, 0.5)):
            r = np.float64([r0, r1])[:, None]
            kit.grid(np.stack([r * np.sin(b), 0 * r * b + y, -5.9 + r * np.cos(b)], 2), np.float64((0.30, 0.9, 1.0)) * k)
        for a_ in np.linspace(0, 2 * PI, 25)[:-1]:
            r0, r1 = (1.6, 2.55) if round(a_ / (2 * PI) * 24) % 2 else (2.58, 3.22)
            s_, c_ = math.sin(a_), math.cos(a_)
            kit.grid(np.float64([[(r * s_ - e * c_, y, -5.9 + r * c_ + e * s_) for e in (-0.014, 0.014)] for r in (r0, r1)]), np.float64((0.8, 0.4, 1.0)) * 0.35)
        mesh = kit.mesh()
        mesh.material = basic(side="both")
        return mesh

    def act(self, t):
        y, b = self.DECK, self.show.beats
        glide = math.sin(b * PI / 24)
        return ((c.DJ, 0.0, y + 0.22, -5.66, 0.0), (c.SINGER, 0.9 * glide, y, -3.35 - 0.4 * abs(glide), 0.3 * glide), (c.DRUMS, -2.35, y, -5.75, 0.25),
                (c.GUITAR, 2.1 + 0.3 * math.sin(b * PI / 16), y, -4.5, -0.30), (c.GUITAR, -1.75, y, -3.9 + 0.2 * glide, 0.30))

    def place(self, t):
        super().place(t)
        self.who[:5, 3] = c.IMP, c.TALL, c.IMP, c.TALL, c.SQUID
        self.at[:5, 3] *= (1.30, 1.25, 1.10, 1.15, 1.12)

    def floor(self):
        return audience(self.rng, 0.285, 6.9, -2.5, 7.4, lambda x, z: np.hypot(x, z + 5.9) < 3.95)

    def wander(self, t):
        self.bounce(self.balls, t, 3.6, 0.5, 4.0, 1.6)
        self.fly(t)
        # when the beat returns, two saucers take a few of the audience up for a look, and put them back
        k = slice(BAND, BAND + len(self.home))
        self.at[k] = self.home
        for spot in self.beamed[:2]:
            off = np.hypot(self.home[:, 0] - spot[0], self.home[:, 2] - spot[1])
            up = self.take * smooth((0.42 - off) / 0.10)
            n = np.nonzero(up > 0.001)[0]
            seed = self.who[BAND + n, 0]
            self.at[BAND + n, 1] = up[n] * (0.5 + 1.9 * seed + 0.12 * np.sin(t * 1.7 + seed * 40))

    beamed = np.float64([(-3.1, -1.5), (3.3, -1.0), (0.0, 9.0)])
    take = 0.0

    def fly(self, t):
        b, s = self.show.beats, self.show
        self.take = float(smooth(s.hype * 2.2 - 0.35))
        n = np.arange(3)
        a = b * PI / 32 + n * 2.1
        cruise = np.stack([np.sin(a) * (3.9 + 0.9 * n), 4.15 + 0.45 * n + 0.18 * np.sin(t * 0.9 + n * 2), -3.1 - 1.9 * n + 1.5 * np.sin(2 * a)], 1)
        hover = np.stack([self.beamed[:, 0], 3.5 + 0.08 * np.sin(t * 1.3 + n), self.beamed[:, 1]], 1)
        m = self.take * (n < 2)[:, None]
        if hasattr(self, "ships"):
            self.ships = cruise * (1 - m) + hover * m

    def move(self, t, k):
        for n, m in enumerate(self.extras[:3]):
            x, y, z = self.ships[n]
            m.local.position = (x, y + 4 * (1 - k), z)
            lean = 0.16 * math.sin(self.show.beats * PI / 16 + n * 2)
            m.local.rotation = (0, 0, math.sin(lean / 2), math.cos(lean / 2))
            m.local.scale = 1.0
        g = (0.55 + 0.25 * self.show.quiet + 0.9 * self.w.kick * self.w.bling)
        self.extras[3].material.color = (g, g, g, 1)
        self.extras[3].local.scale = (1, max(0.01, float(smooth(k * 1.2 - 0.2))), 1)

    def boxes(self, t):
        w, s = self.w, self.show
        i, j, one = w.i, w.j, self.one
        n = np.arange(len(i))
        # three hoops of 56 stones turn about the cover, each about its own axis
        hoop = np.minimum(j // 2, 2)
        a = (i + 28 * (j % 2)) / 56 * 2 * PI + s.beats * PI / 32 * np.array([1, -1, 1])[hoop]
        r = 1.22 + 0.27 * hoop
        tip = s.beats * PI / np.array([24, -32, 40])[hoop] + hoop * 1.1
        ca, sa, ct, st = np.cos(a), np.sin(a), np.cos(tip), np.sin(tip)
        out = np.stack([ca, sa, 0 * a], 1)
        along = np.stack([-sa, ca, 0 * a], 1)

        def turned(v):  # about an upright, a level and a slanted axis
            x, y, z = v.T
            one_ = np.stack([x * ct + z * st, y, z * ct - x * st], 1)
            two_ = np.stack([x, y * ct - z * st, y * st + z * ct], 1)
            p, q = (x + y) * 0.7071, (y - x) * 0.7071
            q, z2 = q * ct - z * st, q * st + z * ct
            return np.where((hoop == 0)[:, None], one_, np.where((hoop == 1)[:, None], two_, np.stack([(p - q) * 0.7071, (p + q) * 0.7071, z2], 1)))

        up, right = turned(out), turned(along)
        front = np.cross(right, up)
        loud = self.level(np.abs(((i + 28 * (j % 2)) / 28) % 2 - 1) * 0.85)
        x, y, z = (self.HUB + up * r[:, None]).T.copy()
        W, H, D = 0.044 + 0.009 * hoop, 0.06 + 0.15 * loud, 0.026 * one
        stone, edge, slab = j == 6, j == 7, j == 8
        for m in (stone, edge, slab):
            right[m], up[m], front[m] = (1, 0, 0), (0, 1, 0), (0, 0, 1)
        # crystals that float over the crowd; lamps round the stage; standing stones behind it
        q = n[stone] * 2.39996
        x[stone], z[stone] = np.cos(q) * (3.3 + 2.9 * ((n[stone] * 0.618) % 1)), -1.6 + np.sin(q) * 3.3
        y[stone] = 2.45 + 1.3 * ((n[stone] * 0.37) % 1) + 0.14 * np.sin(t * 0.7 + n[stone])
        spin = t * 0.5 + n[stone]
        right[stone], front[stone] = np.stack([np.cos(spin), 0 * spin, np.sin(spin)], 1), np.stack([-np.sin(spin), 0 * spin, np.cos(spin)], 1)
        flat, stand = right[stone].copy(), np.float64((0, 1, 0))  # squares on their corner, twice as high as wide
        up[stone], right[stone] = 0.447 * flat + 0.894 * stand, 0.447 * flat - 0.894 * stand
        W[stone], H[stone], D[stone] = 0.075, 0.15, 0.022
        b = (i[edge] / 27 * 2 - 1) * 1.50
        x[edge], y[edge], z[edge] = np.sin(b) * 3.57, self.DECK - 0.22, -5.9 + np.cos(b) * 3.57
        right[edge], front[edge] = np.stack([np.cos(b), 0 * b, -np.sin(b)], 1), np.stack([np.sin(b), 0 * b, np.cos(b)], 1)
        W[edge], H[edge], D[edge] = 0.145, 0.05, 0.02
        v = i[slab] / 27 * 2 - 1
        x[slab], z[slab] = v * 7.4, -9.4 + 2.2 * v ** 2
        y[slab], W[slab], D[slab] = 0.0, 0.115, 0.08
        H[slab] = 0.9 + 1.2 * np.abs(np.sin(i[slab] * 2.1)) + 0.5 * (1 - np.abs(v))
        return self.grid(x, y, z, W, H, D, right=right, up=up, front=front)

    def paint(self, t):
        w, s, B = self.w, self.show, self.w.bling
        i, j = w.i, w.j
        hoop, at = np.minimum(j // 2, 2), i + 28 * (j % 2)
        loud = self.level(np.abs((at / 28) % 2 - 1) * 0.85)
        run = (0.5 + 0.5 * np.cos(at / 56 * 2 * PI * 3 - s.beats * PI * 0.5 * np.array([1, -1, 1])[hoop])) ** 6
        k = 0.05 + (0.12 + 0.50 * B) * np.maximum(loud * 1.1, run) * (1 - 0.45 * s.quiet)
        hue = np.clip(0.12 + 0.38 * hoop + 0.2 * loud, 0, 1)
        stone, edge, slab = j == 6, j == 7, j == 8
        k[stone] = (0.08 + (0.15 + 0.7 * B) * self.level((i[stone] * 0.37) % 1) ** 1.3 + 0.35 * s.quiet)
        hue[stone] = (i[stone] * 0.37) % 1
        k[edge], hue[edge] = 0.15 + (0.3 + 0.8 * B) * loud[edge], np.abs(i[edge] / 13.5 - 1)
        v = np.abs(i[slab] / 27 * 2 - 1)
        k[slab], hue[slab] = 0.010 + (0.03 + 0.13 * B) * self.level(v * 0.8) ** 1.6, 0.9 - 0.8 * v
        body = np.full((len(i), 3), 0.05)
        body[slab] = (0.05, 0.035, 0.08)
        return body, self.tint(hue) * k[:, None]

    def dots(self, t, seed, more):
        """Stars; spores that drift over the valley; and in the hills, in pairs, the eyes of those who came late."""
        s, a, b = self.show, 1500, 2244
        q, high = more[:a, 0] * 2 * PI, more[:a, 1]
        sky = np.stack([np.sin(q) * 34, 0.5 + high * 27, -np.abs(np.cos(q)) * 30 - 8], 1)
        twinkle = (0.25 + 1.2 * seed[:a] ** 5) * (0.75 + 0.25 * np.sin(t * 1.1 + seed[:a] * 90))
        eye = np.asarray(self.w.cam.local.position, float)
        for body, r in ((self.WORLD, 6.4), (self.MOON, 2.0)):  # no star in front of a planet
            way, to = sky - eye, body - eye
            far = np.linalg.norm(to)
            twinkle = twinkle * (np.linalg.norm(way / np.linalg.norm(way, axis=1)[:, None] * far - to, axis=1) > r)
        rise = (more[a:b, 1] + t * 0.018 * (0.5 + seed[a:b])) % 1
        spores = np.stack([(more[a:b, 0] * 2 - 1) * 8 + 0.4 * np.sin(t * 0.4 + seed[a:b] * 60), 0.2 + rise * 5.5, -7 + 12 * ((seed[a:b] * 17) % 1) + 0.4 * np.cos(t * 0.3 + seed[a:b] * 80)], 1)
        lit = smooth(rise * 5) * smooth((1 - rise) * 4) * (0.35 + 0.65 * np.sin(t * 0.9 + seed[a:b] * 70) ** 2)
        n = (len(seed) - b) // 2
        own, m = seed[b:b + n], more[b:b + n]
        ang, r = m[:, 0] * 2 * PI, 9.0 + 5.6 * m[:, 1] ** 0.8
        if not hasattr(self, "hills"):
            self.hills = np.stack([np.sin(ang) * r, self.ground(ang, r), np.cos(ang) * r], 1), np.stack([np.cos(ang), 0 * ang, -np.sin(ang)], 1)
        at, across = self.hills
        hop = np.abs(np.sin(s.beats * PI * 0.5 + own * 0.8)) * 0.13 * (0.4 * s.moves[0] + s.moves[1])
        sway = s.moves[2] * 0.09 * np.sin(s.beats * PI * 0.5 + ang * 6)
        at = at + across * sway[:, None] + np.stack([0 * own, 0.16 + 0.14 * own + hop, 0 * own], 1)
        open_ = ((own * 13 + t * (0.12 + 0.1 * own)) % 1 > 0.05) * (0.7 + 0.5 * self.w.kick * self.w.bling)
        rgb = np.float64([(1.0, 0.80, 0.18), (0.35, 1.0, 0.35), (1.0, 0.30, 0.16), (0.45, 0.85, 1.0)])[(own * 400).astype(int) % 4] * open_[:, None]
        gap = (0.040 + 0.026 * ((own * 91) % 1))[:, None] * across
        size = 0.024 + 0.018 * ((own * 53) % 1)
        rest = len(seed) - b - 2 * n
        pos = np.concatenate([sky, spores, at - gap, at + gap, np.zeros((rest, 3))])
        return (pos, np.concatenate([0.05 + 0.08 * seed[:a] ** 6, 0.014 + 0.016 * seed[a:b], size, size, np.zeros(rest)]),
                np.concatenate([(0.65 + 0.35 * self.tint(seed[:a])) * twinkle[:, None], self.tint((seed[a:b] * 31) % 1) * (1.3 * lit)[:, None], rgb, rgb, np.zeros((rest, 3))]))

    def lights(self, t, rig):
        w, s, B = self.w, self.show, self.w.bling
        on = 0.25 + 0.75 * B
        sun = np.float64((0.62, 0.30, 0.72)) / np.linalg.norm((0.62, 0.30, 0.72))
        rig.add(self.WORLD, sun, 15.0, 1.0, 0.40 * self.tint(0.62, 0.05), c.PLANET)
        rig.add(self.MOON, sun, 4.6, 0.0, 0.30 * self.tint(0.25, 0.05) + np.float64((0.10, 0.09, 0.08)), c.PLANET)
        k = np.arange(14)
        for n, ship in enumerate(self.ships):
            a = k / 14 * 2 * PI + t * 0.5
            rim = ship + np.stack([np.cos(a) * 0.70, 0 * a + 0.02, np.sin(a) * 0.70], 1)
            chase = (0.5 + 0.5 * np.cos(k / 14 * 4 * PI - s.beats * PI + n)) ** 3
            rig.glow(rim, 0.13, self.tint((k % 7) / 6) * (0.5 + 1.8 * B * chase)[:, None])
            taking = self.take * (n < 2)
            sway, ahead = 0.45 * math.sin(s.beats * PI / 8 + n * 2) * (1 - taking), (0.25 + 0.25 * math.sin(s.beats * PI / 12 + n)) * (1 - taking)
            power = on * ((0.22 + 0.40 * float(s.pulse(2, 2.5, n % 2))) * (1 - 0.4 * s.quiet) + 0.5 * taking)
            rig.beams(ship - [0, 0.12, 0], np.array([sway]), np.array([ahead]), 4.6, 0.75 - 0.20 * taking, self.tint(0.15 + 0.4 * n) * (1 - 0.5 * taking) * power + np.float64((0.35, 1.0, 0.75)) * 0.5 * taking * on, c.BEAM)
            rig.glow(ship - [0, 0.14, 0], 0.5, self.tint(0.15 + 0.4 * n) * power * 1.1)
        # light out of the ground behind the stones, and a fan through the gate
        v = np.linspace(-1, 1, 14)
        rig.beams(np.stack([v * 7.0, 0 * v + 0.1, -9.9 + 2.2 * v ** 2], 1), v * 0.30 + 0.10 * np.sin(s.beats * PI / 16 + v * 4), 0 * v - 0.05, 9, 0.55,
                  self.tint(0.5 + 0.5 * v) * (on * (0.06 + 0.34 * self.level(np.abs(v) * 0.8)))[:, None], down=False)
        q = np.linspace(0, 2 * PI, 17)[:-1] + s.beats * PI / 32
        open_ = 0.20 + 0.22 * (0.5 + 0.5 * math.sin(s.beats * PI / 16))
        way = np.stack([np.cos(q) * open_, np.sin(q) * open_ * 0.6 + 0.02, 0 * q + 1], 1)
        lit = B * (0.15 + 0.85 * smooth(s.moves[1] * 1.3 + s.hype)) * (0.45 + 0.55 * float(s.pulse(1, 2)))
        rig.add(self.HUB + np.stack([np.cos(q) * 1.1, np.sin(q) * 1.1, 0 * q + 0.1], 1), self.HUB + way * 15, 0.010, 0.030, self.tint(0.5 + 0.5 * np.cos(q)) * lit * 1.4, c.LASER)
        cap = self.caps
        rig.glow(cap[:, :3] - [0, 0.05, 0], cap[:, 3] * 2.6, cap[:, 4:] * (0.07 + 0.12 * w.kick * B + 0.05 * s.quiet), c.GLOW)
        if B > 0.1:
            a = np.array([-1.25, -0.85, -0.45, 0.45, 0.85, 1.25])
            places = [(math.sin(x) * 3.25, self.DECK, -5.9 + math.cos(x) * 3.25, 0, 0) for x in a]
            for m, (a_, b_, wa, wb, g) in enumerate(self.blasts(t, places, 2.5, 0.24, 0.8)):
                rig.add(a_, b_, wa, wb, self.tint((m * 0.37) % 1) * g * (0.5 + 0.8 * B), c.PLASMA)
        rig.glow([(-4.5, 0.7, -4.0), (4.5, 0.7, -4.0), (0, 0.9, -4.6), (-2.5, 1.2, -7.5), (2.5, 1.2, -7.5), (-7.5, 0.6, 1.0), (7.5, 0.6, 1.0)], 2.6,
                 self.tint(np.array([0.1, 0.9, 0.5, 0.2, 0.8, 0.6, 0.3])) * (0.07 + 0.09 * w.kick * B), c.SMOKE)

    def shots(self, W):
        return [((0, 2.35, -4.6), 0.14, 0.07, W * 1.25, 2.95, 14.0), ((0.1, 1.45, -4.6), -0.45, 0.05, W * 0.60, 1.35, 7.5),
                ((0, 1.05, 1.5), PI + 0.22, 0.13, W * 1.15, 1.4, 6.4), ((-1.0, 3.3, -6.0), 0.40, -0.03, W * 1.35, 3.6, 14.0),
                ((0.2, 1.05, -3.6), 0.62, 0.10, W * 0.36, 0.78, 3.9), ((0, 2.0, -2.5), -0.30, 0.27, W * 1.35, 2.8, 13.0)]


# ------------------------------------------------------------- what the world talks to
class Concert:
    def __init__(self, world, dots):
        self.w = world
        rng = np.random.default_rng(77)
        self.seed, self.more = rng.random(dots), rng.random((dots, 2))
        self.show, self.began, self.old_burst = Show(), 0.0, 9.0
        self.crowd, self.near, self.band = c.Crowd(PEOPLE - BAND), c.Crowd(NEAR, 10, True), c.Crowd(BAND + 8, 18, True, c.LIMBS + 2)
        self.groups = self.crowd, self.near, self.band
        self.lights = c.Lights(BEAMS)
        for thing in (*self.groups, self.lights):
            thing.visible = False
        self.lights.render_order = 6
        self.rise = rng.random(PEOPLE)  # people arrive one by one
        self.venues = {}
        self.on, self.total = {}, 0.0  # how much of each concert there is, 0..1
        self.shot, self.shot_t = 0, 0.0
        self.screens = None

    def venue(self, mode):
        """Built when it is first needed: a player that never goes to a concert does not pay for one."""
        if mode not in self.venues:
            self.venues[mode] = v = {CLUB: Club, ROCK: Rock, STADIUM: Stadium, FESTIVAL: Festival, ALIEN: Alien}[mode](self.w, self.show)
            self.w.scene.add(v.set, *v.extras)
            if self.screens is None:
                self._build_screens()
                self.w.scene.add(*self.groups, self.lights)
        return self.venues[mode]

    def _build_screens(self):
        self.screen_pos = zeros(8, 3)
        uv = np.tile(np.float32([(0, 1), (1, 1), (1, 0), (0, 0)]), (2, 1))
        index = np.uint32([(0, 1, 2), (0, 2, 3), (4, 5, 6), (4, 6, 7)])
        self.screens = gfx.Mesh(gfx.Geometry(indices=index, positions=self.screen_pos, normals=up_normals(8), texcoords=uv),
                                gfx.MeshBasicMaterial(side="both", color="#fff"))
        self.screens.visible = False
        self.w.scene.add(self.screens)

    # ------------------------------------------------------------- frame
    def go(self, mode):
        if mode in CONCERT:
            self.venue(mode)
            self.began, self.shot, self.shot_t = self.w.clock, 0, self.w.clock

    def cue(self, t):
        """Somebody clicked: flames, cannons, paper or fireworks, whatever this venue has."""
        if self.on:
            self.show.fire(t)
            self.show.hype = max(self.show.hype, 0.6)

    def step(self, t, dt, kicked):
        wall = self.w.wall
        self.on = {m: float(wall[m]) for m in CONCERT if wall[m] > 1e-4}
        self.total = sum(self.on.values())
        if not self.on:
            return
        song = self.w.burst < self.old_burst
        self.old_burst = self.w.burst
        self.lead_mode = max(self.on, key=self.on.get)
        self.lead = self.venue(self.lead_mode)
        self.show.step(t, dt, kicked, song, self.lead.plan)
        if song:
            self.began = t
        age = t - self.shot_t
        if age > SHOT_S[1] or (age > SHOT_S[0] and kicked):
            self.shot, self.shot_t = self.shot + 1, t

    def mirrored(self):
        """How much of the scene is a concert without a shining floor."""
        return sum(k for m, k in self.on.items() if not self.venues[m].mirror)

    def makers(self):
        def dots(mode, t):
            pos, size, rgb = self.venue(mode).dots(t, self.seed, self.more)
            away = np.linalg.norm(pos - np.asarray(self.w.cam.local.position, float), axis=1)
            return pos, size * smooth((away - 1.4) / 1.4), rgb  # a spark close to the lens would be a balloon

        return {m: (lambda t, _feed, m=m: dots(m, t)) for m in CONCERT}

    def boxes(self, mode, t):
        return self.venue(mode).boxes(t)

    def paint(self, t):
        """Body and light of every box, weighted by how much each concert is on."""
        body = glow = 0.0
        for m in self.on:
            k = self.w.wbox[m][:, None]
            b, g = self.venues[m].paint(t)
            body, glow = body + b * k, glow + g * k
        return body, glow

    def draw(self, t):
        for m, v in self.venues.items():
            k = smooth(self.on.get(m, 0.0) * 1.15 - 0.1)
            v.set.visible = bool(k > 0.01)
            v.set.local.scale = (1, max(float(k), 0.01), 1)  # the stage grows out of the floor
            for thing in v.extras:
                thing.visible = m in self.on
            if m in self.on:
                v.move(t, self.on[m])
        show = self.total > 0.004
        for thing in (*self.groups, self.lights):
            thing.visible = show
        if self.screens is not None:
            self.screens.visible = False
        if not show:
            return
        self._people(t)
        rig = Rig()
        for m, k in self.on.items():
            first = len(rig.rows)
            self.venues[m].lights(t, rig)
            for row in rig.rows[first:]:
                row[:, 8:11] *= k ** 1.5
        self._put_lights(np.concatenate(rig.rows))
        self._screens(t)

    def _people(self, t):
        """Where everybody is. From one concert to the next a crowd leaves one by one, and the other arrives."""
        at = share = 0.0
        for m, k in self.on.items():
            v = self.venues[m]
            v.place(t)
            at, share = at + v.at * k, share + k
        at = at / max(share, 1e-6)
        at[:, 3] *= smooth(self.total * 1.8 - self.rise * 0.8) * smooth((2 * self.on[self.lead_mode] / share - 1) * 1.8 - self.rise * 0.8)
        self.at = at[:self.lead.used]

    def _seat(self, eye):
        """Hand those whom the camera sees to the graphics card: the nearest get more detail."""
        at, who, cam = self.at, self.lead.who, self.w.cam
        see = np.asarray(cam.projection_matrix, float) @ np.asarray(cam.view_matrix, float)
        p = np.concatenate([at[BAND:, :3] + [0, 0.3, 0], np.ones((len(at) - BAND, 1))], 1) @ see.T
        k = BAND + np.nonzero((p[:, 3] > -0.6) & (np.abs(p[:, 0]) < p[:, 3] * 1.05 + 1.2) & (at[BAND:, 3] > 0.01))[0]
        ball = who[k, 1] == c.BALL  # it shows its corners from far away, so it is drawn as finely as the performers
        first, k = np.concatenate([np.arange(BAND), k[ball]]), k[~ball]
        far = ((at[k, :3] - eye) ** 2).sum(1)
        if len(k) > NEAR:
            k = k[np.argpartition(far, NEAR)]
        for group, who_ in ((self.band, first), (self.near, k[:NEAR]), (self.crowd, k[NEAR:])):
            n = len(at[who_])
            group.at.data[:n], group.who.data[:n] = at[who_], who[who_]
            group.at.update_range(0, n) if n else None
            group.who.update_range(0, n) if n else None
            group.material.count = n

    def _put_lights(self, rows):
        n = min(len(rows), BEAMS)
        g = self.lights
        for buf, part in ((g.a, slice(0, 4)), (g.b, slice(4, 8)), (g.c, slice(8, 12))):
            buf.data[:n] = rows[:n, part]
            buf.update_full()
        g.material.count = n

    def _screens(self, t):
        """The cover again, on the big screens beside the stage."""
        v, picture = self.lead, self.w.covers[0][1][0].material.map
        k = float(smooth(self.total * 2 - 1)) if v.screens else 0.0
        if k < 0.01 or picture is None or self.w.burst < 1.2:
            return
        out = []
        for x, y, z, size, turn in v.screens:
            h = size / 2 * k
            for dx, dy in ((-h, -h), (h, -h), (h, h), (-h, h)):
                out.append((x + dx * math.cos(turn), y + dy, z + dx * -math.sin(turn)))
        self.screen_pos.data[:] = out
        self.screen_pos.update_full()
        self.screens.material.map = picture
        g = 0.62 + 0.2 * self.w.kick * self.w.bling
        self.screens.material.color = (g, g, g, 1)
        self.screens.visible = True

    def finish(self, t, eye):
        """After the camera: what the shaders need to know."""
        if self.total <= 0.004:
            return
        w, s, v = self.w, self.show, self.lead
        self._seat(np.asarray(eye, float))
        B, m, glow = w.bling, s.moves, (0.35 + 0.65 * w.bling) * v.lamp
        front = -3.2
        side = v.tint(np.array([0.5, 0.08, 0.92]))
        fire = sum(math.exp(-max(0.0, t - b - 0.2) * 3.0) for b, _k in s.fires[-1:] if t >= b) * B * (type(v) not in (Club, Alien))
        rgb = np.zeros((c.LAMPS, 4))
        rgb[0, :3] = side[0] * glow * (0.6 + 1.7 * w.kick * B + 0.9 * self.w.heard[:8].mean()) + np.float64((1.0, 0.45, 0.14)) * fire * 3.5
        rgb[1, :3] = (0.55 * side[1] + 0.25) * glow * (1.3 + 0.7 * w.kick * B)
        rgb[2, :3] = (0.55 * side[2] + 0.25) * glow * (1.3 + 0.7 * w.kick * B)
        at = np.array([(0, 2.2, -5.2, 0.09), (-3.4, 3.9, front + 0.9, 0.22), (3.4, 3.9, front + 0.9, 0.22)])
        k = np.arange(c.SPOTS)
        a = s.beats * PI / 8 + k * PI / 2
        spot = np.stack([(k - 1.5) * 2.0 + 1.3 * np.sin(a), 0.3 + 2.4 * np.cos(a * 0.7 + k), 1.0 + 0 * k, 0 * k], 1)
        spot_rgb = np.zeros((c.SPOTS, 4))
        beat = np.where(k % 2, s.pulse(2, 2.5), s.pulse(2, 2.5, 1))
        spot_rgb[:, :3] = v.tint(k / (c.SPOTS - 1)) * (glow * (0.10 + 1.05 * beat))[:, None]
        band = np.zeros(4)
        band[:3] = v.tint(0.5 + 0.5 * math.sin(s.beats * PI / 16))
        band[3] = (1.3 if type(v) in (Stadium, Festival) else 0.0) * B * (1 - 0.6 * s.quiet)
        dye = np.zeros((3, 4))
        dye[:, :3] = v.tint(np.array([0.06, 0.52, 0.96]), 0.10)
        dye[:, :3] /= np.maximum(dye[:, :3].max(1, keepdims=True), 0.5)
        eye = (*eye, B)
        clock = (s.beats % 4096, t % 4096, s.clap, w.kick)
        for group in self.groups:
            group.material.put(clock=clock, body=m[:4], arms=m[4:], band=band, eye=eye, dye=dye, lamp_at=at, lamp_rgb=rgb,
                               spot_at=spot, spot_rgb=spot_rgb)
        self.lights.material.put(eye=eye, clock=clock)

    # ------------------------------------------------------------- camera
    def view(self, mode, t, aspect, tan, yaw, pitch):
        """Where the camera is and what it looks at. It cuts on a beat, as television does, and always creeps a little."""
        v, W = self.venue(mode), self.w.shape()[0]
        shots = v.shots(W)
        look, ang, el, wide, high, far = shots[self.shot % len(shots)]
        age = t - self.shot_t
        ang = ang + 0.10 * math.sin(t * 0.17 + self.shot) + yaw
        el = el + 0.02 * math.sin(t * 0.23 + self.shot) + pitch
        dist = min(max(wide / (tan * aspect), high / tan), far) * (1.06 - 0.10 * float(smooth(age / SHOT_S[1])))
        look = np.float64(look)
        pos = look + np.float64((math.sin(ang) * math.cos(el), math.sin(el), math.cos(ang) * math.cos(el))) * dist
        pos[1] = max(pos[1], v.tall * 1.12)  # never lower than the heads in front
        return pos, look
