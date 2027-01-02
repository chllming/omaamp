"""The chill scenes: northern lights, a moonlit tide, a ringed planet and rising lanterns.

They are made for the corner of an eye. Nothing here follows a beat: the music arrives through levels that take
seconds to change, everything moves at the pace of breathing, and ``World.calm`` quiets what the scenes share.
"""

from __future__ import annotations

import math

import numpy as np
import pygfx as gfx

from .shapes import additive, basic, smooth, up_normals, zeros

LIGHTS, TIDE, HALO, LANTERNS = range(11, 15)
CHILL = (LIGHTS, TIDE, HALO, LANTERNS)
PI = math.pi
SETTLE_S = 1.6  # how long the music takes to show
CURTAINS, HIGH, LONG = 3, 14, 260  # northern lights: curtains, points up each, points along each
RING = 5200  # dots in the planet's ring; the rest are stars


class Calm:
    def __init__(self, world, count, dots):
        self.w, self.n = world, dots
        rng = np.random.default_rng(21)
        self.levels = np.zeros(64)
        self.breath = 0.0  # loudness, 0..1, over seconds
        self.t = 0.0
        self.sky_at = np.stack([rng.uniform(-1, 1, dots), rng.random(dots) ** 1.3, rng.random(dots)], 1)
        self.seed = rng.random(dots)
        self._build_curtains()
        # the ring: orbits of evenly spaced dots, in three bands with gaps between them
        orbits = np.concatenate([np.linspace(1.28, 1.48, 5), np.linspace(1.60, 2.14, 13), np.linspace(2.26, 2.46, 5)])
        ends = np.round(np.concatenate([[0], np.cumsum(orbits)]) / orbits.sum() * RING).astype(int)
        which = np.searchsorted(ends, np.arange(RING), side="right") - 1
        self.radius = orbits[which]
        self.angle = (np.arange(RING) - ends[which]) / (ends[which + 1] - ends[which]) * 2 * PI + which * 2.4
        # lanterns: evenly spread in depth and across, so that no two hang on top of each other
        self.lit = np.arange(count) % 3 == 0
        k = np.arange(count) // 3 + np.arange(count) % 3 * 100
        self.lane, self.back = (k * 0.6180) % 1 * 2 - 1, (k * 0.7549) % 1
        self.start, self.pace = (k * 0.5698) % 1, 0.75 + 0.5 * rng.random(count)
        self.build = rng.random(count)

    def _build_curtains(self):
        n = CURTAINS * HIGH * LONG
        q = (np.arange(HIGH - 1)[:, None] * LONG + np.arange(LONG - 1)[None]).ravel()
        one = np.concatenate([np.stack([q, q + 1, q + LONG], 1), np.stack([q + 1, q + LONG + 1, q + LONG], 1)])
        index = np.concatenate([one + HIGH * LONG * c for c in range(CURTAINS)]).astype(np.uint32)
        self.cpos, self.ccol = zeros(n, 3), zeros(n, 4)
        self.ccol.data[:, 3] = 1
        geometry = gfx.Geometry(indices=index, positions=self.cpos, colors=self.ccol, normals=up_normals(n))
        self.curtains = []
        for flip in (1, -1):
            mesh = gfx.Mesh(geometry, additive(basic(side="both")))
            mesh.local.scale = (1, flip, 1)
            mesh.render_order = 2 if flip > 0 else -8
            mesh.visible = False
            self.curtains.append(mesh)

    # ------------------------------------------------------------- frame
    def step(self, dt, feed):
        k = 1 - math.exp(-dt / SETTLE_S)
        lv = np.asarray(feed["levels"], float)
        self.levels += (np.interp(np.linspace(0, 1, 64), np.linspace(0, 1, len(lv)), lv) - self.levels) * k
        self.breath += (min(1.0, 0.5 * float(feed["bass"]) + 0.9 * float(lv.mean())) - self.breath) * k
        self.t += dt * (0.8 + 0.4 * self.breath)

    def draw(self):
        on = float(self.w.wall[LIGHTS])
        for mesh in self.curtains:
            mesh.visible = on > 0.004
        if on > 0.004:
            self._curtains(on)

    def across(self, z):
        """Half the width that the camera sees at depth ``z``: a low, wide tile sees very far to the sides."""
        cam = self.w.cam
        wide = math.tan(math.radians(cam.fov) / 2) * 2 * cam.aspect / (1 + cam.aspect)
        return (float(cam.local.position[2]) - z) * wide

    def makers(self):
        return {LIGHTS: self._night, TIDE: self._glitter, HALO: self._ring, LANTERNS: self._night}

    # ------------------------------------------------------------- what the dots do
    def _sky(self, start):
        """Stars that hardly twinkle: each takes some twenty seconds to fade and return."""
        half = self.w.shape()[0]
        at, seed = self.sky_at[start:], self.seed[start:]
        pos = np.stack([at[:, 0] * max(half * 3.2 + 5, 1.2 * self.across(-15.0)), 0.8 + at[:, 1] * 13, -13 - 3 * at[:, 2]], 1)
        light = (0.35 + 1.0 * seed ** 6) * (0.75 + 0.25 * np.sin(self.t * 0.3 + seed * 90)) * smooth((pos[:, 1] - 0.8) / 4)
        keep = np.arange(len(at)) % 9 == 0
        return pos, (0.028 + 0.045 * seed ** 6) * keep, (0.55 + 0.45 * self.w.ramp(seed)) * light[:, None]

    def _night(self, _t, _feed):
        return self._sky(0)

    def _ring(self, _t, _feed):
        """The nearer to the planet, the faster it goes round, as in the sky. Each radius hears its own notes."""
        w, r = self.w, self.radius
        half = w.shape()[0]
        r = 1.28 + (r - 1.28) * (1 + 0.22 * (half - 2.35))
        a = self.angle + self.t * 0.30 * (1.3 / self.radius) ** 1.5
        far = (self.radius - 1.28) / 1.18
        loud = self.levels[(far * 44).astype(int)]
        wake = 0.5 + 0.5 * np.sin(2 * a - self.radius * 9 + self.t * 0.12)  # a slow spiral, as moons leave in rings
        x, y, z = np.cos(a) * r, 0.05 * loud * np.sin(3 * a + self.t * 0.4), np.sin(a) * r
        tilt, roll = 0.40 + 0.05 * math.sin(self.t * 0.09), 0.30 + 0.06 * math.sin(self.t * 0.07 + 1)
        y, z = y * math.cos(tilt) - z * math.sin(tilt) * -1, z * math.cos(tilt) - y * math.sin(tilt)
        x, y = x * math.cos(roll) - y * math.sin(roll), x * math.sin(roll) + y * math.cos(roll)
        size = 0.024 * (1 + 0.35 * loud + 0.25 * wake)
        light = 0.20 + 0.45 * wake + 0.85 * loud
        front = (np.stack([x, y + self.planet_y(), z], 1), size, w.classics._tint(0.1 + 0.85 * far) * light[:, None])
        return tuple(np.concatenate([p, q]) for p, q in zip(front, self._sky(RING)))

    def planet_y(self):
        return 2.75 + 0.06 * math.sin(self.t * 0.25)

    # ------------------------------------------------------------- northern lights
    def _curtains(self, on):
        """Light that hangs: sharp at its lower edge, fading upward, folded slowly and combed into rays."""
        w, t = self.w, self.t
        half, _h, tall = w.shape()
        s = np.linspace(-1, 1, LONG)[None]
        up = (np.linspace(0, 1, HIGH) ** 1.7)[:, None]
        pos, col = [], []
        for c in range(CURTAINS):
            a, o = t * (0.085 + 0.020 * c), c * 2.4
            fold = 0.60 * np.sin(s * 5.2 + a * 3 + o) + 0.30 * np.sin(s * 11.0 - a * 4 + o * 2)
            x = s * max(half * 1.9 + 3.2, 1.25 * self.across(-8.0)) + 0.55 * np.sin(s * 7.0 + a * 2.6 + o)
            z = -6.0 - 2.1 * c + 1.5 * fold
            foot = 2.0 + 0.55 * c + 0.45 * np.sin(s * 2.6 - a * 2 + o) + 0.16 * fold
            rays = (0.55 + 0.25 * np.sin(s * 47 + a * 5 + 4 * fold + o) + 0.20 * np.sin(s * 83 - a * 7 + o * 3))
            heard = self.levels[np.clip((np.abs(np.sin(s * 1.9 + o + a)) * 46).astype(int), 0, 63)]
            heard = np.convolve(np.pad(heard[0], 12, mode="edge"), np.hanning(25) / 12, "valid")[None]
            high = (2.6 + 1.0 * tall) * (0.65 + 0.35 * np.sin(s * 3.3 + a + o * 2) + 0.55 * heard)
            pos.append(np.stack([np.broadcast_to(x + up * 0.5, (HIGH, LONG)), foot + up * high,
                                 np.broadcast_to(z, (HIGH, LONG))], 2))
            shine = smooth(up / 0.05) * np.exp(-up * 3.0) * (1 - up) * (0.35 + 0.65 * rays * (0.4 + up) + 0.1)
            swell = 0.5 + 0.5 * np.sin(s * 2.1 + a * 1.7 + o * 1.3)  # parts of it come and go
            ends = smooth((1 - np.abs(s)) * 3)
            light = shine * ends * (0.16 + 0.55 * swell) * (0.45 + 1.0 * heard + 0.35 * self.breath) * (1 - 0.18 * c)
            tint = w.classics._tint(np.clip(0.95 - 0.9 * up ** 0.7 - 0.12 * c, 0, 1))
            col.append(tint * light[..., None])
        self.cpos.data[:] = np.stack(pos).reshape(-1, 3)
        self.ccol.data[:, :3] = np.stack(col).reshape(-1, 3) * on * 0.62
        self.cpos.update_full()
        self.ccol.update_full()

    def skyline(self):
        """The boxes, far off: a low town under the lights, its windows slowly following the music."""
        w = self.w
        half = w.shape()[0]
        n = len(w.i)
        x = (np.arange(n) / (n - 1) * 2 - 1) * max(half * 1.7 + 2.6, 1.15 * self.across(-5.0))
        ex, ey, ez = (np.tile(np.float64(v), (n, 1)) for v in ((1, 0, 0), (0, 1, 0), (0, 0, 1)))
        shown = (np.arange(n) % 2 == 0) * 1.0
        tall = (0.16 + 0.55 * self.build ** 3) * shown
        return (np.stack([x, 0 * x + 0.01, -4.6 - 0.8 * self.build], 1), ex, ey, ez,
                (0.028 + 0.035 * self.build) * shown, 0.04 * shown, tall, 0 * x)

    # ------------------------------------------------------------- tide
    def sea(self, rows, cols):
        """Long swells under the moon; louder music makes them higher, over seconds."""
        t, amp = self.t, 0.55 + 0.75 * self.breath
        v = np.linspace(0, 1, rows)[:, None]
        z = 2.6 - 13.5 * v ** 1.25
        x = np.linspace(-1, 1, cols)[None] * np.maximum(3.5 + 5.5 * v, 1.3 * self.across(z))
        x, z = np.broadcast_arrays(x, z)
        y, dx, dz = 0.30, 0.0, 0.0
        for a, kx, kz, speed, o in ((0.070, 0.16, 0.90, 0.55, 0.0), (0.046, -0.42, 1.70, 0.70, 1.7),
                                    (0.026, 0.95, 3.10, 0.90, 4.1), (0.015, -1.90, 5.20, 1.15, 2.6)):
            q = kx * x + kz * z + t * speed + o
            y = y + amp * a * np.sin(q)
            dx, dz = dx + amp * a * kx * np.cos(q), dz + amp * a * kz * np.cos(q)
        self.water = np.stack([x, y, z], 2)
        away = np.clip((v - 0.80) / 0.20, 0, 1)
        self.haze = 1 - smooth(away)
        # the moon's path: wide near you, narrow under it, and broken up by the slopes
        path = np.exp(-((x + dx * 6) / (0.75 + 0.05 * np.abs(z + 9))) ** 2)
        self.path = path * smooth(0.30 + dz * 3.4)
        self.face = smooth(0.5 + dz * 2.4)  # the sides of the swells that look at the moon
        self.near = smooth((v + 0.03) * 7)

    def water_sheet(self):
        w = self.w
        p = self.water
        heard = self.levels[np.clip((np.abs(np.linspace(-1, 1, p.shape[1])) * 46).astype(int), 0, 63)][None]
        tint = w.classics._tint(np.clip(0.12 + 0.5 * self.path + 0.35 * heard, 0, 1))
        body = tint * ((0.004 + 0.022 * self.face + 0.05 * self.path) * self.haze)[..., None]
        line = tint * (((0.05 + 0.30 * heard) * (0.25 + self.face) + 0.25 * self.path) * self.haze * self.near)[..., None]
        return p, body, p + [0, 0.006, 0], line

    def _glitter(self, _t, _feed):
        w, p = self.w, self.water
        k = self.seed[:p.shape[0] * p.shape[1]].reshape(p.shape[:2])
        lit = self.path * (0.65 + 0.35 * np.sin(self.t * 0.8 + k * 60))
        size = 0.040 * smooth(lit * 1.8) * (k < 0.8) * self.haze
        rgb = (0.45 + 0.55 * w.ramp(np.clip(0.35 + 0.5 * k, 0, 1))) * (0.25 + 1.25 * lit * self.haze)[..., None]
        return (p + [0, 0.02, 0]).reshape(-1, 3), size.ravel(), rgb.reshape(-1, 3)

    # ------------------------------------------------------------- lanterns
    def lanterns(self):
        """Every third box is a paper lantern. It takes a minute or two to rise out of sight."""
        w, t = self.w, self.t
        half = w.shape()[0]
        way = (self.start + t * 0.013 * self.pace) % 1
        deep = -0.5 - 8.5 * self.back
        x = self.lane * np.maximum(half + 0.4 + 3.4 * self.back, 0.95 * self.across(deep)) + 0.22 * np.sin(t * 0.21 + self.build * 40)
        a = t * 0.10 * (self.pace - 1) * 3 + self.build * 6
        c, s, nil, one = np.cos(a), np.sin(a), 0 * a, 1 + 0 * a
        lean = 0.05 * np.sin(t * 0.33 + self.build * 30)
        up = np.stack([lean, one, nil], 1)
        size = smooth(way * 12) * smooth((1 - way) * 6) * self.lit * (0.75 + 0.5 * self.build)
        return (np.stack([x, 0.15 + way * 8.2, deep], 1), np.stack([c, nil, s], 1), up, np.stack([-s, nil, c], 1),
                0.105 * size, 0.105 * size, 0.34 * size, nil)

    def flame(self, hue, up, loud):
        """The light in the paper of each lantern: warm and strongest near its foot. It wavers slowly."""
        waver = 0.90 + 0.10 * np.sin(self.t * 0.8 * self.pace + self.build * 50)
        warm = hue[:, None] * 0.55 + np.float64((0.50, 0.17, 0.03))
        strong = (0.17 + 0.22 * self.w.bling) * (0.65 + 0.35 * self.breath + 0.5 * loud) * waver
        return warm * ((0.10 + 1.50 * (1 - up) ** 1.6) * strong[:, None])[..., None]

    # ------------------------------------------------------------- boxes nobody needs
    def gone(self):
        w = self.w
        n = len(w.i)
        ex, ey, ez = (np.tile(np.float64(v), (n, 1)) for v in ((1, 0, 0), (0, 1, 0), (0, 0, 1)))
        x = (np.arange(n) / (n - 1) * 2 - 1) * 3
        return np.stack([x, 0 * x + 0.1, 0 * x - 1.5], 1), ex, ey, ez, 0 * x, 0 * x, 0 * x, 0 * x
