"""Artwork loading: fetch once, cache on disk, hand textures to GTK."""

from __future__ import annotations

import hashlib
import os
import threading
import urllib.parse
import urllib.request
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk  # noqa: E402

from .paths import CACHE_DIR as _CACHE_ROOT  # noqa: E402

CACHE_DIR = _CACHE_ROOT / "img"
_ALLOWED_HOST_SUFFIXES = (".scdn.co", ".spotifycdn.com")


def _allowed(url: str) -> bool:
    host = urllib.parse.urlsplit(url).hostname or ""
    return url.startswith("https://") and host.endswith(_ALLOWED_HOST_SUFFIXES)


MEMORY_CAP = 48 * 1024 * 1024  # decoded pictures kept; anything on screen is held by its widget anyway
DISK_CAP = 150 * 1024 * 1024
SMALL, CARD, FULL = 80, 320, 640  # decode sizes in real pixels: list rows, covers in the grid, the song page


class ImageLoader:
    """Pictures by (url, size). Up to 0.9.1 this kept 400 full-size covers, about 1.6 MB each: most of the
    memory a long-running Omaamp grew to."""

    WORKERS = 8

    def __init__(self, cap: int = MEMORY_CAP):
        self._pool = ThreadPoolExecutor(max_workers=self.WORKERS, thread_name_prefix="omaamp-img")
        self._queue: list[tuple] = []  # keys not yet handed to a worker, oldest first
        self._busy = 0
        self._textures: OrderedDict[tuple, Gdk.Texture] = OrderedDict()
        self._waiting: dict[tuple, list] = {}  # key -> [(callback, near)]
        self._cap, self.bytes = cap, 0
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        self._pool.submit(prune, CACHE_DIR)

    def cached(self, url: str, size: int = FULL):
        tex = self._textures.get((url, size))
        if tex is not None:
            self._textures.move_to_end((url, size))
        return tex

    def load(self, url: str | None, callback, size: int = FULL, near=None) -> None:
        """Call ``callback(texture)`` on the main loop (never with None).

        A list asks for hundreds of covers, most of them off screen. ``near()`` says whether this one is on
        screen now (True: it goes first), is not (False), or is no longer wanted (None: never fetched).
        """
        if not url or not _allowed(url):
            return
        tex = self.cached(url, size)
        if tex is not None:
            callback(tex)
            return
        key = url, size
        if key in self._waiting:
            self._waiting[key].append((callback, near))
            return
        self._waiting[key] = [(callback, near)]
        self._queue.append(key)
        if self._busy < self.WORKERS:
            self._next()

    def _next(self) -> None:
        """Hand the most wanted picture to a free worker."""
        later = None
        for key in list(self._queue):
            wants = [True if near is None else near() for _cb, near in self._waiting[key]]
            if any(wants):
                later = key
                break
            if all(w is None for w in wants):
                self._queue.remove(key)
                del self._waiting[key]
            elif later is None:
                later = key
        if later is not None:
            self._queue.remove(later)
            self._busy += 1
            self._pool.submit(self._fetch, later)

    def _fetch(self, key: tuple) -> None:
        url, size = key
        path = CACHE_DIR / (hashlib.sha1(url.encode()).hexdigest() + ".img")
        texture = None
        try:
            if path.exists() and path.stat().st_size > 0:
                os.utime(path)  # recently used: prune() removes the oldest
            else:
                req = urllib.request.Request(url, headers={"User-Agent": "omaamp/1.0"})
                with urllib.request.urlopen(req, timeout=10) as resp:
                    data = resp.read(8 * 1024 * 1024)
                tmp = path.with_suffix(f".{threading.get_ident()}.part")
                tmp.write_bytes(data)
                tmp.replace(path)
            texture = decode(path, size)
        except (OSError, ValueError, GLib.Error):
            pass
        GLib.idle_add(self._deliver, key, texture)

    def _keep(self, key: tuple, texture) -> None:
        self._textures[key] = texture
        self.bytes += texture.get_width() * texture.get_height() * 4
        while self.bytes > self._cap and len(self._textures) > 1:
            _key, old = self._textures.popitem(last=False)
            self.bytes -= old.get_width() * old.get_height() * 4

    def _deliver(self, key: tuple, texture):
        callbacks = self._waiting.pop(key, [])
        self._busy -= 1
        self._next()
        if texture is None:
            return GLib.SOURCE_REMOVE
        self._keep(key, texture)
        for cb, _near in callbacks:
            try:
                cb(texture)
            except Exception:  # noqa: BLE001
                import traceback

                traceback.print_exc()
        return GLib.SOURCE_REMOVE


def decode(path, size: int):
    """A picture no larger than it is shown (decoded off the main loop)."""
    _fmt, w, h = GdkPixbuf.Pixbuf.get_file_info(str(path))
    if max(w, h) <= size:
        return Gdk.Texture.new_from_filename(str(path))
    pix = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), size, size, True)
    fmt = Gdk.MemoryFormat.R8G8B8A8 if pix.get_has_alpha() else Gdk.MemoryFormat.R8G8B8
    return Gdk.MemoryTexture.new(pix.get_width(), pix.get_height(), fmt, pix.read_pixel_bytes(), pix.get_rowstride())


def prune(folder, cap: int = DISK_CAP) -> int:
    """Keep the picture cache on disk under ``cap``, oldest use first. Returns the files removed."""
    try:
        files = sorted(((f.stat().st_mtime, f.stat().st_size, f) for f in folder.glob("*.img")), key=lambda f: f[0])
    except OSError:
        return 0
    total, removed = sum(size for _m, size, _f in files), 0
    for _mtime, size, file in files:
        if total <= cap:
            break
        file.unlink(missing_ok=True)
        total, removed = total - size, removed + 1
    return removed


def best_image(images, target: int = 300) -> str | None:
    """Pick the smallest Spotify image at least ``target`` px wide."""
    if not images:
        return None
    sized = [i for i in images if isinstance(i, dict) and i.get("url")]
    if not sized:
        return None
    sized.sort(key=lambda i: (i.get("width") or 0))
    for img in sized:
        if (img.get("width") or 0) >= target:
            return img["url"]
    return sized[-1]["url"]


class Thumb(Gtk.Picture):
    """A fixed-size, cover-cropped picture.

    Gtk.Picture reports the texture's own size as its natural size, so a 640 px
    cover would balloon its row or panel; this one always measures ``size``.
    """

    __gtype_name__ = "OmaampThumb"

    def __init__(self, size: int):
        super().__init__()
        self._size = size
        self.set_content_fit(Gtk.ContentFit.COVER)
        self.set_can_shrink(True)
        self.set_overflow(Gtk.Overflow.HIDDEN)
        self.add_css_class("thumb")
        self.set_valign(Gtk.Align.CENTER)
        self.set_halign(Gtk.Align.START)

    def do_measure(self, orientation, for_size):
        return self._size, self._size, -1, -1


class Cover(Gtk.Picture):
    """A square cover as wide as its column (the library grid)."""

    __gtype_name__ = "OmaampCover"

    def __init__(self, least: int = 78, natural: int = 96):
        super().__init__(content_fit=Gtk.ContentFit.COVER, can_shrink=True, hexpand=True, overflow=Gtk.Overflow.HIDDEN)
        self._least, self._natural = least, natural
        self.add_css_class("thumb")

    def do_get_request_mode(self):
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_measure(self, orientation, for_size):
        if orientation == Gtk.Orientation.HORIZONTAL:
            return self._least, self._natural, -1, -1
        side = for_size if for_size > 0 else self._least
        return side, side, -1, -1
