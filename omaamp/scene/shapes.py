"""Meshes the scene is made of: many boxes in one mesh, one ribbon surface, and the final film pass."""

from __future__ import annotations

import numpy as np
import pygfx as gfx


def smooth(x):
    t = np.clip(x, 0, 1)
    return t * t * (3 - 2 * t)


class Final(gfx.renderers.wgpu.EffectPass):
    """Filmic tone map, a colour split on the beat, and a vignette."""

    uniform_type = dict(gfx.renderers.wgpu.EffectPass.uniform_type, kick="f4", flash="f4")
    wgsl = """
    fn aces(x: vec3<f32>) -> vec3<f32> {
        return clamp((x*(2.51*x+0.03))/(x*(2.43*x+0.59)+0.14), vec3<f32>(0.0), vec3<f32>(1.0)); }
    @fragment
    fn fs_main(varyings: Varyings) -> @location(0) vec4<f32> {
        let uv = varyings.texCoord; let d = uv - 0.5; let r2 = dot(d,d);
        let s = d * r2 * (0.012 + 0.05*u_effect.kick);
        var c = vec3<f32>(textureSample(colorTex,texSampler,uv+s).r, textureSample(colorTex,texSampler,uv).g,
                          textureSample(colorTex,texSampler,uv-s).b);
        c = aces(c*(1.0+0.25*u_effect.kick+u_effect.flash)) * (1.0 - 0.9*r2);
        return vec4<f32>(c, 1.0); }"""

    def put(self, **values):
        for key, value in values.items():
            self._uniform_data[key] = value


def studio(n=128):
    """A room of soft light strips, for the metal to reflect."""
    v, u = np.mgrid[0:n, 0:n] / (n - 1)
    faces = []
    for face in range(6):
        img = np.zeros((n, n, 4), np.float32)
        img[..., 3] = 1
        for c, tint in enumerate((0.8, 0.7, 1.3)):
            img[..., c] = (0.02 + 0.05 * (1 - v)) * tint
        if face == 2:
            img[..., :3] += np.exp(-(((u - 0.5) / 0.3) ** 2) - ((v - 0.5) / 0.12) ** 2)[..., None]
        elif face != 3:
            for x, w, col in ((0.2, 0.03, (1, 0.55, 0.95)), (0.55, 0.015, (1, 1, 1)), (0.82, 0.05, (0.5, 0.8, 1))):
                strip = np.exp(-(((u - x) / w) ** 2)) * smooth((0.85 - v) * 4)
                img[..., :3] += strip[..., None] * np.array(col)
        faces.append(img)
    data = (np.clip(np.stack(faces), 0, 1) * 255).astype(np.uint8)
    return gfx.Texture(data, dim=2, size=(n, n, 6), generate_mipmaps=True)


def _box():
    """One box: x and z in -1..1, y in 0..1; 24 vertices with face normals."""
    points, normals, index = [], [], []
    for axis, sign in ((0, 1), (0, -1), (2, 1), (2, -1), (1, 1), (1, -1)):
        n = np.zeros(3)
        n[axis] = sign
        a, b = [k for k in range(3) if k != axis]
        quad = []
        for s, t in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            p = np.zeros(3)
            p[axis], p[a], p[b] = sign, s, t
            quad.append(p)
        if np.dot(np.cross(quad[1] - quad[0], quad[2] - quad[0]), n) < 0:
            quad = quad[::-1]
        k = len(points)
        points += quad
        normals += [n] * 4
        index += [(k, k + 1, k + 2), (k, k + 2, k + 3)]
    points = np.array(points)
    points[:, 1] = (points[:, 1] + 1) / 2
    return points.astype(np.float32), np.array(normals, np.float32), np.array(index, np.uint32)


BOX_P, BOX_N, BOX_I = _box()


def basic(**kw):
    return gfx.MeshBasicMaterial(color_mode="vertex", **kw)


def additive(material):
    material.alpha_mode = "add"
    material.depth_write = False
    return material


def on_top(material):
    """For a second layer on the same triangles: equal depth is near enough."""
    material.depth_compare = "<="
    return material


def zeros(n, k):
    return gfx.Buffer(np.zeros((n, k), np.float32))


