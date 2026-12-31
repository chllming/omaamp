"""The song page: what is playing, by whom, what comes next, and more by the same artist."""

from __future__ import annotations

from gi.repository import Gtk, Pango

from . import spotify as sp
from .images import CARD, SMALL, Cover, Thumb, best_image


def next_tracks(data, limit=5):
    tracks = []
    for row in data.get("queue") or []:
        track = sp.track_info(row or {})
        if track and not track.get("unplayable"):
            tracks.append(track)
        if len(tracks) == limit:
            break
    return tracks


def album_page(data, seen, offset):
    """Advance by API rows consumed, including repeated albums."""
    rows = data.get("items") or []
    albums = []
    for row in rows:
        key = (row or {}).get("id")
        if key and key not in seen:
            seen.add(key)
            albums.append(row)
    return albums, offset + len(rows) if rows and data.get("next") else None


def clear(box):
    while child := box.get_first_child():
        box.remove(child)


def label(style, text="", **kw):
    widget = Gtk.Label(label=text, xalign=0, ellipsize=Pango.EllipsizeMode.END, **kw)
    widget.add_css_class(style)
    return widget


def link(widget, action):
    button = Gtk.Button(child=widget, halign=Gtk.Align.START, focusable=False)
    button.connect("clicked", lambda *_: action())
    button.add_css_class("plain")
    return button


