"""Two things the concerts draw by the thousand, each in one draw call: people, and light in the air.

Both are posed by the graphics card. A person is fourteen short limbs whose joints follow the beat, so a full stadium
costs the player a few numbers per frame. Who somebody is, what they wear and how they dance follows from the style of
the venue and one random number; clothes, faces and alien skin are painted per pixel.
"""

from __future__ import annotations

import re

import numpy as np
import pygfx as gfx
import wgpu
from pygfx.renderers.wgpu import BaseShader, Binding, register_wgpu_render_function

LIMBS = 14  # two more for performers, who hold something
LAMPS, SPOTS = 3, 4
CROWD, DJ, SINGER, GUITAR, DRUMS, RIDER, SURFER, BALL = range(8)  # what a person does; the last is no person
RAVERS, ROCKERS, FANS, CAMPERS, TALL, BLOB, SQUID, IMP = range(8)  # a style: four kinds of people, four of aliens
BEAM, LASER, GLOW, FLAME, SMOKE, JET, PAPER, PLANET, PLASMA = range(9)  # what a light is


class CrowdMaterial(gfx.Material):
    uniform_type = dict(
        gfx.Material.uniform_type,
        clock="4xf4",  # beats, seconds, when the hands clap (0 open .. 1 together), strength of the last beat
        body="4xf4",  # bounce, jump, sway, headbang
        arms="4xf4",  # both up, one fist, clapping, phones
        band="4xf4",  # wristbands: colour, and how much of it
        eye="4xf4",  # and the bling
        dye="3*4xf4",  # the scheme's colours, for what people wear
        lamp_at=f"{LAMPS}*4xf4",  # position, and how fast it fades with distance
        lamp_rgb=f"{LAMPS}*4xf4",
        spot_at=f"{SPOTS}*4xf4",  # where beams land on the crowd: x, z, radius
        spot_rgb=f"{SPOTS}*4xf4",
    )

    def __init__(self, **kw):
        super().__init__(**kw)
        self._store.count = 1

    def put(self, **values):
        for key, value in values.items():
            self.uniform_buffer.data[key] = value
        self.uniform_buffer.update_full()

    @property
    def count(self):
        return self._store.count

    @count.setter
    def count(self, n):
        if n != self._store.count:
            self._store.count = n


class LightMaterial(CrowdMaterial):
    uniform_type = dict(gfx.Material.uniform_type, eye="4xf4", clock="4xf4")


class Crowd(gfx.WorldObject):
    """``n`` people: where each stands and how tall, then a random number, a role, a heading and a style."""

    def __init__(self, n, sides=5, rounded=False, limbs=LIMBS):
        self.sides, self.rounded, self.limbs = sides, rounded, limbs  # finer for those a camera comes close to
        self.at, self.who = (gfx.Buffer(np.zeros((n, 4), np.float32)) for _ in range(2))
        super().__init__(gfx.Geometry(places=self.at, who=self.who), CrowdMaterial(alpha_mode="solid"))


class Lights(gfx.WorldObject):
    """``n`` lights: a start and a width, an end and a width, a colour and a kind."""

    def __init__(self, n):
        self.a, self.b, self.c = (gfx.Buffer(np.zeros((n, 4), np.float32)) for _ in range(3))
        super().__init__(gfx.Geometry(starts=self.a, ends=self.b, colors=self.c),
                         LightMaterial(alpha_mode="add", depth_write=False))


class _Instanced(BaseShader):
    type = "render"
    corners = 6
    buffers = ()

    def get_bindings(self, wobject, shared, scene):
        found = [Binding("u_stdinfo", "buffer/uniform", shared.uniform_buffer),
                 Binding("u_wobject", "buffer/uniform", wobject.uniform_buffer),
                 Binding("u_material", "buffer/uniform", wobject.material.uniform_buffer)]
        for name, key in self.buffers:
            found.append(Binding(name, "buffer/read_only_storage", getattr(wobject.geometry, key), "VERTEX"))
        found = dict(enumerate(found))
        self.define_bindings(0, found)
        return {0: found}

    def get_pipeline_info(self, wobject, shared):
        return {"primitive_topology": wgpu.PrimitiveTopology.triangle_list, "cull_mode": wgpu.CullMode.none}

    def get_render_info(self, wobject, shared):
        return {"indices": (self.corners, wobject.material.count)}


HEAD = """
{$ include 'pygfx.std.wgsl' $}
struct VertexInput { @builtin(vertex_index) v: u32, @builtin(instance_index) n: u32, };
fn project(p: vec3<f32>) -> vec4<f32> {
    return u_stdinfo.projection_transform * u_stdinfo.cam_transform * u_wobject.world_transform * vec4<f32>(p, 1.0); }
fn rand(a: f32, b: f32) -> f32 { return fract(sin(a * 91.345 + b * 47.853) * 43758.5453); }
"""


@register_wgpu_render_function(Crowd, CrowdMaterial)
class CrowdShader(_Instanced):
    buffers = (("s_at", "places"), ("s_who", "who"))

    def __init__(self, wobject):
        super().__init__(wobject)
        self["sides"], self["per"] = wobject.sides, 24 if wobject.rounded else 12
        self.corners = self["sides"] * self["per"] * wobject.limbs

    def get_code(self):
        return HEAD + POSE + LIMB + DRESS + PERSON


