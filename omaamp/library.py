"""The user's own Spotify library on disk, searchable as you type.

Spotify's search does not know what is in your playlists, so Omaamp keeps an index: every song of the
playlists you own, your liked songs and saved albums. The first sync asks for everything once, slowly;
after that only playlists whose snapshot_id changed are read again. Spotify does not list the songs of
playlists you merely follow, so those are found by name only.
"""

from __future__ import annotations

import html
import json
import re
import threading
import time
import unicodedata
from collections import Counter

from gi.repository import GLib

from . import spotify as sp
from .images import best_image
from .paths import CACHE_DIR

VERSION = 1
LIKED = "YOUR MUSIC"
SPACING_S = 0.8  # between the requests that read the lists
SONGS_S = 2.0  # between playlists: the budget is small, unpublished, and playback control needs it too
FRESH_S = 1800  # a library read this recently is not read again on start
SAVE_EVERY = 12  # playlists between saves, so an interrupted first sync is not lost


def fold(text: str) -> str:
    """Case and accents do not matter when looking for something."""
    text = unicodedata.normalize("NFKD", text or "").casefold()
    return "".join(c for c in text if not unicodedata.combining(c))


def words(query: str) -> list[str]:
    return fold(query).split()


def score(need: list[str], title: str, rest: str = "") -> int:
    """0 = no match. Every word must occur; hits at the start of the title count most."""
    hay = f"{title} {rest}"
    if not need or not all(w in hay for w in need):
        return 0
    whole = " ".join(need)
    if title == whole:
        return 100
    points = 60 if title.startswith(whole) else 40 if f" {whole}" in f" {title}" else 10
    points += 15 * all(f" {w}" in f" {title}" for w in need) + 8 * all(f" {w}" in f" {hay}" for w in need)
    return points


def spans(text: str, need: list[str]) -> list[bool]:
    """Which letters of ``text`` the query matched (all False when folding changes its length)."""
    on, low = [False] * len(text), "".join(fold(c) if len(fold(c)) == 1 else c for c in text)
    for w in need:
        at = low.find(w)
        while w and at >= 0:
            on[at:at + len(w)] = [True] * len(w)
            at = low.find(w, at + 1)
    return on