def up_normals(n):
    return np.tile(np.float32([0, 1, 0]), (n, 1))


class Boxes:
    """``count`` boxes in one mesh, rebuilt from their frames each tick (one draw call per layer)."""

    def __init__(self, count, layers):
        n = count * 24
        index = (BOX_I[None] + np.arange(count, dtype=np.uint32)[:, None, None] * 24).reshape(-1, 3)
        self.pos, self.nrm, self.idx = zeros(n, 3), zeros(n, 3), gfx.Buffer(index)
        self.colors, self.meshes = [], []
        for material, order in layers:
            col = gfx.Buffer(np.ones((n, 4), np.float32))
            self.colors.append(col)
            geometry = gfx.Geometry(indices=self.idx, positions=self.pos, normals=self.nrm, colors=col)
            for flip in (1, -1):  # the second copy is the floor's reflection
                mesh = gfx.Mesh(geometry, material)
                mesh.local.scale = (1, flip, 1)
                mesh.render_order = order + (0 if flip > 0 else -10)
                self.meshes.append(mesh)

    def place(self, origin, right, up, front, w, d, h):
        x = BOX_P[None, :, 0:1] * (w[:, None, None] * right[:, None])
        y = BOX_P[None, :, 1:2] * (h[:, None, None] * up[:, None])
        z = BOX_P[None, :, 2:3] * (d[:, None, None] * front[:, None])
        self.pos.data[:] = (origin[:, None] + x + y + z).reshape(-1, 3)
        self.nrm.data[:] = (BOX_N[None, :, 0:1] * right[:, None] + BOX_N[None, :, 1:2] * up[:, None]
                            + BOX_N[None, :, 2:3] * front[:, None]).reshape(-1, 3)
        self.pos.update_full()
        self.nrm.update_full()

    def paint(self, layer, rgba):
        self.colors[layer].data[:] = rgba.reshape(-1, 4)
        self.colors[layer].update_full()


class Ribbon:
    """A V x U surface with a bright line along every row: landscape, silk or tube, as its points say."""

    def __init__(self, rows, cols):
        self.V, self.U = rows, cols
        n = rows * cols
        q = (np.arange(rows - 1)[:, None] * cols + np.arange(cols - 1)[None]).ravel()
        index = np.concatenate([np.stack([q, q + 1, q + cols], 1), np.stack([q + 1, q + cols + 1, q + cols], 1)])
        self.pos, self.col = zeros(n, 3), zeros(n, 4)
        geometry = gfx.Geometry(indices=index.astype(np.uint32), positions=self.pos, colors=self.col,
                                normals=up_normals(n))
        m = rows * (cols + 1)  # one NaN after each row lifts the pen
        self.lpos, self.lcol = zeros(m, 3), zeros(m, 4)
        self.lpos.data.reshape(rows, cols + 1, 3)[:, -1] = np.nan
        lines = gfx.Geometry(positions=self.lpos, colors=self.lcol)
        self.sheet, self.lines = [], []
        for flip in (1, -1):
            sheet = gfx.Mesh(geometry, basic(side="both"))
            line = gfx.Line(lines, additive(gfx.LineMaterial(thickness=2.2, color_mode="vertex", aa=False)))
            for obj, order, group in ((sheet, 0, self.sheet), (line, 4, self.lines)):
                obj.local.scale = (1, flip, 1)
                obj.render_order = order + (0 if flip > 0 else -10)
                group.append(obj)
        self.objects = self.sheet + self.lines

    def show(self, on, mirrored):
        for group in (self.sheet, self.lines):
            group[0].visible = on
            group[1].visible = on and mirrored

    def put(self, sheet, sheet_rgb, line, line_rgb):
        self.pos.data[:] = sheet.reshape(-1, 3)
        self.col.data[:, :3] = sheet_rgb.reshape(-1, 3)
        self.col.data[:, 3] = 1
        self.lpos.data.reshape(self.V, self.U + 1, 3)[:, :-1] = line
        c = self.lcol.data.reshape(self.V, self.U + 1, 4)
        c[:, :-1, :3] = line_rgb
        c[..., 3] = 1
        for buf in (self.pos, self.col, self.lpos, self.lcol):
            buf.update_full()