# Model space: feet at 0, the top of the head near 1, looking along +z, its left hand at +x.
POSE = """
struct Arm { elbow: vec3<f32>, hand: vec3<f32>, };
struct Pose { hip: vec3<f32>, neck: vec3<f32>, crown: vec3<f32>, beat: f32, down: f32, sway: f32, nod: f32, air: f32,
              lift: f32, phone: f32, up: f32, };
struct Limb { a: vec3<f32>, b: vec3<f32>, ra: f32, rb: f32, flatness: f32, tip: f32, stuff: i32, };

fn two(a: Arm, b: Arm, k: f32) -> Arm { return Arm(mix(a.elbow, b.elbow, k), mix(a.hand, b.hand, k)); }
fn joins(share: f32, r: f32) -> f32 { return smoothstep(r - 0.06, r + 0.06, share * 1.12 - 0.06); }

fn pose(at: vec3<f32>, seed: f32, role: i32, style: i32) -> Pose {
    var q: Pose;
    let folk = min(style, 4);
    let alien = style > 3;
    let crowd = role == 0 || role > 4;
    let time = u_material.clock.y;
    let own = 0.75 + 0.5 * rand(seed, 3.0);
    // a club is loose, a rock crowd looser, a stadium moves as one, and on the far planet a beat travels outward
    var loose = array<f32, 5>(0.17, 0.22, 0.05, 0.13, 0.04);
    var steps = array<f32, 5>(0.050, 0.012, 0.018, 0.036, 0.020);
    q.beat = u_material.clock.x + (rand(seed, 1.0) - 0.5) * loose[folk];
    if (alien && crowd) { q.beat -= length(at.xz - vec2<f32>(0.0, -5.5)) * 0.06; }
    q.down = 0.5 + 0.5 * cos(q.beat * 2.0 * PI);
    let jumps = select(0.0, joins(u_material.body.y, rand(seed, 2.0)), crowd && role != 6);
    let leap = select(abs(sin(q.beat * PI)) * 0.17, abs(sin(q.beat * PI * 0.5)) * 0.36, alien);  // there is less gravity there
    q.air = jumps * leap * own;
    let dip = u_material.body.x * q.down * 0.05 * own * (1.0 - jumps * 0.5);
    let groove = select(0.0, u_material.body.x * (1.0 - jumps), crowd);
    q.lift = groove * sin(q.beat * PI);
    let step = q.lift * steps[folk];
    q.sway = u_material.body.z * sin(q.beat * PI * 0.5 + at.x * 0.10) * select(0.085, 0.13, alien) + 0.012 * sin(time * 0.9 * own + seed * 40.0);
    q.phone = select(0.0, joins(u_material.arms.w, rand(seed, 9.0)), crowd && !alien);
    q.up = select(0.0, joins(u_material.arms.x + select(0.0, u_material.arms.w, alien), rand(seed, 5.0)), crowd);
    var bend = u_material.body.w * q.down * 0.55 * own * step_(0.25, rand(seed, 4.0));
    if (folk == 0) { bend += 0.10 * groove * q.down; }
    if (role == 1) { bend = 0.10 + 0.16 * q.down; }
    if (role == 2) { bend = -0.06 + 0.10 * sin(q.beat * PI * 0.25); }
    if (role == 3) { bend = 0.06 + bend * 0.8; }
    if (role == 4) { bend = 0.12 + 0.10 * q.down; }
    if (role == 6) { bend = 0.0; }
    var high = 0.50; var back = 0.30; var head = 0.10;
    if (style == 4) { head = 0.16; }
    if (style == 5) { high = 0.17; back = 0.31 - 0.05 * q.down * u_material.body.x; head = 0.25 + 0.04 * q.down; bend *= 0.3; }
    if (style == 6) { high = 0.50 + 0.03 * sin(time * 1.3 + seed * 30.0); bend *= 0.6; }
    if (style == 7) { high = 0.40; back = 0.27; head = 0.14; }
    if (role == 4) { high *= 0.8; }
    q.hip = vec3<f32>(q.sway * 0.4 + step, high - dip + q.air, 0.0);
    if (role == 5) { q.hip = vec3<f32>(q.sway * 0.7, 0.05 - dip + q.air, -0.03); }
    q.neck = q.hip + vec3<f32>(q.sway * 0.6 - step * 0.5, back * cos(bend), back * sin(bend));
    q.nod = bend * 1.5;
    q.crown = q.neck + vec3<f32>(q.sway * 0.15 - step * 0.2, head * cos(q.nod), head * sin(q.nod));
    return q;
}
fn step_(a: f32, b: f32) -> f32 { return select(0.0, 1.0, b >= a); }

fn reach(q: Pose, s: f32, seed: f32, role: i32, style: i32) -> Arm {
    let time = u_material.clock.y;
    let beat = q.beat; let down = q.down; let sway = q.sway;
    let crowd = role == 0 || role > 4;
    let alien = style > 3;
    var wide = 0.108;
    if (style == 4) { wide = 0.078; }
    if (style == 5) { wide = 0.150; }
    if (style == 6) { wide = 0.070; }
    if (style == 7) { wide = 0.085; }
    let shoulder = q.neck + vec3<f32>(s * wide, -0.045, 0.0);
    // dancing, elbows low
    var arm = Arm(shoulder + vec3<f32>(s * 0.06, -0.14, 0.03), vec3<f32>(0.0));
    arm.hand = arm.elbow + vec3<f32>(-s * 0.03, 0.05 + 0.05 * sin(beat * 2.0 * PI + s), 0.13);
    if (crowd) {
        let own = rand(seed, 21.0);
        if (style == 0 && own > 0.35) {  // the club: rolling forearms, or an arm that swings over the head
            let turn = beat * PI + s * 1.3;
            let roll = Arm(shoulder + vec3<f32>(s * 0.09, -0.07, 0.06), vec3<f32>(q.neck.x + s * 0.05 + 0.05 * cos(turn), q.neck.y - 0.02 + 0.07 * sin(turn), q.neck.z + 0.19));
            arm = two(arm, roll, u_material.body.x);
            if (own > 0.68 && (s > 0.0) == (rand(seed, 23.0) > 0.5)) {
                let arc = 0.9 * sin(beat * PI * 0.5 + seed * 6.0);
                arm = two(arm, Arm(shoulder + vec3<f32>(s * 0.06 + 0.05 * arc, 0.12, 0.04), shoulder + vec3<f32>(0.19 * sin(arc), 0.14 + 0.16 * cos(arc), 0.07)), u_material.body.x);
            }
        }
        if (style == 1 && own > 0.80) {  // a guitar that is not there
            if (s < 0.0) { arm = Arm(shoulder + vec3<f32>(-0.09, -0.14, 0.03), q.hip + vec3<f32>(-0.05, 0.06 + 0.06 * sin(beat * 4.0 * PI), 0.17)); }
            else { arm = Arm(shoulder + vec3<f32>(0.11, -0.13, 0.07), q.hip + vec3<f32>(0.25 + 0.05 * sin(beat * PI), 0.16, 0.17)); }
        } else if (style == 1) {  // fists at the side
            arm = Arm(shoulder + vec3<f32>(s * 0.05, -0.15, 0.0), shoulder + vec3<f32>(s * 0.06, -0.26 + 0.05 * down, 0.07 + 0.04 * down));
        }
        if (style == 3) {  // in a field there is room to fling them about
            let turn = beat * PI * 0.5 + s * 0.8 + seed * 20.0;
            let swirl = Arm(shoulder + vec3<f32>(s * 0.11, -0.02 + 0.04 * sin(turn), 0.05), shoulder + vec3<f32>(s * (0.13 + 0.06 * cos(turn)), 0.08 + 0.10 * sin(turn), 0.14));
            arm = two(arm, swirl, u_material.body.x * step_(0.4, own));
        }
        let wave = vec3<f32>(sway * 1.2 + 0.02 * sin(time * 3.0 + seed * 50.0), 0.0, 0.0);
        let high = Arm(shoulder + vec3<f32>(s * 0.055, 0.13, 0.03) + wave * 0.4, shoulder + vec3<f32>(s * 0.06, 0.31 - 0.03 * down, 0.05) + wave);
        arm = two(arm, high, q.up);
        let punch = 1.0 - fract(beat);
        let one = select(0.0, 1.0, (rand(seed, 6.0) > 0.35) == (s < 0.0));
        let fist = Arm(shoulder + vec3<f32>(s * 0.05, 0.08 + 0.05 * punch, 0.07), shoulder + vec3<f32>(s * 0.03, 0.17 + 0.16 * punch * punch, 0.08));
        arm = two(arm, fist, joins(u_material.arms.y, rand(seed, 7.0)) * one);
        let apart = (1.0 - u_material.clock.z) * (0.10 + 0.05 * own);
        let clap = Arm(shoulder + vec3<f32>(s * (0.02 + apart * 0.5), 0.11, 0.09), vec3<f32>(q.neck.x + s * (0.014 + apart), q.neck.y + 0.25, q.neck.z + 0.11));
        arm = two(arm, clap, joins(u_material.arms.z, rand(seed, 8.0)));
        let film = Arm(shoulder + vec3<f32>(s * 0.03, 0.05, 0.11), vec3<f32>(q.neck.x - 0.05 + sway, q.neck.y + 0.26, q.neck.z + 0.15));
        arm = two(arm, film, q.phone * select(0.0, 1.0, s < 0.0));
        if (role == 6) {  // carried over the heads, arms wide
            arm = Arm(shoulder + vec3<f32>(s * 0.12, 0.08, 0.04), shoulder + vec3<f32>(s * 0.19, 0.20 + 0.03 * sin(time * 5.0 + s), 0.10));
        }
    } else if (role == 1) {  // one hand on the mixer, the other with the crowd
        let turn = select(-1.0, 1.0, fract(beat / 32.0) > 0.5);
        let mixing = Arm(shoulder + vec3<f32>(s * 0.05, -0.13, 0.10), vec3<f32>(s * 0.13 + 0.02 * sin(beat * PI), 0.60, 0.27));
        let up = Arm(shoulder + vec3<f32>(s * 0.07, 0.12, 0.04), shoulder + vec3<f32>(s * 0.05, 0.27 - 0.07 * down, 0.10));
        arm = two(mixing, up, select(0.0, smoothstep(0.1, 0.5, u_material.arms.x + u_material.arms.y), s == turn));
    } else if (role == 2) {  // the microphone, and an arm for the last row
        if (s < 0.0) {
            arm = Arm(shoulder + vec3<f32>(-0.07, -0.10, 0.08), q.crown + vec3<f32>(-0.01, -0.045, 0.085));
        } else {
            let lift = smoothstep(-0.3, 0.5, sin(beat * PI * 0.125) + u_material.arms.x * 0.6);
            arm = two(Arm(shoulder + vec3<f32>(0.09, -0.12, 0.03), shoulder + vec3<f32>(0.20, -0.14, 0.14)),
                      Arm(shoulder + vec3<f32>(0.08, 0.13, 0.02), shoulder + vec3<f32>(0.08, 0.31, 0.03)), lift);
        }
    } else if (role == 3) {  // playing: one hand strums, the other runs along the neck
        if (s < 0.0) {
            arm = Arm(shoulder + vec3<f32>(-0.09, -0.14, 0.03), q.hip + vec3<f32>(-0.05, 0.05 + 0.05 * sin(beat * 4.0 * PI), 0.17));
        } else {
            let fret = 0.5 + 0.5 * sin(beat * PI * 0.5 + seed * 9.0);
            arm = Arm(shoulder + vec3<f32>(0.11, -0.13, 0.07), q.hip + mix(vec3<f32>(0.17, 0.12, 0.17), vec3<f32>(0.31, 0.18, 0.17), fret));
        }
    } else {  // drumming: eighths with one hand, the backbeat with the other
        let stroke = select(max(0.0, cos(beat * 2.0 * PI)), max(0.0, cos(beat * PI)), s < 0.0);
        arm = Arm(shoulder + vec3<f32>(s * 0.10, -0.09 + 0.10 * (1.0 - stroke), 0.08), q.hip + vec3<f32>(s * 0.14, 0.17 + 0.20 * (1.0 - stroke), 0.27));
    }
    if (alien && crowd) {  // no bones
        let w = time * 2.4 + seed * 40.0 + s * 1.2;
        arm.elbow += vec3<f32>(0.022 * sin(w), 0.0, 0.0);
        arm.hand += vec3<f32>(0.045 * sin(w - 1.1), 0.02 * cos(w), 0.0);
    }
    return arm;
}
"""

