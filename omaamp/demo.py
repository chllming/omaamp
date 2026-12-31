"""Offline demo media. No image downloads or playback service needed."""

from __future__ import annotations

import colorsys
import math
import random

import cairo
from gi.repository import Gdk, GLib


def cover(seed=0, size=640):
    """Night skyline for the demo album and colour variants for the artist shelf."""
    rng = random.Random(seed)
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    cr = cairo.Context(surface)
    cr.scale(size / 640, size / 640)

    def color(hue, value=1):
        return colorsys.hsv_to_rgb((hue + seed * 0.13) % 1, 0.76, value)

    sky = cairo.LinearGradient(0, 0, 0, 565)
    for y, h, v in ((0, 0.65, 0.17), (0.32, 0.71, 0.49), (0.64, 0.89, 0.89), (1, 0.08, 1)):
        sky.add_color_stop_rgb(y, *color(h, v))
    cr.set_source(sky)
    cr.paint()
    cr.set_source_rgba(1, 1, 1, 0.5)
    for _ in range(90):
        cr.rectangle(rng.randrange(640), rng.randrange(300), rng.choice((1, 2)), 1)
    cr.fill()
    cr.arc(320, 290, 175, 0, math.tau)
    sun = cairo.LinearGradient(0, 100, 0, 410)
    sun.add_color_stop_rgb(0, 1, 0.96, 0.77)
    sun.add_color_stop_rgb(1, *color(0.94))
    cr.set_source(sun)
    cr.fill()
    for layer in range(3):
        x = 0
        while x < 640:
            w = rng.randrange(22, 68)
            top = int(338 + layer * 45 + rng.randrange(125) - abs(320 - x) * 0.46)
            cr.set_source_rgb(*color(0.72, 0.45 - layer * 0.15))
            cr.rectangle(x, top, w, 640 - top)
            cr.fill()
            cr.set_source_rgba(*color(0.52 if layer == 2 else 0.88), 0.5)
            for i in range(x + 5, x + w - 4, 8):
                for j in range(top + 6, 640, 12):
                    if rng.random() < 0.18:
                        cr.rectangle(i, j, 3, 5)
            cr.fill()
            x += w
    surface.flush()
    return Gdk.MemoryTexture.new(size, size, Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED,
                                 GLib.Bytes.new(bytes(surface.get_data())), surface.get_stride())


def tracks():
    titles = (
        "Analog Hearts", "Cold Open", "Low Orbit", "Glass Elevator", "Saturday Signal", "Rust Belt Lullaby",
        "Northbound", "Tape Hiss Summer", "Ferris Wheel", "Static Bloom", "Signal Fire", "Midnight City Lights",
        "Afterglow Avenue", "Winter Ferry", "Orchid Street", "Glasshouse", "Echoes in Motion", "Late Check-in",
        "Through the Rain", "Pale Blue", "A Day in June", "White Noise", "Tidal Pool", "Labyrinth",
        "After Hours", "Smoke Rings", "Standing Still", "Frost", "Red Line", "Warm Front", "Side Streets",
        "Ultraviolet", "Dear Tomorrow", "Slipstream", "Tin Roof", "Still Life", "Forty Winters", "Sea Glass",
        "Reflection", "Bitter Lemon", "Amber Sky", "Morning Train",
    )
    artists = ("Velvet Static", "Paper Satellites", "Kilometre Club", "June & The Wires", "Neon Weather",
               "Harbor Lights", "The Quiet Hours", "Mono Rivals", "Lumen Drive")
    return [{"path": "spotify:track:demo" if i == 11 else f"demo:{i}", "title": title,
             "artist": "The Night Shift Ensemble" if i == 11 else artists[i % len(artists)],
             "album": "Neon Weather" if i == 11 else titles[(i % len(artists)) * 3],
             "duration_secs": 247 if i == 11 else 178 + i * 31 % 101} for i, title in enumerate(titles)]


class Images:
    """Covers drawn here instead of downloaded: the art address is "demo:<seed>"."""

    def __init__(self):
        self.bytes = 0
        self._made = {}

    def cached(self, url, size=640):
        return self._made.get((url, size))

    def load(self, url, callback, size=640, near=None):
        if (url or "").startswith("demo:"):
            key = url, size
            if key not in self._made:
                self._made[key] = cover(int(url[5:]), size)
            callback(self._made[key])


def fill(library):
    """A made-up library: playlists, albums, artists and liked songs."""
    songs = [dict(t, album_art_url=f"demo:{i % 9}") for i, t in enumerate(tracks())]
    names = ("Late Night Drive", "Deep Focus", "Sunday Vinyl", "Kitchen Disco", "Rain on the Roof", "Run Faster",
             "Saturday Signal", "Neon Weather", "Slow Mornings", "Basement Tapes", "Long Way Home", "Dinner for Two",
             "Warehouse 1998", "Paper Planes", "Golden Hour", "Headphones Only")
    d = library.data
    for i, name in enumerate(names):
        mine, items = i % 4 != 3, songs[i % 7::2 + i % 3]
        d["playlists"].append({"id": f"demo{i}", "name": name, "provider": "spotify", "track_count": len(items),
                               "owned": mine, "owner": "" if mine else "Harbor Lights", "snapshot": "1", "desc": "",
                               "art": f"demo:{i + 1}", "big": f"demo:{i + 1}",
                               "sub": ("" if mine else "by Harbor Lights · ") + f"{len(items)} songs"})
        if mine:
            d["tracks"][f"demo{i}"] = {"snapshot": "1", "items": items}
    d["tracks"]["YOUR MUSIC"] = {"snapshot": "1", "items": songs[::2]}
    d["liked_total"] = len(songs[::2])
    for i, t in enumerate(songs[:9]):
        d["albums"].append({"id": f"spotify:album:demo{i}", "name": t["album"], "provider": "spotify", "track_count": 9 + i,
                            "artist": t["artist"], "year": str(2015 + i), "art": f"demo:{i + 20}", "big": f"demo:{i + 20}",
                            "sub": f"{t['artist']} · {2015 + i}"})
    library._index()