class SongPage(Gtk.ScrolledWindow):
    MORE = 58

    def __init__(self, app, panel):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        self.app, self.panel = app, panel
        self._track_key = self._queue_key = None
        self._generation = 0
        self._offset, self._loading, self._seen = None, False, set()
        self._artist: dict = {}
        self._album: dict = {}

        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, margin_start=12, margin_end=12,
                      margin_top=10, margin_bottom=12)
        head = Gtk.Box(spacing=12)
        self.cover = Cover(96, 128)
        self.cover.set_hexpand(False)
        self.cover.set_valign(Gtk.Align.START)
        self.cover.set_size_request(112, 112)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, hexpand=True, valign=Gtk.Align.CENTER)
        self.title = label("head", wrap=True, lines=2)
        self.artist = label("acc")
        self.album = label("sub")
        self.where = label("sub", wrap=True, lines=2)
        for w in (self.title, link(self.artist, self._open_artist), link(self.album, self._open_album), self.where):
            text.append(w)
        head.append(self.cover)
        head.append(text)
        self.genres = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, min_children_per_line=1,
                                  max_children_per_line=6, margin_top=6)
        self.upcoming = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, margin_top=8)
        self.more = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=8)
        self.more_label = label("label")
        self.more_row = Gtk.Box(spacing=6)
        shelf = Gtk.ScrolledWindow(child=self.more_row, vscrollbar_policy=Gtk.PolicyType.NEVER)
        shelf.connect("edge-reached", self._edge)
        self.more.append(self.more_label)
        self.more.append(shelf)
        self.hint = label("hint", wrap=True)
        self.content = head
        self.empty = label("sub", "nothing playing")
        for w in (self.empty, head, self.genres, self.hint, self.upcoming, self.more):
            col.append(w)
        self.set_child(col)
        self.connect("map", self._mapped)
        self.refresh(force=True)

    def _mapped(self, *_):
        self.refresh()
        if self._offset == 0:
            self._load_more()

    # ------------------------------------------------------------- links
    def _open_artist(self):
        if self._artist.get("id"):
            self.panel.open_artist(self._artist["name"], self._artist["id"])

    def _open_album(self):
        if self._album.get("id"):
            self.panel.open_album(self._album)

    # ------------------------------------------------------------- next up
    def queue_changed(self, refresh=False):
        """The app serves Soloist or cached Connect data before trying the API."""
        app = self.app
        if not self.get_mapped() or not app.connect_mode:
            self._queue_key = None
            return
        snap = app.model.snapshot
        path = app.model.track.get("path")
        key = path, snap.get("device_id") or snap.get("device")
        if not path or (self._queue_key == key and not refresh):
            return
        self._queue_key = key

        def done(data):
            if self._queue_key == key:
                self._set_next(next_tracks(data))

        app.request_queue(done, lambda exc: done({}))

    def _set_next(self, tracks):
        clear(self.upcoming)
        self.upcoming.set_visible(bool(tracks))
        if not tracks:
            return
        self.upcoming.append(label("label", "next up"))
        key = self.app.queue._key()
        for index, track in enumerate(tracks, 1):
            text = " · ".join(v for v in (track["title"], track.get("artist")) if v)
            button = Gtk.Button(child=label("next", text), tooltip_text=text, focusable=False)
            button.add_css_class("plain")
            button.connect("clicked", lambda _, n=index: self.app.queue.skip(n, key))
            self.upcoming.append(button)

    def _set_genres(self, genres):
        self.genres.remove_all()
        for g in genres[:5]:
            self.genres.append(label("chip", g, halign=Gtk.Align.START))
        self.genres.set_visible(bool(genres))

    # ------------------------------------------------------------- song
    def refresh(self, force=False):
        app, model = self.app, self.app.model
        track = model.track
        key = (track.get("path"), track.get("title"), track.get("album_art_url"))
        if not force and (not self.get_mapped() or key == self._track_key):
            if self.get_mapped():
                self.queue_changed()
            return
        self._track_key = key
        self._generation += 1
        gen = self._generation
        self.cover.set_paintable(None)
        self._set_genres([])
        self._set_next([])
        clear(self.more_row)
        self._seen, self._offset, self._loading = set(), None, False
        self._artist, self._album = {}, {}
        self.more.set_visible(False)
        self.hint.set_visible(False)
        self.empty.set_visible(not track)
        self.content.set_visible(bool(track))
        if not track:
            self._queue_key = None
            return
        self.title.set_text(track.get("title") or "Unknown")
        self.artist.set_text(track.get("artist") or "")
        self.album.set_text(model.source_line())
        self.sync_where()
        self.get_vadjustment().set_value(0)
        if app._demo:
            self._demo()
            return
        self.cover.set_paintable(app.placeholder_texture())
        art = track.get("album_art_url")
        if art:
            app.images.load(art, lambda tex: gen == self._generation and self.cover.set_paintable(tex), CARD)
        self.queue_changed()
        tid = sp.spotify_id(track.get("path", ""), "track")
        if not tid or not app.api.connected or not self.get_mapped():
            if not self.get_mapped():
                self._track_key = None  # ask when the page is looked at
            return

        def work():
            song = app.api.get_sync(f"/tracks/{tid}")
            artists = song.get("artists") or []
            artist = app.api.get_sync(f"/artists/{artists[0]['id']}") if artists else {}
            return song, artist

        def done(value):
            if gen != self._generation:
                return
            song, artist = value
            self._artist, self._album = artist, song.get("album") or {}
            app.on_artist_info(artist)
            self._set_genres(artist.get("genres") or [])
            if artist.get("id"):
                self.more_label.set_text(f"more by {artist.get('name', 'the artist')}")
                self._offset = 0
                if self.get_mapped():
                    self._load_more()

        app.api.run(work, done, lambda exc: self._fail(gen, exc))

    def sync_where(self):
        names = self.app.library.where(self.app.model.track.get("path") or "")
        self.where.set_text("in " + ", ".join(names) if names else "")
        self.where.set_visible(bool(names))

    def _fail(self, gen, exc):
        if gen == self._generation:
            self._loading = False
            self.hint.set_text(f"could not load details: {exc}")
            self.hint.set_visible(True)

    def _edge(self, _scroll, position):
        if position == Gtk.PositionType.RIGHT:
            self._load_more()

    def _load_more(self):
        if self._offset is None or self._loading or not self._artist.get("id") or not self.get_mapped():
            return
        self._loading = True
        gen, offset = self._generation, self._offset

        def done(data):
            if gen != self._generation:
                return
            self._loading = False
            albums, self._offset = album_page(data, self._seen, offset)
            if offset:
                self.more_row.remove(self._more_button)
            for album in albums:
                self.more_row.append(self._album_button(album))
            if self._offset is not None:  # a wide tile shows the whole shelf, so nothing would scroll
                self._more_button = Gtk.Button(label="more", focusable=False)
                self._more_button.connect("clicked", lambda *_: self._load_more())
                self.more_row.append(self._more_button)
            self.more.set_visible(bool(self.more_row.get_first_child()))

        params = {"include_groups": "album,single", "limit": 10, "offset": offset}
        self.app.api.get(f"/artists/{self._artist['id']}/albums", params, done, lambda exc: self._fail(gen, exc))

    def _album_button(self, album):
        pic = Thumb(self.MORE)
        btn = Gtk.Button(child=pic, focusable=False)
        btn.add_css_class("flat-cover")
        year = (album.get("release_date") or "")[:4]
        btn.set_tooltip_text(f"{album.get('name', '')}{' · ' + year if year else ''}")
        url = best_image(album.get("images"), 128)
        if url:
            self.app.images.load(url, pic.set_paintable, 2 * SMALL)
        else:
            pic.set_paintable(self.app.placeholder_texture())
        btn.connect("clicked", lambda *_: self.panel.open_album(album))
        return btn

    def _demo(self):
        from .demo import cover, tracks

        self.cover.set_paintable(cover())
        self._set_genres(["synthwave", "night drive"])
        self._set_next(tracks()[12:17])
        self.more_label.set_text("more by The Night Shift Ensemble")
        for i, track in enumerate(tracks()[:10]):
            pic = Thumb(self.MORE)
            pic.set_paintable(cover(i + 1, 96))
            pic.set_tooltip_text(track["title"])
            self.more_row.append(pic)
        self.more.set_visible(True)