# What a limb is made of decides how it is painted.
STUFF = ("SHIRT FACE THIGH SHIN SLEEVE FOREARM HAIR GLOW PHONE CUP HAT SKIRT SCARF HIDE EYE EYEBALL BALL AXE WOOD STEEL FLOWERS LAMP "
         "MOHAWK").split()

LIMB = """
fn none() -> Limb { return Limb(vec3<f32>(0.0), vec3<f32>(0.0), 0.0, 0.0, 1.0, 1.0, 0); }

fn leg(q: Pose, s: f32, upper: bool, role: i32, size: f32) -> Limb {
    var foot = vec3<f32>(s * 0.075, 0.03 + q.air * 0.85 + 0.055 * max(0.0, s * q.lift), 0.0);
    if (role == 3) { foot = vec3<f32>(s * 0.15, 0.03, s * 0.05); }
    if (role == 2) { foot = vec3<f32>(s * 0.11, 0.03, s * 0.06); }
    if (role == 4) { foot = vec3<f32>(s * 0.16, 0.05, 0.26); }
    let top = q.hip + vec3<f32>(s * 0.045, -0.015, 0.0);
    var knee = vec3<f32>(0.0);
    if (role == 5) {  // round somebody's neck
        knee = top + vec3<f32>(s * 0.045, 0.0, 0.17);
        foot = knee + vec3<f32>(-s * 0.02, -0.22, -0.01);
    } else {
        let half = 0.5 * distance(top, foot);
        knee = mix(top, foot, 0.5) + vec3<f32>(s * 0.008, 0.0, sqrt(max(0.0, size * size - half * half)));
    }
    if (upper) { return Limb(knee, top, 0.044, 0.064, 1.0, 1.0, THIGH); }
    return Limb(foot, knee, 0.034, 0.044, 1.0, 1.0, SHIN);
}

fn human(part: i32, q: Pose, seed: f32, role: i32, style: i32) -> Limb {
    let fat = 0.90 + 0.35 * pow(rand(seed, 24.0), 2.0);
    if (part == 0) { return Limb(q.hip - vec3<f32>(0.0, 0.01, 0.0), q.neck - vec3<f32>(0.0, 0.035, 0.0), 0.076 * fat, 0.100 * (0.5 + 0.5 * fat), 0.62, 1.0, SHIRT); }
    if (part == 1) { return Limb(q.crown - vec3<f32>(0.0, 0.016, 0.0), q.crown + vec3<f32>(0.0, 0.024, 0.004), 0.048, 0.054, 1.05, 1.0, FACE); }
    if (part == 6 || part == 7) { return leg(q, select(-1.0, 1.0, part == 6), true, role, 0.243); }
    if (part == 10 || part == 11) { return leg(q, select(-1.0, 1.0, part == 10), false, role, 0.243); }
    if (part < 6) {
        let s = select(-1.0, 1.0, part == 2 || part == 4);
        let arm = reach(q, s, seed, role, style);
        if (part < 4) { return Limb(q.neck + vec3<f32>(s * 0.108, -0.045, 0.0), arm.elbow, 0.036, 0.028, 1.0, 1.0, SLEEVE); }
        return Limb(arm.elbow, arm.hand, 0.026, 0.023, 1.0, 1.0, FOREARM);
    }
    let down = vec3<f32>(0.0, -cos(q.nod), -sin(q.nod)); let back = vec3<f32>(0.0, sin(q.nod), -cos(q.nod));  // of the head
    let pick = rand(seed, 16.0); let held = rand(seed, 22.0); let worn = rand(seed, 25.0);
    if (part == 8) {  // in the hand
        if (q.phone > 0.5) {
            let hand = vec3<f32>(q.neck.x - 0.05 + q.sway, q.neck.y + 0.30, q.neck.z + 0.15);
            let k = q.phone * 2.0 - 1.0;
            return Limb(hand - vec3<f32>(0.022, 0.0, 0.0), hand + vec3<f32>(0.022, 0.0, 0.0), 0.026 * k, 0.026 * k, 0.25, 1.0, PHONE);
        }
        if (role != 0 && role != 5) { return none(); }
        let k = 1.0 - q.phone * 2.0;
        let arm = reach(q, select(-1.0, 1.0, style == 0), seed, role, style);
        var sticks = array<f32, 4>(0.24, 0.0, 0.0, 0.16); var cups = array<f32, 4>(0.32, 0.14, 0.05, 0.30);
        if (held < sticks[style]) { return Limb(arm.hand - vec3<f32>(0.0, 0.03, 0.0), arm.hand + vec3<f32>(q.sway * 0.5, 0.12, 0.03), 0.0095 * k, 0.0095 * k, 1.0, 1.0, GLOW); }
        if (held < cups[style]) { return Limb(arm.hand + vec3<f32>(0.0, -0.02, 0.015), arm.hand + vec3<f32>(0.0, 0.045, 0.015), 0.017 * k, 0.023 * k, 1.0, 0.1, CUP); }
        return none();
    }
    if (part == 9) {
        var long = array<f32, 4>(0.26, 0.64, 0.24, 0.42); var tail = array<f32, 4>(0.46, 0.68, 0.36, 0.56); var round = array<f32, 4>(0.62, 0.70, 0.40, 0.64);
        if (pick < long[style]) {  // it hangs, and flies when the head does
            let lag = u_material.body.w * (0.5 + 0.5 * cos((q.beat - 0.17) * 2.0 * PI));
            let a = -0.30 + lag * 2.3 * step_(0.25, rand(seed, 4.0));
            let long_ = 0.15 + 0.07 * rand(seed, 26.0);
            return Limb(q.crown + back * 0.027 - down * 0.014, q.crown + vec3<f32>(-q.lift * 0.02, -long_ * cos(a), -0.012 + long_ * sin(a)), 0.053, 0.032, 1.0, 1.0, HAIR);
        }
        if (pick < tail[style]) { return Limb(q.crown + back * 0.05 - down * 0.03, q.crown + back * 0.085 + down * 0.10 + vec3<f32>(q.lift * 0.05, 0.0, 0.0), 0.022, 0.012, 1.0, 1.0, HAIR); }
        if (pick < round[style]) { return Limb(q.crown + back * 0.030 - down * 0.020, q.crown + back * 0.024 - down * 0.045, 0.062, 0.070, 1.0, 1.0, HAIR); }
        if (pick < round[style] + 0.08) { return Limb(q.crown - down * 0.07 + back * 0.015, q.crown - down * 0.085 + back * 0.018, 0.024, 0.024, 1.0, 1.0, HAIR); }
        return none();
    }
    if (part == 12) {  // on the head
        let top = q.crown - down * 0.045;
        if (role == 1 && style != 1) { return Limb(q.crown + vec3<f32>(-0.058, 0.0, 0.0), q.crown + vec3<f32>(0.058, 0.0, 0.0), 0.026, 0.026, 1.0, 0.3, STEEL); }
        if (style == 0) {
            if (worn < 0.20) { return Limb(top - down * 0.015, top + down * 0.022, 0.050, 0.072, 1.0, 0.25, HAT); }
            if (worn < 0.36) { return Limb(q.crown - back * 0.046 - vec3<f32>(0.036, 0.0, 0.0) - down * 0.008, q.crown - back * 0.046 + vec3<f32>(0.036, 0.0, 0.0) - down * 0.008, 0.013, 0.013, 1.0, 1.0, GLOW); }
        } else if (style == 1) {
            if (worn < 0.12) { return Limb(q.crown + back * 0.045 - down * 0.055, q.crown - back * 0.035 - down * 0.075, 0.034, 0.034, 0.22, 1.0, MOHAWK); }
            if (worn < 0.24) { return Limb(q.crown - down * 0.022, q.crown - down * 0.040, 0.058, 0.056, 1.05, 0.2, SCARF); }
        } else if (style == 2) {
            if (worn < 0.26) { return Limb(q.crown - down * 0.032 + back * 0.008, q.crown - down * 0.032 - back * 0.075, 0.056, 0.030, 0.55, 0.3, HAT); }
            if (worn < 0.42) { return Limb(q.crown - down * 0.022, q.crown - down * 0.060, 0.059, 0.040, 1.05, 0.7, HAT); }
        } else {
            if (worn < 0.20) { return Limb(top - down * 0.004, top + down * 0.006, 0.104, 0.108, 1.0, 0.28, HAT); }
            if (worn < 0.30) { return Limb(top - down * 0.015, top + down * 0.022, 0.050, 0.072, 1.0, 0.25, HAT); }
            if (worn < 0.46) { return Limb(q.crown - down * 0.018, q.crown - down * 0.034, 0.062, 0.062, 1.05, 0.15, FLOWERS); }
        }
        return none();
    }
    if (part == 13) {
        let lower = rand(seed, 27.0);
        if (style == 2 && lower < 0.34) {  // a scarf: round the neck, or held up between both hands
            let left = reach(q, 1.0, seed, role, style); let right = reach(q, -1.0, seed, role, style);
            if (q.up > 0.5 && q.phone < 0.5) { return Limb(right.hand - vec3<f32>(0.03, 0.0, 0.0), left.hand + vec3<f32>(0.03, 0.0, 0.0), 0.030, 0.030, 0.25, 0.2, SCARF); }
            return Limb(q.neck - vec3<f32>(0.0, 0.012, 0.0), q.neck + vec3<f32>(0.0, 0.020, 0.0), 0.068, 0.056, 1.0, 0.3, SCARF);
        }
        if ((style == 0 && lower < 0.24) || (style == 3 && lower < 0.30)) {
            return Limb(q.hip + vec3<f32>(q.lift * 0.03, -0.15, 0.0), q.hip + vec3<f32>(0.0, 0.05, 0.0), 0.128, 0.070, 0.85, 0.05, SKIRT);
        }
        if (style == 1 && lower < 0.16) { return Limb(q.hip + vec3<f32>(0.0, -0.10, -0.02), q.hip + vec3<f32>(0.0, 0.03, 0.0), 0.094, 0.082, 0.7, 0.1, SKIRT); }  // a shirt round the waist
        return none();
    }
    return none();
}

fn alien(part: i32, q: Pose, seed: f32, role: i32, style: i32) -> Limb {
    let time = u_material.clock.y;
    let s = select(-1.0, 1.0, part % 2 == 0);
    if (part > 1 && part < 6) {
        let side = select(-1.0, 1.0, part == 2 || part == 4);
        let arm = reach(q, side, seed, role, style);
        var wide = array<f32, 4>(0.078, 0.150, 0.070, 0.085); var thick = array<f32, 4>(0.020, 0.032, 0.026, 0.024);
        let t = thick[style - 4];
        if (part < 4) { return Limb(q.neck + vec3<f32>(side * wide[style - 4], -0.045, 0.0), arm.elbow, t * 1.2, t, 1.0, 1.0, HIDE); }
        return Limb(arm.elbow, arm.hand, t, t * select(1.25, 0.5, style == 6), 1.0, 1.0, HIDE);
    }
    if (style == 4) {  // tall, thin and large-eyed, in a robe
        if (part == 0) { return Limb(q.hip, q.neck - vec3<f32>(0.0, 0.03, 0.0), 0.052, 0.070, 0.7, 1.0, HIDE); }
        if (part == 1) { return Limb(q.crown - vec3<f32>(0.0, 0.040, -0.012), q.crown + vec3<f32>(0.0, 0.050, -0.010), 0.040, 0.086, 1.0, 1.0, HIDE); }
        if (part == 8 || part == 9) { return Limb(q.crown + vec3<f32>(s * 0.022, -0.012, 0.058), q.crown + vec3<f32>(s * 0.058, 0.030, 0.052), 0.016, 0.024, 0.8, 1.0, EYE); }
        if (part == 12) { return Limb(q.neck - vec3<f32>(0.0, 0.04, 0.0), q.crown - vec3<f32>(0.0, 0.03, 0.0), 0.026, 0.022, 1.0, 1.0, HIDE); }
        if (part == 13) { return Limb(vec3<f32>(q.hip.x * 0.4, 0.05 + q.air, 0.0), q.hip + vec3<f32>(0.0, 0.08, 0.0), 0.120, 0.058, 0.9, 0.05, SKIRT); }
        return none();
    }
    if (style == 5) {  // a ball of a body that squashes on the beat, and one eye on a stalk
        let squash = 1.0 + 0.16 * q.down * u_material.body.x;
        if (part == 0) { return Limb(q.hip + vec3<f32>(0.0, 0.05, 0.0), q.neck - vec3<f32>(0.0, 0.06, 0.0), 0.185 * squash, 0.140, 0.95, 1.0, HIDE); }
        if (part == 12) { return Limb(q.neck, q.crown, 0.045, 0.026, 1.0, 1.0, HIDE); }
        if (part == 1) { return Limb(q.crown, q.crown + vec3<f32>(0.0, 0.012, 0.0), 0.080, 0.080, 1.0, 1.0, EYEBALL); }
        if (part == 6 || part == 7) { return Limb(vec3<f32>(s * 0.10, 0.035 + q.air + 0.05 * max(0.0, s * q.lift), 0.05), q.hip + vec3<f32>(s * 0.08, 0.0, 0.0), 0.050, 0.050, 1.0, 1.0, HIDE); }
        if (part == 8 || part == 9) { return Limb(q.neck + vec3<f32>(s * 0.07, 0.02, 0.0), q.neck + vec3<f32>(s * 0.13, 0.13 + 0.02 * q.down, -0.03), 0.020, 0.006, 1.0, 1.0, LAMP); }
        return none();
    }
    if (style == 6) {  // it hovers; what hangs below it trails behind the beat
        if (part == 0) { return Limb(q.hip, q.neck, 0.056, 0.076, 0.9, 1.0, HIDE); }
        if (part == 1) { return Limb(q.crown - vec3<f32>(0.0, 0.03, 0.0), q.crown + vec3<f32>(-q.sway * 0.8, 0.15, -0.06), 0.088, 0.044, 1.0, 1.0, HIDE); }
        if (part == 8 || part == 9) { return Limb(q.crown + vec3<f32>(s * 0.050, -0.02, 0.072), q.crown + vec3<f32>(s * 0.056, 0.005, 0.068), 0.020, 0.020, 1.0, 1.0, LAMP); }
        var n = f32(part - 6); if (part > 9) { n = f32(part - 8); }
        if (part > 11) { n = f32(part - 12) * 3.0 + 0.5; }
        let a = n / 4.0 * 2.0 * PI + 0.6; let w = time * 1.9 + seed * 30.0 + n * 1.7;
        let out = vec3<f32>(cos(a), 0.0, sin(a));
        if (part > 11) { return Limb(q.neck + vec3<f32>(s * 0.06, -0.08, 0.02), q.neck + vec3<f32>(s * (0.24 + 0.03 * sin(w)), 0.02 + 0.07 * sin(w + 1.0), 0.07), 0.030, 0.012, 1.0, 1.0, HIDE); }
        return Limb(q.hip + out * 0.02, vec3<f32>(q.hip.x - q.sway, 0.08 + q.air * 0.8, 0.0) + out * (0.09 + 0.03 * sin(w)) + vec3<f32>(0.0, 0.05 * sin(w + 1.3), 0.0), 0.044, 0.014, 1.0, 1.0, HIDE);
    }
    // small, with ears and two lamps on its head
    if (part == 0) { return Limb(q.hip, q.neck - vec3<f32>(0.0, 0.05, 0.0), 0.092, 0.074, 0.85, 1.0, HIDE); }
    if (part == 1) { return Limb(q.crown - vec3<f32>(0.0, 0.01, 0.0), q.crown + vec3<f32>(0.0, 0.03, 0.0), 0.096, 0.088, 0.95, 1.0, HIDE); }
    if (part == 6 || part == 7) { return leg(q, s, true, role, 0.195); }
    if (part == 10 || part == 11) { return leg(q, s, false, role, 0.195); }
    let tip = q.crown + vec3<f32>(s * (0.085 + 0.02 * q.down) - q.sway * 0.6, 0.25 - 0.03 * q.down, 0.02);
    if (part == 12 || part == 13) { return Limb(q.crown + vec3<f32>(s * 0.04, 0.07, 0.0), tip, 0.012, 0.006, 1.0, 1.0, HIDE); }
    if (part == 8 || part == 9) { return Limb(tip, tip + vec3<f32>(0.0, 0.006, 0.0), 0.024, 0.024, 1.0, 1.0, LAMP); }
    return none();
}

fn held(part: i32, q: Pose, role: i32) -> Limb {  // what the performers play
    if (role == 2) {
        let hand = q.crown + vec3<f32>(-0.01, -0.045, 0.085);
        if (part == 14) { return Limb(hand, q.crown + vec3<f32>(0.0, -0.01, 0.055), 0.010, 0.016, 1.0, 1.0, STEEL); }
        return Limb(hand + vec3<f32>(-0.10, -0.42, 0.14), hand, 0.006, 0.006, 1.0, 1.0, STEEL);
    }
    if (role == 3) {
        if (part == 14) { return Limb(q.hip + vec3<f32>(-0.09, 0.01, 0.13), q.hip + vec3<f32>(0.03, 0.06, 0.13), 0.085, 0.060, 0.30, 1.0, AXE); }
        return Limb(q.hip + vec3<f32>(0.03, 0.06, 0.15), q.hip + vec3<f32>(0.38, 0.21, 0.15), 0.014, 0.016, 0.7, 1.0, WOOD);
    }
    if (role == 4) {
        let left = part == 14;
        let side = select(-1.0, 1.0, left);
        let stroke = select(max(0.0, cos(q.beat * PI)), max(0.0, cos(q.beat * 2.0 * PI)), left);
        let hand = q.hip + vec3<f32>(side * 0.14, 0.17 + 0.20 * (1.0 - stroke), 0.27);
        return Limb(hand, hand + vec3<f32>(-side * 0.04, 0.10 - 0.16 * stroke, 0.17), 0.007, 0.006, 1.0, 1.0, WOOD);
    }
    return none();
}
"""