def clean(text: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", text or "")).split())


class Library:
    def __init__(self, path=None):
        self.path = path or CACHE_DIR / "library.json"
        self.data: dict = {}
        self.songs: list[dict] = []  # {"track", "in": [playlist ids], "title", "rest"}
        self._by_uri: dict[str, dict] = {}
        self.artists: list[dict] = []  # {"name", "count", "art", "id"}
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.progress = ""
        self._reset()

    def _reset(self) -> None:
        self.data = {"version": VERSION, "me": "", "playlists": [], "albums": [], "tracks": {}, "liked_total": 0,
                     "liked_newest": "", "albums_total": -1, "albums_newest": "", "artist_ids": {}, "synced": 0}
        self._index()

    # ------------------------------------------------------------- disk
    def load(self) -> bool:
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return False
        if not isinstance(data, dict) or data.get("version") != VERSION:
            return False
        self.data = {**self.data, **data}
        self._index()
        return True

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.touch(mode=0o600)
            tmp.chmod(0o600)
            tmp.write_text(json.dumps(self.data, separators=(",", ":")))
            tmp.replace(self.path)
        except OSError:
            pass

    def forget(self) -> None:
        """The account was disconnected: its library goes too."""
        self.stop()
        self._reset()
        self.path.unlink(missing_ok=True)

    # ------------------------------------------------------------- reading
    @property
    def empty(self) -> bool:
        return not self.data["playlists"] and not self.data["albums"] and not self.data["liked_total"]

    @property
    def playlists(self) -> list[dict]:
        return self.data["playlists"]

    @property
    def albums(self) -> list[dict]:
        return self.data["albums"]

    def liked(self) -> dict:
        return {"id": LIKED, "name": "Liked Songs", "provider": "spotify", "track_count": self.data["liked_total"],
                "owned": True, "sub": f"{self.data['liked_total']} songs"}

    def tracks_of(self, pid: str) -> list[dict] | None:
        """A playlist's songs if they are known and current, else None."""
        entry = self.data["tracks"].get(pid)
        return entry["items"] if entry and not entry.get("closed") else None

    def names(self, ids) -> list[str]:
        return [self._names.get(i, "") for i in ids if self._names.get(i)]

    def where(self, uri: str) -> list[str]:
        """Names of the user's playlists a song is in."""
        song = self._by_uri.get(uri)
        return self.names(song["in"]) if song else []

    def _index(self) -> None:
        d = self.data
        self._names = {p["id"]: p["name"] for p in d["playlists"]}
        self._names[LIKED] = "Liked Songs"
        by_uri: dict[str, dict] = {}
        for pid in [p["id"] for p in d["playlists"]] + [LIKED]:
            for t in (d["tracks"].get(pid) or {}).get("items") or []:
                song = by_uri.get(t["path"])
                if song is None:
                    song = by_uri[t["path"]] = {"track": t, "in": [], "title": fold(t["title"]),
                                                "rest": fold(f"{t.get('artist', '')} {t.get('album', '')}")}
                if pid not in song["in"]:
                    song["in"].append(pid)
        self._by_uri, self.songs = by_uri, list(by_uri.values())
        count, art = Counter(), {}
        for s in self.songs:
            name = (s["track"].get("artist") or "").split(", ")[0]
            if name:
                count[name] += 1
                art.setdefault(name, s["track"].get("album_art_url") or "")
        for a in d["albums"]:
            name = (a.get("artist") or "").split(", ")[0]
            if name:
                count[name] += 1
                art[name] = art.get(name) or a.get("big") or ""
        self.artists = [{"name": n, "count": c, "art": art.get(n, ""), "id": d["artist_ids"].get(n, "")}
                        for n, c in count.most_common()]

    def by_artist(self, name: str) -> list[dict]:
        return [s["track"] for s in self.songs if name in (s["track"].get("artist") or "").split(", ")]

    # ------------------------------------------------------------- search
    def find(self, query: str, songs=30, others=8) -> dict:
        """{"songs": [(track, [playlist names])], "playlists": [...], "artists": [...], "albums": [...],
        "order": sections by their best hit}."""
        need = words(query)
        out: dict = {"songs": [], "playlists": [], "artists": [], "albums": []}
        best: dict[str, int] = {}

        def top(kind, scored, limit):
            hits = sorted((x for x in scored if x[0] > 0), key=lambda x: -x[0])[:limit]
            best[kind] = hits[0][0] if hits else 0
            return [x[-1] for x in hits]

        if need:
            liked = LIKED
            out["songs"] = [(s["track"], self.names(s["in"])) for s in top("songs", (
                (p and p + min(6, 2 * len(s["in"])) + 3 * (liked in s["in"]), s)
                for s in self.songs for p in (score(need, s["title"], s["rest"]),)), songs)]
            out["playlists"] = top("playlists", ((score(need, fold(p["name"]), fold(p.get("owner", ""))), p)
                                                 for p in [self.liked(), *self.playlists]), others)
            out["artists"] = top("artists", ((score(need, fold(a["name"])), a) for a in self.artists), others)
            out["albums"] = top("albums", ((score(need, fold(a["name"]), fold(a.get("artist", ""))), a)
                                           for a in self.albums), others)
        # a name typed in full leads; otherwise songs first
        base = {"songs": 0.5, "artists": 0.4, "playlists": 0.3, "albums": 0.2}
        out["order"] = sorted(out_kinds := list(base), key=lambda k: (-(best.get(k, 0) // 40), -base[k]))
        out["best"] = max((best.get(k, 0) for k in out_kinds), default=0)
        return out

    # ------------------------------------------------------------- sync
    @property
    def syncing(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def stop(self) -> None:
        self._stop.set()

    def refresh(self, api, changed, force=False) -> bool:
        """Bring the library up to date in the background; ``changed(kind)`` runs on the main loop."""
        if self.syncing or not api.connected or (not force and time.time() - self.data["synced"] < FRESH_S):
            return False
        self._stop = stop = threading.Event()

        def tell(kind):
            GLib.idle_add(lambda: (changed(kind), GLib.SOURCE_REMOVE)[1])

        def get(path, params=None):
            if stop.wait(SONGS_S if "/playlists/" in path and not path.endswith("/me/playlists") else SPACING_S):
                raise InterruptedError
            return api.get_sync(path, params)

        def work():
            try:
                self.sync(get, tell)
            except InterruptedError:
                pass
            except sp.SpotifyError as exc:
                self.progress = f"library: {exc}"
                tell("stopped")
            finally:
                self.progress = self.progress if self.progress.startswith("library:") else ""

        self._thread = threading.Thread(target=work, daemon=True, name="omaamp-library")
        self._thread.start()
        return True

    def sync(self, get, tell=lambda kind: None) -> None:
        """One pass. ``get(path, params)`` fetches; a new ``data`` dict replaces the old one as a whole."""
        old = self.data
        new = {**old, "tracks": dict(old["tracks"]), "artist_ids": dict(old["artist_ids"])}

        def pages(path, first=None):
            data = first or get(path, {"limit": 50})
            while True:
                yield from (i for i in data.get("items") or [] if i)
                if not data.get("next"):
                    return
                data = get(data["next"])

        def track(raw):
            info = sp.track_info(raw or {})
            if info and not info.get("unplayable") and info["title"]:
                for a in (raw.get("artists") or [])[:1]:
                    if a.get("id"):
                        new["artist_ids"][a.get("name", "")] = a["id"]
                return {k: info[k] for k in ("path", "title", "artist", "album", "duration_secs", "year",
                                             "album_art_url") if k in info}
            return None

        def publish(kind):
            self.data = {**new, "tracks": dict(new["tracks"]), "artist_ids": dict(new["artist_ids"])}
            GLib.idle_add(lambda: (self._index(), GLib.SOURCE_REMOVE)[1])
            tell(kind)

        me = get("/me")
        if old["me"] and me.get("id") != old["me"]:  # another account
            new.update(tracks={}, albums=[], albums_total=-1, liked_newest="", artist_ids={})
        new["me"] = me.get("id") or ""
        new["playlists"] = [playlist_entry(p, new["me"]) for p in pages("/me/playlists") if p.get("id")]

        albums = get("/me/albums", {"limit": 50})
        newest = ((albums.get("items") or [{}])[0] or {}).get("added_at", "")
        if (albums.get("total", 0), newest) != (new["albums_total"], new["albums_newest"]):
            new["albums"] = [album_entry(i["album"]) for i in pages("", albums) if i.get("album")]
            new["albums_total"], new["albums_newest"] = albums.get("total", 0), newest
        liked = get("/me/tracks", {"limit": 50})
        newest = ((liked.get("items") or [{}])[0] or {}).get("added_at", "")
        known = (new["liked_total"], new["liked_newest"]) == (liked.get("total", 0), newest)
        new["liked_total"] = liked.get("total", 0)
        fresh = known and LIKED in new["tracks"]
        self.progress = "" if fresh else "reading your Liked Songs"
        publish("lists")
        if not fresh:
            items = [t for t in (track(i.get("track")) for i in pages("", liked)) if t]
            new["tracks"][LIKED], new["liked_newest"] = {"snapshot": newest, "items": items}, newest
            publish("songs")

        stale = [p for p in new["playlists"] if p["owned"] and p["track_count"]
                 and (new["tracks"].get(p["id"]) or {}).get("snapshot") != p["snapshot"]]
        for n, p in enumerate(stale):
            self.progress = f"reading playlist {n + 1} of {len(stale)}"
            tell("progress")
            try:
                rows = [track(i.get("item") or i.get("track")) for i in pages(f"/playlists/{p['id']}/items")]
                new["tracks"][p["id"]] = {"snapshot": p["snapshot"], "items": [t for t in rows if t]}
            except sp.SpotifyError as exc:
                if exc.status not in (403, 404):
                    publish("songs")
                    self.save()
                    raise
                new["tracks"][p["id"]] = {"snapshot": p["snapshot"], "items": [], "closed": True}
            if n % SAVE_EVERY == SAVE_EVERY - 1:
                publish("songs")
                self.save()
        keep = {p["id"] for p in new["playlists"]} | {LIKED}
        new["tracks"] = {k: v for k, v in new["tracks"].items() if k in keep}
        new["synced"] = time.time()
        self.progress = ""
        publish("songs")
        self.save()


def playlist_entry(p: dict, me: str) -> dict:
    owner = p.get("owner") or {}
    count = (p.get("items") or p.get("tracks") or {}).get("total") or 0
    mine = owner.get("id") == me
    name = owner.get("display_name") or owner.get("id") or ""
    return {"id": p["id"], "name": clean(p.get("name")) or "untitled", "provider": "spotify", "uri": p.get("uri"),
            "track_count": count, "owned": bool(mine or p.get("collaborative")), "owner": "" if mine else name,
            "snapshot": p.get("snapshot_id") or "", "art": best_image(p.get("images"), 64) or "",
            "big": best_image(p.get("images"), 300) or "", "desc": clean(p.get("description")),
            "sub": " · ".join(b for b in ("" if mine else f"by {name}", f"{count} songs" if count else "empty") if b)}


def album_entry(a: dict) -> dict:
    artist, year = ", ".join(x.get("name", "") for x in a.get("artists") or []), (a.get("release_date") or "")[:4]
    return {"id": "spotify:album:" + a["id"], "name": clean(a.get("name")), "provider": "spotify",
            "uri": a.get("uri"), "track_count": a.get("total_tracks") or 0, "artist": artist, "year": year,
            "art": best_image(a.get("images"), 64) or "", "big": best_image(a.get("images"), 300) or "",
            "sub": " · ".join(b for b in (artist, year) if b)}