DRESS = """
struct Cloth { rgb: vec3<f32>, glow: vec3<f32>, gloss: f32, };

fn hue(h: f32) -> vec3<f32> { let c = 0.5 + 0.5 * cos(2.0 * PI * (h + vec3<f32>(0.0, 0.67, 0.33))); return c * c; }
fn flesh(seed: f32) -> vec3<f32> { return mix(vec3<f32>(0.66, 0.42, 0.31), vec3<f32>(0.14, 0.075, 0.048), pow(rand(seed, 13.0), 1.4)); }
fn mane(seed: f32, style: i32) -> vec3<f32> {
    let r = rand(seed, 28.0);
    var c = vec3<f32>(0.035, 0.022, 0.016);
    if (r > 0.40) { c = vec3<f32>(0.13, 0.065, 0.03); }
    if (r > 0.62) { c = vec3<f32>(0.46, 0.30, 0.12); }
    if (r > 0.76) { c = vec3<f32>(0.30, 0.07, 0.025); }
    if (r > 0.84 && style != 2) { c = u_material.dye[i32(r * 97.0) % 3].rgb * 0.55 + 0.02; }
    return c;
}
fn badge(at: vec2<f32>, seed: f32) -> f32 {  // a small figure, alike left and right; nobody has the same
    let cell = floor(vec2<f32>(abs(at.x) * 7.0, at.y * 15.0));
    return step(0.48, rand(seed + cell.x * 0.137, cell.y * 0.731 + 3.0)); }

fn shirt(seed: f32, style: i32, l: vec3<f32>, along: f32, side: f32) -> Cloth {
    let r = rand(seed, 12.0); let pick = rand(seed, 29.0); let bling = u_material.eye.w;
    let dye = u_material.dye[i32(pick * 2.999)].rgb;
    var c = Cloth(vec3<f32>(0.03), vec3<f32>(0.0), 0.0);
    if (style == 0) {
        if (r > 0.30) { c.rgb = vec3<f32>(0.66, 0.68, 0.80); c.glow = vec3<f32>(0.030, 0.018, 0.075); }  // white under black light
        if (r > 0.46) { c.rgb = dye * 0.62 + 0.02; }
        if (r > 0.68) {  // sequins
            let cell = floor(vec2<f32>(atan2(l.x, l.z) * 5.0, along * 13.0));
            let own = rand(cell.x * 0.173 + seed, cell.y * 0.619);
            let flash = pow(0.5 + 0.5 * sin(own * 60.0 + u_material.clock.x * PI * (0.5 + own)), 14.0);
            c.rgb = mix(vec3<f32>(0.55, 0.57, 0.62), vec3<f32>(0.75, 0.48, 0.14), step(0.5, pick)) * (0.25 + 0.75 * own);
            c.glow = (0.3 + 0.7 * c.rgb) * flash * (0.25 + 1.3 * bling); c.gloss = 0.8;
        }
        if (r > 0.84) { c.rgb = vec3<f32>(0.09, 0.025, 0.13); }
        if (rand(seed, 17.0) < 0.42 && along < 0.34) { c = Cloth(flesh(seed), vec3<f32>(0.0), 0.0); }
        if (rand(seed, 18.0) < 0.38) {  // piping that lights up on the beat
            let line = max(smoothstep(0.04, 0.015, abs(along - 0.83)), max(smoothstep(0.04, 0.015, abs(along - 0.44)), smoothstep(0.10, 0.05, abs(abs(l.x) - 0.62)) * step(0.44, along)));
            c.glow += u_material.dye[i32(rand(seed, 30.0) * 2.999)].rgb * line * (0.25 + 1.5 * u_material.clock.w) * (0.2 + bling);
        }
    } else if (style == 1) {
        let print = vec2<f32>(l.x, along);
        let box = step(abs(l.x), 0.56) * step(0.36, along) * step(along, 0.84);
        var ink = vec3<f32>(0.62, 0.60, 0.55);
        if (pick > 0.4) { ink = vec3<f32>(0.55, 0.03, 0.02); }
        if (pick > 0.7) { ink = vec3<f32>(0.66, 0.36, 0.04); }
        c.rgb = mix(vec3<f32>(0.034, 0.034, 0.040), ink, box * badge(print, seed) * step(0.22, rand(seed, 30.0)));
        if (r > 0.56) { c.rgb = vec3<f32>(0.020); c.gloss = 0.7; }  // leather
        if (r > 0.66) {  // a denim vest over a black shirt, with a patch on the back
            c = Cloth(vec3<f32>(0.075, 0.125, 0.26) * (0.8 + 0.4 * step(0.5, fract(along * 14.0))), vec3<f32>(0.0), 0.0);
            if (l.z > 0.0 && abs(l.x) < 0.34) { c.rgb = vec3<f32>(0.02); }
            if (l.z < 0.0) { c.rgb = mix(c.rgb, ink, box * badge(print, seed)); }
        }
        if (r > 0.82) { c.rgb = vec3<f32>(0.40, 0.025, 0.02) * (0.25 + 0.75 * step(0.5, fract(along * 4.5))) * (0.3 + 0.7 * step(0.5, fract(atan2(l.x, l.z) * 2.2))); }
        if (r > 0.92) { c.rgb = flesh(seed); }
    } else if (style == 2) {  // two halves of a stadium, each in its colours
        let left = side < 0.5;
        let own = u_material.dye[select(2, 0, left)].rgb; let trim = select(vec3<f32>(0.66), vec3<f32>(0.03), left);
        let band = select(step(0.5, fract(l.x * 1.6 + 0.25)), step(0.5, fract(along * 2.6)), left);
        c.rgb = mix(own * 0.72 + 0.02, trim, band);
        if (r > 0.70) { c.rgb = own * 0.72 + 0.02; if (abs(l.x) < 0.26 && along > 0.40 && along < 0.82 && l.z < 0.0) { c.rgb = trim; } }
        if (r > 0.86) { c.rgb = vec3<f32>(0.035, 0.04, 0.06); }
        if (r > 0.95) { c.rgb = vec3<f32>(0.60); }
    } else {  // as many colours as there are people
        c.rgb = hue(pick) * 0.62 + 0.03;
        if (r > 0.34) {  // tie-dye
            let a = atan2(l.x, along * 2.0 - 1.1); let q = length(vec2<f32>(l.x, along * 2.0 - 1.1));
            c.rgb = (hue(pick + q * 0.5 + a * 0.16) * 0.70 + 0.05) * (0.55 + 0.45 * step(0.0, sin(a * 6.0 + q * 7.0)));
        }
        if (r > 0.50) { c.rgb = mix(vec3<f32>(0.66, 0.62, 0.52), hue(pick) * 0.5, step(0.62, fract(along * 4.0))); }
        if (r > 0.64) { c.rgb = mix(flesh(seed), hue(pick) * 0.65 + 0.03, step(0.62, along) * step(along, 0.86)); }
        if (r > 0.80) { c.rgb = flesh(seed); }
        if (r > 0.91) { c.rgb = hue(pick) * 0.7 + 0.05; }  // dressed as an animal from head to foot
    }
    return c;
}

fn dress(stuff: i32, style: i32, role: i32, seed: f32, l: vec3<f32>, along: f32, side: f32) -> Cloth {
    let bling = u_material.eye.w; let kick = u_material.clock.w;
    var c = Cloth(vec3<f32>(0.03), vec3<f32>(0.0), 0.0);
    let own = shirt(seed, style, l, along, side);
    let suit = style == 3 && rand(seed, 12.0) > 0.91;
    let ink = u_material.dye[i32(rand(seed, 30.0) * 2.999)].rgb;
    let low = rand(seed, 19.0);
    var bare = array<f32, 4>(0.55, 0.45, 0.30, 0.85); var shorts = array<f32, 4>(0.45, 0.10, 0.18, 0.78);
    let n = min(style, 3);
    switch (stuff) {
        case SHIRT: { return own; }
        case FACE: {
            let d = normalize(vec3<f32>(l.x, l.y * 0.72 + (along - 0.14 - 0.14 * l.y) / 0.72 * 0.56 - 0.28, l.z));
            c.rgb = flesh(seed);
            let hair = select(mane(seed, style), own.rgb, suit);
            let beard = (style == 1 && rand(seed, 33.0) < 0.45) || rand(seed, 33.0) < 0.10;
            if (d.z < 0.12 || d.y > 0.52 - 0.25 * d.z * d.z + 0.2 * abs(d.x)) { c.rgb = select(hair, flesh(seed), style == 1 && rand(seed, 16.0) > 0.90); }
            else {
                let eye = length(vec2<f32>(abs(d.x) - 0.34, (d.y - 0.08) * 1.3));
                let sing = 0.10 + 0.10 * kick * step(0.4, rand(seed, 34.0));
                if (beard && d.y < -0.22) { c.rgb = hair; }
                if (length(vec2<f32>(d.x * 0.8, (d.y + 0.42) * 0.14 / sing)) < 0.14) { c.rgb = vec3<f32>(0.10, 0.015, 0.015); }
                if (eye < 0.115) { c.rgb = vec3<f32>(0.012); }
                if (((style == 3 && rand(seed, 35.0) < 0.38) || rand(seed, 35.0) < 0.07) && abs(d.y - 0.08) < 0.17) { c.rgb = vec3<f32>(0.01); c.gloss = 1.5; }
            }
        }
        case THIGH, SHIN: {
            c.rgb = vec3<f32>(0.03, 0.032, 0.045);
            if (low > 0.45) { c.rgb = vec3<f32>(0.055, 0.085, 0.17); }
            if (low > 0.80 && style != 1) { c.rgb = vec3<f32>(0.34, 0.29, 0.22); }
            if (style == 0 && low > 0.72) { c.rgb = select(ink * 0.45, vec3<f32>(0.6), low > 0.88); }
            if (style == 3 && low > 0.35) { c.rgb = hue(low * 7.0) * 0.45 + 0.02; }
            if (rand(seed, 36.0) < shorts[n]) { if (stuff == SHIN || along < 0.35) { c.rgb = flesh(seed); } }
            if (suit) { c.rgb = own.rgb; }
            if (stuff == SHIN && along < 0.22) { c.rgb = select(vec3<f32>(0.02), vec3<f32>(0.55), rand(seed, 37.0) > 0.6 && style != 1); }
        }
        case SLEEVE, FOREARM: {
            c.rgb = flesh(seed);
            if (stuff == SLEEVE && (rand(seed, 14.0) > bare[n] || along < 0.45)) { c.rgb = shirt(seed, style, vec3<f32>(0.9, 0.0, 0.1), 0.6, side).rgb; }
            if (style == 1 && rand(seed, 12.0) > 0.56 && rand(seed, 12.0) < 0.66) { c.rgb = vec3<f32>(0.02); c.gloss = 0.7; }  // leather to the wrist
            if (suit) { c.rgb = own.rgb; }
        }
        case HAIR: { c.rgb = mane(seed, style); c.gloss = 0.25; }
        case GLOW: { c.rgb = vec3<f32>(0.1); c.glow = ink * (0.9 + 1.4 * kick * bling) + 0.15; }
        case PHONE: { c.glow = vec3<f32>(0.75, 0.88, 1.0) * (1.6 + 2.6 * step(0.6, rand(seed, 15.0))); }
        case CUP: { c.rgb = select(vec3<f32>(0.6, 0.05, 0.04), vec3<f32>(0.62, 0.48, 0.20), low > 0.5); if (along > 0.82) { c.rgb = vec3<f32>(0.8); } }
        case HAT: {
            c.rgb = vec3<f32>(0.04);
            if (style == 0) { c.rgb = select(ink * 0.6, vec3<f32>(0.03), low > 0.6); }
            if (style == 2) { c.rgb = u_material.dye[select(2, 0, side < 0.5)].rgb * 0.7 + 0.02; }
            if (style == 3) { c.rgb = vec3<f32>(0.62, 0.45, 0.20) * (0.8 + 0.3 * step(0.5, fract(length(l.xz) * 6.0))); if (l.y > 0.2 && length(l.xz) < 0.62) { c.rgb = hue(low) * 0.4; } }
        }
        case SKIRT: {
            c.rgb = select(ink * 0.5, vec3<f32>(0.02), low > 0.5);
            if (style == 1) { c.rgb = vec3<f32>(0.34, 0.03, 0.03) * (0.3 + 0.7 * step(0.5, fract(along * 4.0))) * (0.4 + 0.6 * step(0.5, fract(l.x * 2.0))); }
            if (style == 3) { c.rgb = (hue(low * 5.0) * 0.6 + 0.04) * (0.6 + 0.4 * step(0.5, fract(along * 3.0))); }
            if (style > 3) { c.rgb = mix(vec3<f32>(0.05, 0.04, 0.09), ink * 0.25, along); c.glow = ink * smoothstep(0.16, 0.0, abs(along - 0.16)) * (0.25 + 1.1 * kick * bling); }
        }
        case SCARF: {
            c.rgb = vec3<f32>(0.45, 0.03, 0.03);
            if (style == 2) { let left = side < 0.5; c.rgb = mix(u_material.dye[select(2, 0, left)].rgb * 0.8 + 0.02, select(vec3<f32>(0.7), vec3<f32>(0.04), left), step(0.5, fract(along * 4.0))); }
        }
        case HIDE: {
            var skins = array<vec3<f32>, 5>(vec3<f32>(0.20, 0.50, 0.12), vec3<f32>(0.06, 0.34, 0.46), vec3<f32>(0.34, 0.10, 0.48), vec3<f32>(0.60, 0.24, 0.05), vec3<f32>(0.40, 0.44, 0.36));
            c.rgb = skins[i32(low * 4.999)] * (0.7 + 0.5 * rand(seed, 37.0));
            c.gloss = 0.5;
            // light under the skin: rings that climb, or spots that answer the beat
            let calm = u_material.arms.w;
            let rings = pow(0.5 + 0.5 * sin(along * 7.0 - u_material.clock.x * PI + seed * 50.0), 6.0);
            let skin = vec2<f32>(atan2(l.x, l.z) * 1.9 + 0.5, (along + l.y * 0.3) * 4.0); let cell = floor(skin);
            let own = rand(cell.x * 0.31 + seed, cell.y * 0.77); let beat = sin(u_material.clock.x * PI * 0.5 + own * 9.0);
            let spots = step(0.45, own) * smoothstep(0.13 + 0.25 * own, 0.05 + 0.20 * own, length(fract(skin) - 0.5)) * (0.25 + 0.75 * beat * beat);
            c.glow = u_material.dye[i32(rand(seed, 30.0) * 2.999)].rgb * select(spots, rings, rand(seed, 38.0) > 0.5) * (0.05 + 0.50 * calm + 0.30 * kick * bling);
        }
        case EYE: { c.rgb = vec3<f32>(0.006); c.gloss = 3.0; c.glow = ink * 0.03; }
        case EYEBALL: {
            let d = normalize(l + vec3<f32>(0.0, 0.0, 1e-4));
            let off = length(vec2<f32>(d.x - 0.25 * sin(u_material.clock.y * 0.7 + seed * 30.0), d.y));
            c.rgb = vec3<f32>(0.72, 0.68, 0.50); c.gloss = 2.0;
            if (d.z > 0.0 && off < 0.58) { c.rgb = ink * 0.5; c.glow = ink * (0.25 + 0.6 * kick); }
            if (d.z > 0.0 && off < 0.30) { c.rgb = vec3<f32>(0.004); c.glow = vec3<f32>(0.0); }
            if (fract(u_material.clock.y * 0.23 + seed * 7.0) < 0.03) { c.rgb = vec3<f32>(0.20, 0.30, 0.16); c.glow = vec3<f32>(0.0); }  // it blinks
        }
        case LAMP: { c.rgb = vec3<f32>(0.1); c.glow = (ink * 0.9 + 0.12) * (0.5 + 2.2 * kick * bling + 0.9 * u_material.arms.w); }
        case BALL: {
            let a = atan2(l.x, l.z) + u_material.clock.y * (0.6 + seed);
            let part = i32(floor((a / (2.0 * PI) + 4.0) * 6.0)) % 6;
            c.rgb = select(vec3<f32>(0.72), u_material.dye[(part / 2) % 3].rgb * 0.8 + 0.03, part % 2 == 0);
            c.gloss = 0.8;
            if (style > 3) { c.rgb = vec3<f32>(0.1); c.glow = ink * (0.25 + 0.9 * kick * bling) * (0.35 + 0.65 * pow(0.5 + 0.5 * sin(l.y * 9.0 + a * 3.0), 3.0)); }
        }
        case AXE: { c.rgb = select(vec3<f32>(0.55, 0.03, 0.03), vec3<f32>(0.50, 0.30, 0.08), seed > 0.5); c.gloss = 1.0; if (style > 3) { c.rgb = vec3<f32>(0.05); c.glow = ink * (0.3 + 1.0 * kick * bling); } }
        case WOOD: { c.rgb = vec3<f32>(0.30, 0.17, 0.08); }
        case STEEL: { c.rgb = vec3<f32>(0.10); c.gloss = 1.0; }
        case FLOWERS: { let a = floor(atan2(l.x, l.z) * 3.2); c.rgb = select(hue(rand(a * 0.37 + seed, 2.0)) * 0.75 + 0.1, vec3<f32>(0.05, 0.22, 0.05), i32(a + 20.0) % 2 == 0); }
        default: { c.rgb = ink * 0.5; }  // a mohawk
    }
    return c;
}
"""

PERSON = """
@vertex
fn vs_main(in: VertexInput) -> Varyings {
    let at = load_s_at(i32(in.n));
    let who = load_s_who(i32(in.n));
    let seed = who.x;
    let role = i32(who.y);
    let style = i32(who.w);
    let part = i32(in.v) / ({{ per }} * {{ sides }});
    let side = (i32(in.v) / {{ per }}) % {{ sides }};
    let k = i32(in.v) % {{ per }};
    // a limb is a tube with two ends; each end is a cone, or for the rounded ones a dome
    $$ if per == 24
    var turn = array<i32, 24>(0, 1, 1, 0, 1, 0, 0, 1, 1, 0, 1, 0, 0, 1, 1, 0, 1, 0, 0, 1, 0, 1, 0, 0);
    var ring = array<i32, 24>(1, 1, 2, 1, 2, 2, 2, 2, 3, 2, 3, 3, 3, 3, 4, 3, 4, 4, 4, 4, 5, 1, 1, 0);
    var wide = array<f32, 6>(0.0, 0.72, 1.0, 1.0, 0.72, 0.0);
    var tip = array<f32, 6>(-1.0, -0.70, 0.0, 0.0, 0.70, 1.0);
    let upper = ring[k] > 2;
    $$ else
    var turn = array<i32, 12>(0, 1, 1, 0, 1, 0, 0, 1, 0, 1, 0, 0);
    var ring = array<i32, 12>(1, 1, 2, 1, 2, 2, 2, 2, 3, 1, 1, 0);
    var wide = array<f32, 4>(0.0, 1.0, 1.0, 0.0);
    var tip = array<f32, 4>(-0.75, 0.0, 0.0, 0.75);
    let upper = ring[k] > 1;
    $$ endif

    // somebody on shoulders moves as the one below, but is somebody else
    let self_ = select(seed, fract(seed + 0.377), role == 5);
    var l: Limb;
    if (role == 7) {
        l = none();
        l.stuff = BALL;
    } else {
        let q = pose(at.xyz, seed, role, style);
        if (part > 13) { l = held(part, q, role); }
        else if (style > 3) { l = alien(part, q, self_, role, style); }
        else { l = human(part, q, self_, role, style); }
    }
    var along = l.b - l.a;
    let long = length(along);
    along = select(vec3<f32>(0.0, 1.0, 0.0), along / max(long, 1e-5), long > 1e-5);
    let u = normalize(cross(along, select(vec3<f32>(0.0, 0.0, 1.0), vec3<f32>(0.0, 1.0, 0.0), abs(along.z) > 0.8)));
    let w = cross(u, along);
    let a = (f32(side + turn[k]) + 0.5) / f32({{ sides }}) * 2.0 * PI;
    let out = u * cos(a) + w * sin(a) * l.flatness;
    let r = select(l.ra, l.rb, upper);
    var end = tip[ring[k]]; var girth = wide[ring[k]];
    var p = select(l.a, l.b, upper) + (out * girth + along * end * l.tip) * r;
    var n = normalize(out * girth + along * end * mix(2.5, 1.0, l.tip) + vec3<f32>(0.0, 1e-6, 0.0));
    $$ if per == 24
    if (role == 7) {  // the tubes of six limbs are the belts of one sphere
        let lat = (min(f32(part) + f32(clamp(ring[k], 1, 4) - 1) / 3.0, 6.0) / 6.0 - 0.5) * PI;
        end = sin(lat); girth = cos(lat);
        n = vec3<f32>(cos(a) * girth, end, sin(a) * girth);
        p = vec3<f32>(0.0, 0.5, 0.0) + n * 0.5;
    }
    $$ endif
    if (role == 6) {  // on its back, over the hands of the others
        p = vec3<f32>(p.x, p.z, 0.5 - p.y);
        n = vec3<f32>(n.x, n.z, -n.y);
    }

    // heading, then a place in the venue; nobody stands in the camera
    var facing = who.z;
    if (role == 0 && style == 0) { facing += 0.42 * sin(u_material.clock.x * PI * 0.5 + seed * 6.0) * u_material.body.x; }
    if (role == 0 && style == 3) { facing += 0.25 * sin(u_material.clock.x * PI * 0.25 + seed * 40.0) * u_material.body.x; }
    let c = cos(facing); let s = sin(facing);
    let near = smoothstep(0.55, 1.15, distance(u_material.eye.xz, at.xz) / max(at.w, 1e-3));
    let build = at.w * near;
    let world = at.xyz + vec3<f32>(p.x * c + p.z * s, p.y, p.z * c - p.x * s) * build;
    let normal = normalize(vec3<f32>(n.x * c + n.z * s, n.y, n.z * c - n.x * s));

    var varyings: Varyings;
    varyings.position = vec4<f32>(project(world));
    varyings.at = vec3<f32>(world);
    varyings.normal = vec3<f32>(normal);
    varyings.inside = vec4<f32>(cos(a) * girth, end, sin(a) * girth, select(0.0, 1.0, upper));
    varyings.stuff = vec3<i32>(vec3<i32>(l.stuff, style, role));
    varyings.seed = vec2<u32>(vec2<u32>(bitcast<u32>(self_), select(0u, 1u, at.x + (rand(self_, 31.0) - 0.5) * 3.2 > 0.0)));
    return varyings;
}

@fragment
fn fs_main(varyings: Varyings) -> FragmentOutput {
    let n = normalize(varyings.normal);
    let eye = normalize(u_material.eye.xyz - varyings.at);
    let edge = pow(1.0 - abs(dot(n, eye)), 2.2);
    let stuff = varyings.stuff.x; let style = varyings.stuff.y;
    let along = 0.14 + 0.72 * varyings.inside.w + 0.14 * varyings.inside.y;  // over the whole limb, its ends included
    var cloth = dress(stuff, style, varyings.stuff.z, bitcast<f32>(varyings.seed.x), varyings.inside.xyz, along, f32(varyings.seed.y));
    if (stuff == FOREARM && (style == 2 || style == 3) && abs(along - 0.66) < 0.085 && varyings.stuff.z == 0) {  // a wristband, lit in rings that run outward from the stage
        let run = pow(0.5 + 0.5 * cos(u_material.clock.x * PI - length(varyings.at.xz - vec2<f32>(0.0, -4.0)) * 0.9), 4.0);
        cloth.glow += u_material.band.rgb * u_material.band.w * (0.15 + 1.6 * run);
    }
    var light = vec3<f32>(0.010, 0.010, 0.014);
    var rim = vec3<f32>(0.0);
    var shine = vec3<f32>(0.0);
    for (var i = 0; i < LAMPS; i++) {
        let to = u_material.lamp_at[i].xyz - varyings.at;
        let far = length(to);
        let dir = to / max(far, 1e-3);
        let power = u_material.lamp_rgb[i].rgb / (1.0 + far * far * u_material.lamp_at[i].w);
        light += power * max(0.0, (dot(n, dir) + 0.25) / 1.25);
        rim += power * edge * (0.15 + 1.6 * max(0.0, dot(-eye, dir)));  // light from behind draws the outline
        shine += power * pow(max(0.0, dot(n, normalize(dir + eye))), 24.0);
    }
    for (var i = 0; i < SPOTS; i++) {
        let off = (varyings.at.xz - u_material.spot_at[i].xy) / u_material.spot_at[i].z;
        light += u_material.spot_rgb[i].rgb * exp(-dot(off, off)) * (0.55 + 0.45 * n.y);
    }
    var out: FragmentOutput;
    out.color = vec4<f32>(cloth.rgb * light + rim * (0.07 + 0.55 * cloth.rgb) + shine * cloth.gloss * 0.5 + cloth.glow, 1.0);
    return out;
}
"""

for _k, _name in enumerate(STUFF):
    LIMB, DRESS, PERSON = (re.sub(rf"\b{_name}\b", str(_k), text) for text in (LIMB, DRESS, PERSON))
PERSON = PERSON.replace("LAMPS", str(LAMPS)).replace("SPOTS", str(SPOTS))


@register_wgpu_render_function(Lights, LightMaterial)
class LightShader(_Instanced):
    buffers = (("s_a", "starts"), ("s_b", "ends"), ("s_c", "colors"))

    def get_code(self):
        return HEAD + """
@vertex
fn vs_main(in: VertexInput) -> Varyings {
    let a = load_s_a(i32(in.n)); let b = load_s_b(i32(in.n)); let c = load_s_c(i32(in.n));
    var corner = array<vec2<f32>, 6>(vec2<f32>(0.0, -1.0), vec2<f32>(1.0, -1.0), vec2<f32>(1.0, 1.0),
                                     vec2<f32>(0.0, -1.0), vec2<f32>(1.0, 1.0), vec2<f32>(0.0, 1.0));
    let q = corner[i32(in.v)];
    let kind = i32(c.w);
    var p = a.xyz;
    var facing = 1.0;
    if (kind == 2 || kind == 4 || kind == 7) {  // a disc that looks at the camera
        let eye = normalize(u_material.eye.xyz - a.xyz);
        let right = normalize(cross(vec3<f32>(0.0, 1.0, 0.0), eye));
        p += (right * (q.x * 2.0 - 1.0) + cross(eye, right) * q.y) * a.w + eye * min(a.w * 0.5, 0.2);
    } else {  // a strip along its axis, turned to the camera
        let axis = b.xyz - a.xyz;
        let mid = mix(a.xyz, b.xyz, q.x);
        let eye = normalize(u_material.eye.xyz - mid);
        let across = cross(normalize(axis + vec3<f32>(0.0, 1e-5, 0.0)), eye);
        facing = length(across);
        p = mid + across / max(facing, 0.05) * q.y * mix(a.w, b.w, q.x);
    }
    var varyings: Varyings;
    varyings.position = vec4<f32>(project(p));
    varyings.at = vec3<f32>(p);
    varyings.uv = vec2<f32>(q);
    varyings.rgb = vec3<f32>(c.rgb);
    varyings.other = vec4<f32>(b);
    varyings.kind = f32(c.w);
    varyings.seed = f32(rand(f32(in.n), 3.0));
    return varyings;
}

fn hash3(p: vec3<f32>) -> f32 {  // on whole numbers: a sine of large ones differs between neighbours and shows as blocks
    let q = vec3<i32>(p);
    var h = u32(q.x) * 374761393u + u32(q.y) * 668265263u + u32(q.z) * 2147483647u;
    h = (h ^ (h >> 13u)) * 1274126177u;
    return f32((h ^ (h >> 16u)) & 0xffffu) / 65535.0; }
fn noise(p: vec3<f32>) -> f32 {
    let i = floor(p); let f = fract(p); let w = f * f * (3.0 - 2.0 * f);
    let x0 = mix(hash3(i), hash3(i + vec3<f32>(1.0, 0.0, 0.0)), w.x);
    let x1 = mix(hash3(i + vec3<f32>(0.0, 1.0, 0.0)), hash3(i + vec3<f32>(1.0, 1.0, 0.0)), w.x);
    let y0 = mix(hash3(i + vec3<f32>(0.0, 0.0, 1.0)), hash3(i + vec3<f32>(1.0, 0.0, 1.0)), w.x);
    let y1 = mix(hash3(i + vec3<f32>(0.0, 1.0, 1.0)), hash3(i + vec3<f32>(1.0, 1.0, 1.0)), w.x);
    return mix(mix(x0, x1, w.y), mix(y0, y1, w.y), w.z); }
fn cloud(p: vec3<f32>) -> f32 { return 0.6 * noise(p) + 0.4 * noise(p * 2.3 + 7.0); }

@fragment
fn fs_main(varyings: Varyings) -> FragmentOutput {
    let kind = i32(varyings.kind + 0.5);
    let time = u_material.clock.y;
    let u = varyings.uv.x; let v = varyings.uv.y;
    let drift = vec3<f32>(time * 0.10, -time * 0.05, time * 0.07);
    let ground = smoothstep(0.0, 0.25, varyings.at.y);
    var rgb = varyings.rgb;
    var k = 0.0;
    if (kind == 0) {  // a beam, in haze that drifts through it
        let soft = exp(-v * v * 5.0) - 0.0067;
        k = soft * pow(1.0 - u, 1.3) * smoothstep(0.0, 0.02, u) * (0.35 + 1.15 * cloud(varyings.at * 1.3 + drift)) * (0.3 + 0.7 * ground);
    } else if (kind == 1) {
        let core = exp(-v * v * 9.0);
        k = core * (1.0 - smoothstep(0.75, 1.0, u)) * (0.45 + 1.1 * cloud(varyings.at * 2.2 + drift * 2.0));
        rgb = mix(rgb, vec3<f32>(dot(rgb, vec3<f32>(0.4))), 0.25 * core);
    } else if (kind == 2) {  // a lamp that shines at you
        let r = length(vec2<f32>(u * 2.0 - 1.0, v));
        k = max(0.0, 1.0 - r); k = k * k * k * 0.55 + 1.6 * exp(-r * r * 90.0);
    } else if (kind == 7) {  // a planet, and its ring: where the sun is, and how wide the ring
        let p = vec2<f32>(u * 2.0 - 1.0, v) / 0.42; let sun = varyings.other.xyz; let r2 = dot(p, p);
        let axis = normalize(vec3<f32>(0.34, 0.86, 0.38)); let second = rgb.gbr * 0.55 + rgb.brg * 0.25;
        var col = vec3<f32>(0.0);
        if (r2 < 1.0) {
            let n = vec3<f32>(p, sqrt(1.0 - r2)); let lat = dot(n, axis);
            let swirl = cloud(vec3<f32>(n.x * 3.0 + time * 0.02, lat * 9.0, n.z * 3.0 + varyings.seed * 9.0));
            let band = noise(vec3<f32>(lat * 7.0 + swirl * 1.1, 3.0, varyings.seed * 20.0));
            let day = smoothstep(-0.12, 0.75, dot(n, sun));
            col = mix(rgb, second, smoothstep(0.30, 0.70, band)) * (0.30 + 1.0 * swirl) * day + rgb * pow(1.0 - n.z, 3.0) * (0.10 + 0.9 * day);
            col *= smoothstep(1.0, 0.97, r2);
        } else { col = rgb * 0.16 * exp(-(sqrt(r2) - 1.0) * 9.0) * smoothstep(-0.5, 0.6, dot(vec3<f32>(p / sqrt(r2), 0.0), sun)); }
        let z = -(axis.x * p.x + axis.y * p.y) / axis.z; let wide = sqrt(r2 + z * z);
        if (varyings.other.w > 0.0 && wide > 1.30 && wide < 2.25 && (r2 > 1.0 || z > 0.0)) {
            let grain = noise(vec3<f32>(wide * 26.0, 1.0, 1.0)) * 0.7 + 0.3 * noise(vec3<f32>(wide * 70.0, 5.0, 1.0));
            let at = vec3<f32>(p, z); let along = dot(at, sun);
            let shade = select(1.0, smoothstep(0.8, 1.15, length(at - sun * along)), along < 0.0);  // the planet's shadow
            col += mix(rgb, vec3<f32>(dot(rgb, vec3<f32>(0.33))), 0.45) * grain * grain * 1.5 * shade * smoothstep(1.30, 1.38, wide) * smoothstep(2.25, 2.1, wide) * step(0.12, abs(wide - 1.86) * 3.0);
        }
        rgb = col; k = 1.0;
    } else if (kind == 3 || kind == 8) {  // fire, and what burns where there is no air
        let rise = time * 2.6 + varyings.seed * 30.0;
        let lick = cloud(vec3<f32>(v * 1.6 + varyings.seed * 9.0, u * 3.2 - rise, time * 0.8));
        let tongue = cloud(vec3<f32>(v * 4.0 - varyings.seed * 5.0, u * 6.0 - rise * 1.7, time * 1.3));
        let wide = (0.22 + 0.62 * sqrt(u)) * (1.0 - u * u * 0.6);
        let body = 1.0 - abs(v + (lick - 0.5) * u * 1.3) / max(wide, 1e-3);
        let heat = clamp(body * 1.15 + (lick - 0.5) * 1.3 + (tongue - 0.5) * 1.5 * (0.3 + u) - u * 0.95, 0.0, 1.0);
        if (kind == 3) { rgb = rgb * mix(vec3<f32>(1.0, 0.13, 0.01), vec3<f32>(1.0, 0.55, 0.14), heat * heat); }
        else { rgb = mix(rgb, vec3<f32>(dot(rgb, vec3<f32>(0.5))), heat * heat * 0.5); }
        k = heat * heat * 3.0;
    } else if (kind == 4) {
        let r = length(vec2<f32>(u * 2.0 - 1.0, v));
        k = pow(max(0.0, 1.0 - r), 1.5) * smoothstep(0.25, 0.85, cloud(varyings.at * 1.6 + drift + varyings.seed * 20.0));
    } else if (kind == 6) {  // a piece of paper
        k = 1.0;
    } else {  // cold smoke, straight up
        let lick = cloud(vec3<f32>(v * 2.5 + varyings.seed * 9.0, u * 5.0 - time * 7.0, time));
        k = smoothstep(0.25, 0.8, lick) * exp(-v * v * 4.0) * (1.0 - u) * smoothstep(0.0, 0.05, u);
    }
    var out: FragmentOutput;
    let close = smoothstep(0.5, select(3.2, 1.6, kind == 6), distance(varyings.at, u_material.eye.xyz));  // no light crosses the lens
    out.color = vec4<f32>(rgb * max(k, 0.0) * close, 1.0);
    return out;
}
"""
