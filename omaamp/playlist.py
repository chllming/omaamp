"""The list tile: queue, library, For you and the song page, one search box over all of it, and setup."""

from __future__ import annotations

import random
import time

from gi.repository import Gdk, Gio, GLib, GObject, Gtk, Pango

from . import host
from . import spotify as sp
from .deck import LiveBars, button, fixed, lit
from .images import CARD, SMALL, Cover, Thumb, best_image
from .library import LIKED, fold, score, spans, words
from .menus import popup_menu
from .model import fmt_time
from .song import SongPage
from .theme import rgb_to_hex
from .tiles import quint

PAGE = 200
THUMB = 34
TYPING_MS = 350  # Spotify is asked once the typing pauses this long
GLIDE_S = 0.6
KINDS = (("playlists", "playlists"), ("albums", "albums"), ("artists", "artists"))
SORTS = (("recent", "recent"), ("name", "name"), ("size", "size"))
FACETS = ("all", "songs", "albums", "artists", "playlists")  # what a search shows
FEW = {"songs": 5}  # under "all" a section shows this many, others three; its own tab has the rest
PLAYABLE = ("track", "playlist", "album", "artist")
BACK, GRID, LIST, PIN, CLEAR, RELOAD, HERE = ("\U000F004D", "\U000F0570", "\U000F0279", "\U000F0403", "\U000F0156",
                                              "\U000F0450", "\U000F01A4")


class Item(GObject.Object):
    __gtype_name__ = "OmaampItem"

    # Properties (not plain attributes) so bound rows hear about changes:
    # GTK keeps a row bound while the same item stays at its position, so
    # covers and metadata that arrive later must notify the row themselves.
    current = GObject.Property(type=bool, default=False)
    art = GObject.Property(type=str, default="")
    sub = GObject.Property(type=str, default="")
    right = GObject.Property(type=str, default="")

    def __init__(self, kind, title, right="", data=None, index=-1, num="", sub="", art=None, group=None):
        super().__init__()
        self.kind = kind  # track | playlist | album | artist | section | message
        self.title = title
        self.right = right or ""
        self.data = data
        self.index = index  # its place in the queue, the playlist, or ``group``
        self.num = num
        self.sub = sub or ""
        self.art = art or ""
        self.group = group  # list of TrackInfo this row plays from (For You / search)


def filter_match(item, query):
    """Is ``query`` in this row? Every word, accents and case aside."""
    if item.kind in ("section", "message"):
        return False
    data = item.data or {}
    hay = fold(" ".join(str(s) for s in (item.title, data.get("artist"), data.get("album"), item.sub) if s))
    return all(w in hay for w in words(query))


def row_title(item, dense):
    artist = (item.data or {}).get("artist")
    return f"{item.title} · {artist}" if dense and artist else item.title


def jump_visible(top, bottom, height):
    return bottom <= 0 or top >= height


def can_autoscroll(now, last_scroll):
    return now - last_scroll >= 10


def marked(text: str, need: list[str], colour: str) -> str:
    """Pango markup with the letters the search matched picked out."""
    out, on = [], spans(text, need) if need else [False] * len(text)
    for i, c in enumerate(text):
        if on[i] and (i == 0 or not on[i - 1]):
            out.append(f'<span foreground="{colour}" underline="single">')
        out.append(GLib.markup_escape_text(c))
        if on[i] and (i + 1 == len(text) or not on[i + 1]):
            out.append("</span>")
    return "".join(out)


def many(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


class Shown:
    """What a list row and a grid card share: one item at a time, its picture, and the pointer's menu."""

    def _init_shown(self, panel):
        self.panel, self.item, self._notify = panel, None, []

    def bind(self, item: Item) -> None:
        self.unbind()
        self.item = item
        self._notify = [item.connect("notify::current", lambda *_: self._sync_current()),
                        item.connect("notify::art", lambda *_: self._sync_art()),
                        item.connect("notify::sub", lambda *_: self._sync_text()),
                        item.connect("notify::right", lambda *_: self._sync_text())]
        self._sync_text()
        self._sync_art()
        self._sync_current()

    def unbind(self) -> None:
        if self.item is not None:
            for handler in self._notify:
                self.item.disconnect(handler)
        self._notify, self.item = [], None
        self.picture.set_paintable(None)

    def _picture(self, size, url) -> None:
        item, app = self.item, self.panel.app
        if item.kind == "playlist" and str((item.data or {}).get("id")) == LIKED:
            self.picture.set_paintable(app.liked_texture())
        elif url:
            if app.images.cached(url, size) is None:
                self.picture.set_paintable(app.placeholder_texture())
            app.images.load(url, lambda tex: self.item is item and self.picture.set_paintable(tex), size,
                            lambda: self._on_screen() if self.item is item else None)
        else:
            self.picture.set_paintable(app.placeholder_texture())

    def _on_screen(self) -> bool:
        if not self.get_mapped():
            return False
        ok, rect = self.compute_bounds(self.panel.scroller)
        return ok and rect.origin.y < self.panel.scroller.get_height() and rect.origin.y + rect.size.height > 0


class Row(Gtk.Box, Shown):
    def __init__(self, panel: "PlaylistPanel"):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=9)
        self._init_shown(panel)
        self.num = Gtk.Label(xalign=1, width_chars=2)
        self.num.add_css_class("num")
        self.picture = self.thumb = Thumb(THUMB)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
        self.title = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=56)
        self.title.add_css_class("title")
        self.sub = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=56)
        self.sub.add_css_class("sub")
        text.append(self.title)
        text.append(self.sub)
        self.live = LiveBars(panel.app)
        self.right = Gtk.Label(xalign=1)
        self.right.add_css_class("num")
        for w in (self.num, self.thumb, text, self.live, self.right):
            self.append(w)
        # Scrolling can map/unmap virtual rows after the adjustment changes.
        self.connect("map", self._row_visibility)
        self.connect("unmap", self._row_visibility)

    def _row_visibility(self, *_):
        if self.item and self.item.current:
            self.panel._schedule_jump()

    def bind(self, item: Item) -> None:
        self.num.set_text(item.num)
        self.num.set_visible(bool(item.num) and not item.art)
        message = item.kind == "message"
        self.title.set_wrap(message)
        self.title.set_ellipsize(Pango.EllipsizeMode.NONE if message else Pango.EllipsizeMode.END)
        lit(self, item.kind == "section", "section")
        lit(self, message, "dim")
        super().bind(item)

    def _sync_text(self) -> None:
        item, need = self.item, self.panel.need
        if item is None:
            return
        plain = item.kind in ("section", "message")
        colour = self.panel.colour
        self.title.set_markup(marked(row_title(item, self.panel.dense), [] if plain else need, colour))
        self.sub.set_markup(marked(item.sub, [] if plain else need, colour))
        self.sub.set_visible(bool(item.sub) and not self.panel.dense)
        self.right.set_text(item.right)

    def _sync_art(self) -> None:
        item = self.item
        show = not self.panel.dense and (bool(item.art) or item.kind in ("playlist", "album", "artist"))
        self.thumb.set_visible(show)
        if show:
            self._picture(SMALL, item.art)

    def unbind(self) -> None:
        if self.panel._current_row is self:
            self.panel._current_row = None
            self.panel._schedule_jump()
        super().unbind()

    def _sync_current(self) -> None:
        on = self.item is not None and self.item.current
        lit(self, on, "current")
        self.live.set_visible(on)
        if on:
            self.panel._current_row = self
        elif self.panel._current_row is self:
            self.panel._current_row = None


class Card(Gtk.Box, Shown):
    """A cover with its name: the library as a wall of records."""

    def __init__(self, panel):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        self._init_shown(panel)
        self.picture = Cover()
        self.title = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=8, margin_top=3)
        self.title.add_css_class("title")
        self.sub = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=8)
        self.sub.add_css_class("sub")
        for w in (self.picture, self.title, self.sub):
            self.append(w)

    def _sync_text(self):
        if self.item is not None:
            self.title.set_text(self.item.title)
            self.sub.set_text(self.item.sub or " ")
            self.set_tooltip_text(" · ".join(b for b in (self.item.title, self.item.sub) if b))

    def _sync_art(self):
        self._picture(CARD, (self.item.data or {}).get("big") or self.item.art)

    def _sync_current(self):
        pass


class PlaylistPanel(Gtk.Box):
    TABS = (("queue", "queue"), ("library", "library"), ("foryou", "for you"), ("song", "song"))

    def __init__(self, app):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.app, self.library = app, app.library
        self.tab = "queue" if app._demo else app.prefs.get("tab", "library")
        if self.tab not in dict(self.TABS):
            self.tab = "library"
        self.page: dict | None = None  # the open playlist, album or artist
        self.query = ""
        self.need: list[str] = []  # the query's words, while searching
        self.facet = "all"  # one of FACETS, while searching
        self._found: list[tuple] = []  # the search's answer: (facet, [heading, rows…]), best section first
        self._facet_width = 0
        self._asking, self._refused = False, ""  # is Spotify still to answer; why it did not
        self.history: list[tuple] = []  # (tab, page, query, facet, scroll) to go back to
        self.provider = app.prefs.get("provider", "spotify")
        self.providers: list[dict] = []
        self.queue_dirty = True
        self._generation = 0
        self._current_item: Item | None = None
        self._cache: dict = {}
        self._online: dict[str, list] = {}  # query -> Spotify's answer
        self._typing = 0
        self._base: list[Item] = []  # the list the search started from ("in this list")
        self._chosen = False  # the user moved the selection since the results came
        self._foryou_key = None
        self._current_row = None
        self._by_path = {}
        self._open_tracks: list[dict] = []
        self._last_scroll = float("-inf")
        self._jump_pending = False
        self._glide = None
        self._want_scroll = None
        self._info = ""
        self._build()
        self.tabs[self.tab].set_active(True)
        self._sync_chrome()

    # ------------------------------------------------------------- building
    def _build(self):
        self.find = find = Gtk.Box(spacing=8)
        find.add_css_class("find")
        find.append(fixed("slash", "/"))
        self.search = Gtk.Entry(placeholder_text="search", hexpand=True)
        self.search.connect("changed", self._typed)
        self.search.connect("activate", lambda *_: self._entered())
        self.count = fixed("dim")
        find.append(self.search)
        find.append(self.count)
        self.clear_find = button(CLEAR, self.end_search, "quiet", "Clear (esc)")
        find.append(self.clear_find)
        self.append(find)

        bar = Gtk.Box()
        bar.add_css_class("bar")
        self.tabs: dict[str, Gtk.ToggleButton] = {}
        group = None
        for n, (key, text) in enumerate(self.TABS):
            tab = Gtk.ToggleButton(label=text, focusable=False, group=group, tooltip_text=f"{text} ({n + 1})")
            tab.add_css_class("tab")
            group = group or tab
            tab.connect("toggled", self._on_tab, key)
            tab.connect("clicked", self._tab_clicked, key)
            bar.append(tab)
            self.tabs[key] = tab
        self.append(bar)
        self.bar = bar

        kinds = Gtk.Box()  # while searching, in the same place: which kind of result
        kinds.add_css_class("bar")
        self.facets: dict[str, Gtk.ToggleButton] = {}
        group = None
        for key in FACETS:
            tab = Gtk.ToggleButton(child=Gtk.Label(label=key, use_markup=True), focusable=False, group=group,
                                   tooltip_text=f"{key} (tab)")
            tab.add_css_class("tab")
            group = group or tab
            tab.connect("toggled", self._on_facet, key)
            kinds.append(tab)
            self.facets[key] = tab
        # it may be wider than the narrowest tiles; then it slides
        self.facet_bar = Gtk.ScrolledWindow(child=kinds, hscrollbar_policy=Gtk.PolicyType.EXTERNAL,
                                            vscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True)
        self.append(self.facet_bar)

        self.shelf = Gtk.Box(margin_start=3, margin_end=3)  # library: what, in which order, covers or list
        self.kinds = {k: button(t, lambda k=k: self.set_kind(k), "quiet") for k, t in KINDS}
        for b in self.kinds.values():
            self.shelf.append(b)
        self.shelf.append(Gtk.Box(hexpand=True))
        self.sort = button("", self._next_sort, "quiet", "Sort: recent, name, size")
        self.shape = button(GRID, self.toggle_grid, "quiet small", "Covers or list (g)")
        self.shelf.append(self.sort)
        self.shelf.append(self.shape)
        self.append(self.shelf)
        self.provider_model = Gtk.StringList.new(["Spotify"])
        self.provider_dd = Gtk.DropDown(model=self.provider_model, focusable=False)
        self.provider_dd.connect("notify::selected", self._on_provider)
        self.append(self.provider_dd)

        self.crumb = Gtk.Box(spacing=8, margin_start=3, margin_end=8, margin_top=7, margin_bottom=5)
        self.crumb_cover = Thumb(48)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
        self.crumb_label = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=40)
        self.crumb_label.add_css_class("head")
        self.crumb_sub = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=60)
        self.crumb_sub.add_css_class("sub")
        text.append(self.crumb_label)
        text.append(self.crumb_sub)
        self.pin = button(PIN, self.toggle_pin, "quiet small", "Keep at the top of the library")
        for w in (button(BACK, self.go_back, "small", "Back (esc)"), self.crumb_cover, text, self.pin,
                  button("play", lambda: self.play_page(), "accent", "Play all of it")):
            self.crumb.append(w)
        self.append(self.crumb)

        self.store = Gio.ListStore(item_type=Item)
        self.selection = Gtk.MultiSelection(model=self.store)
        self.view = Gtk.ListView(model=self.selection)
        self.grid = Gtk.GridView(model=self.selection, min_columns=2, max_columns=12, enable_rubberband=False)
        self.sync_density()
        cards = Gtk.SignalListItemFactory()
        cards.connect("setup", lambda _f, li: li.set_child(Card(self)))
        cards.connect("bind", lambda _f, li: li.get_child().bind(li.get_item()))
        cards.connect("unbind", lambda _f, li: li.get_child().unbind())
        self.grid.set_factory(cards)
        self.grid.set_margin_start(5)
        self.grid.set_margin_end(5)
        self.stack = Gtk.Stack(vhomogeneous=False, hhomogeneous=False, vexpand=True)
        self.scrollers = {}
        for name, view in (("list", self.view), ("grid", self.grid)):
            view.connect("activate", self._on_activate)
            # one handler for all rows: a handler on each row would keep every row ever shown in memory
            click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
            click.connect("pressed", self._on_right)
            view.add_controller(click)
            scroller = Gtk.ScrolledWindow(child=view, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
            for event in ("changed", "value-changed"):
                scroller.get_vadjustment().connect(event, self._schedule_jump)
            wheel = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL,
                                              propagation_phase=Gtk.PropagationPhase.CAPTURE)
            wheel.connect("scroll", self._user_scroll)
            scroller.add_controller(wheel)
            drag = Gtk.GestureDrag(propagation_phase=Gtk.PropagationPhase.CAPTURE)
            drag.connect("drag-update", self._user_scroll)
            scroller.add_controller(drag)
            self.scrollers[name] = scroller
            self.stack.add_named(scroller, name)
        self.view.connect("map", self._mapped)
        self.song = SongPage(self.app, self)
        self.stack.add_named(self.song, "song")
        self.stack.add_named(self._build_setup(), "setup")
        self.append(self.stack)

        self.foot = foot = Gtk.Box(margin_start=10, margin_end=3)
        self.info = Gtk.Label(xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END, max_width_chars=30)
        self.info.add_css_class("dim")
        self.jump_btn = button(HERE, self.scroll_to_current_now, "small", "Show the playing song (l)")
        self.connect_btn = button("connect spotify", lambda: self.show_setup(True), "accent")
        self.clear_btn = button("clear", self.clear_queue, "quiet", "Clear the queue")
        self.reload_btn = button(RELOAD, self.reload, "small quiet", "Read again from Spotify")
        self.jump_btn.set_visible(False)
        for w in (self.info, self.jump_btn, self.connect_btn, self.clear_btn, self.reload_btn):
            foot.append(w)
        self.append(foot)

    def _build_setup(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.add_css_class("setup")
        h1 = Gtk.Label(label="connect spotify", xalign=0)
        h1.add_css_class("h1")
        intro = Gtk.Label(xalign=0, wrap=True)
        intro.set_max_width_chars(60)
        intro.set_text("Omaamp plays through the Spotify app and reads your library with a key of your own. "
                       "One time, about two minutes. Needs Spotify Premium.")
        intro.add_css_class("dim")
        box.append(h1)
        box.append(intro)

        def step(n, title, *extra):
            row = Gtk.Box(spacing=10)
            badge = Gtk.Label(label=str(n), valign=Gtk.Align.START)
            badge.add_css_class("step")
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5, hexpand=True)
            label = Gtk.Label(label=title, xalign=0, wrap=True)
            label.set_max_width_chars(50)
            label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
            col.append(label)
            for w in extra:
                col.append(w)
            row.append(badge)
            row.append(col)
            box.append(row)

        def copy_row(text, shown=""):
            row = Gtk.Box(spacing=6)
            if shown:
                row.append(Gtk.Label(label=shown, xalign=0, yalign=0, width_chars=8, margin_top=3))
            code = Gtk.Label(label=text, xalign=0, selectable=True, hexpand=True, wrap=True, max_width_chars=34,
                             wrap_mode=Pango.WrapMode.WORD_CHAR)
            code.add_css_class("code")
            copy = Gtk.Button(label="copy", valign=Gtk.Align.START)
            copy.connect("clicked", lambda *_: self._copy(text, shown))
            row.append(code)
            row.append(copy)
            return row

        self.app_state = Gtk.Label(xalign=0, wrap=True)
        self.app_state.set_max_width_chars(50)
        if host.MAC:
            self.app_get = Gtk.Button(label="get the spotify app", halign=Gtk.Align.START)
            self.app_get.connect("clicked", lambda *_: host.open_url(host.SPOTIFY_DOWNLOAD))
        else:
            self.app_get = copy_row(host.missing_spotify())
        step(1, "The Spotify app plays the music. Open it once and sign in.", self.app_state, self.app_get)

        dash = Gtk.Button(label="open spotify's developer page")
        dash.set_halign(Gtk.Align.START)
        dash.connect("clicked", lambda *_: host.open_url(sp.DASHBOARD_URL))
        rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        rows.append(copy_row("Omaamp", "name"))
        rows.append(copy_row("My music player", "about"))
        rows.append(copy_row(sp.OMAAMP_REDIRECT, "redirect"))
        if self.app.uses_engine:
            rows.append(copy_row(sp.CLIAMP_REDIRECT, "and"))
        rest = Gtk.Label(label="Add the redirect, tick Web API, accept the terms and save. "
                               "Omaamp on another computer already? Its Client ID works here too: go to 3.", xalign=0, wrap=True)
        rest.set_max_width_chars(50)
        rest.add_css_class("dim")
        step(2, "Make your key: an app of your own at Spotify, with these.", dash, rows, rest)

        entry_row = Gtk.Box(spacing=6)
        self.client_entry = Gtk.Entry(placeholder_text="Client ID (32 characters)", hexpand=True, width_chars=12)
        self.client_entry.set_text(sp.read_client_id())
        self.client_entry.connect("activate", lambda *_: self._connect())
        self.connect_go = Gtk.Button(label="connect")
        self.connect_go.add_css_class("accent")
        self.connect_go.connect("clicked", lambda *_: self._connect())
        entry_row.append(self.client_entry)
        entry_row.append(self.connect_go)
        step(3, "Copy the Client ID from the app you made, and press connect. Then press Agree in the browser.", entry_row)

        self.setup_status = Gtk.Label(xalign=0, wrap=True)
        self.setup_status.set_max_width_chars(60)
        self.setup_status.add_css_class("dim")
        box.append(self.setup_status)
        bottom = Gtk.Box(spacing=6)
        self.setup_cancel = Gtk.Button(label="cancel sign-in")
        self.setup_cancel.connect("clicked", lambda *_: self.app.cancel_sign_in())
        self.setup_cancel.set_visible(False)
        self.setup_close = Gtk.Button(label="back")
        self.setup_close.connect("clicked", lambda *_: self.show_setup(False))
        bottom.append(self.setup_cancel)
        bottom.append(Gtk.Box(hexpand=True))
        bottom.append(self.setup_close)
        box.append(bottom)
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_propagate_natural_height(True)
        scroller.set_child(box)
        return scroller

    def _copy(self, text: str, what: str = "") -> None:
        Gdk.Display.get_default().get_clipboard().set(text)
        self.set_setup_status(f"Copied {text}" + (". Paste it under Redirect URIs and press Add" if text.startswith("http")
                                                  else ""), "ok")

    def sync_setup(self) -> None:
        """Back at Omaamp: is the Spotify app here now, and is a Client ID waiting on the clipboard?"""
        here = host.spotify_installed()
        self.app_state.set_text("installed" if here else "not installed yet")
        (self.app_state.add_css_class if here else self.app_state.remove_css_class)("ok")
        (self.app_state.remove_css_class if here else self.app_state.add_css_class)("dim")
        self.app_get.set_visible(not here)
        if host.MAC or self.app.flow is not None or self.client_entry.get_text().strip():
            return  # a Mac asks the user before an app may read the clipboard: there they paste it themselves

        def got(clipboard, result):
            try:
                text = (clipboard.read_text_finish(result) or "").strip().lower()
            except GLib.Error:
                return
            if self.in_setup and sp.CLIENT_ID_RE.match(text) and not self.client_entry.get_text().strip():
                self.client_entry.set_text(text)
                self.set_setup_status("That is the Client ID you copied. Press connect.", "ok")

        Gdk.Display.get_default().get_clipboard().read_text_async(None, got)

    def _connect(self) -> None:
        cid = self.client_entry.get_text().strip().lower()
        if not sp.CLIENT_ID_RE.match(cid):
            self.set_setup_status("That doesn't look like a Client ID: it is 32 characters, digits and a–f.", "error")
            return
        self.app.start_sign_in(cid)

    def set_setup_status(self, text: str, kind: str = "info") -> None:
        self.setup_status.set_text(text)
        for cls in ("ok", "error", "dim"):
            self.setup_status.remove_css_class(cls)
        self.setup_status.add_css_class({"ok": "ok", "error": "error", "warn": "error"}.get(kind, "dim"))

    def set_signing_in(self, busy: bool) -> None:
        self.connect_go.set_sensitive(not busy)
        self.client_entry.set_sensitive(not busy)
        self.setup_cancel.set_visible(busy)

    def show_setup(self, show: bool) -> None:
        self.stack.set_visible_child_name("setup" if show else self._view_name())
        if show and not self.client_entry.get_text():
            self.client_entry.set_text(sp.read_client_id())
        if show:
            self.sync_setup()
        self._sync_chrome()

    # ------------------------------------------------------------- what is shown
    @property
    def in_setup(self) -> bool:
        return self.stack.get_visible_child_name() == "setup"

    def on_tab(self, name: str) -> bool:
        return self.tab == name and self.page is None and not self.query

    @property
    def on_queue(self) -> bool:
        return self.on_tab("queue")

    @property
    def colour(self) -> str:
        return rgb_to_hex(self.app.look.accent)

    def _overview(self) -> bool:
        """The library's front page, in the shape the Spotify index gives it."""
        return self.on_tab("library") and self.app.connect_mode or (self.on_tab("library") and self.app._demo)

    def _view_name(self) -> str:
        if self.on_tab("song"):
            return "song"
        return "grid" if self._overview() and self.app.prefs.get("grid", True) else "list"

    @property
    def scroller(self):
        return self.scrollers[self._view_name() if self._view_name() in self.scrollers else "list"]

    def _state(self):
        return self.tab, self.page, self.query, self.facet, self.scroller.get_vadjustment().get_value()

    def _go(self, page=None, query="") -> None:
        """Open a page over what is shown now; go_back() returns here."""
        self.history.append(self._state())
        del self.history[:-20]
        if self.app.window:
            self.app.window.tiles.grab_focus()  # keys belong to the page now, not to the search box
        self.page = page
        self._set_query(query)
        self._show()

    def _show(self, scroll=0.0) -> None:
        self._want_scroll, self._glide = scroll, None
        self._last_scroll = float("-inf")  # a new list: the playing song may be brought into view
        if self.in_setup:
            self.stack.set_visible_child_name("list")
        self._sync_chrome()
        self.reload(force=False)

    def go_back(self) -> bool:
        """One step back; False when there is nowhere to go."""
        if self.in_setup:
            self.show_setup(False)
            return True
        if self.query:
            self.end_search()
            return True
        if not self.history:
            if self.page is None:
                return False
            self.page = None
            self._show()
            return True
        self._return()
        return True

    def _return(self) -> None:
        tab, self.page, query, facet, scroll = self.history.pop()
        self._set_tab(tab)
        self._set_query(query, facet)
        self._show(scroll)

    def _set_tab(self, key: str) -> None:
        self.tab = self.app.prefs["tab"] = key
        if not self.tabs[key].get_active():
            self._quiet = True
            self.tabs[key].set_active(True)
            self._quiet = False

    _quiet = False

    def _on_tab(self, button_, key):
        if button_.get_active() and not self._quiet:
            self._open_tab(key)

    def _tab_clicked(self, _button, key):
        if self.tab == key and (self.page or self.query):  # the open tab: back to its front page
            self._open_tab(key)

    def _open_tab(self, key: str) -> None:
        self.tab = self.app.prefs["tab"] = key
        self.page = None
        self.history.clear()
        self._set_query("")
        self._show()

    def show_tab(self, key: str) -> None:
        if self.tabs[key].get_active():
            self._open_tab(key)
        else:
            self.tabs[key].set_active(True)

    def restyle(self) -> None:
        """The theme changed: rows carry its accent in their markup."""
        items = [self.store.get_item(i) for i in range(self.store.get_n_items())]
        self.store.splice(0, len(items), items)

    # --------------------------------------------------------------- helpers
    def sync_density(self):
        self.dense = self.app.prefs.get("pl_dense", False)
        lit(self.view, self.dense, "dense")
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", lambda _f, li: li.set_child(Row(self)))
        factory.connect("bind", self._bind)
        factory.connect("unbind", lambda _f, li: li.get_child().unbind())
        self.view.set_factory(factory)

    def _bind(self, _factory, list_item):
        item = list_item.get_item()
        list_item.get_child().bind(item)
        list_item.set_selectable(item.kind in PLAYABLE)
        list_item.set_activatable(item.kind in PLAYABLE)

    def _cache_key(self):
        return self.tab if not self.page else "", self.provider, (self.page or {}).get("id"), self.query

    def _set_items(self, items: list[Item], remember: bool = True) -> None:
        if self._current_item is not None:
            self._current_item.current = False
        self._by_path = {}
        for item in items:
            if item.kind == "track" and (path := (item.data or {}).get("path")):
                self._by_path.setdefault(path, item)
        self.store.splice(0, self.store.get_n_items(), items)
        self._current_item = None
        self._glide = None
        if remember:
            self._cache[self._cache_key()] = [items, ""]
            while len(self._cache) > 40:
                self._cache.pop(next(iter(self._cache)))
        self.mark_current()
        if self._want_scroll is not None:
            GLib.idle_add(self._restore_scroll, self._want_scroll)
            self._want_scroll = None

    def _restore_scroll(self, value):
        self.scroller.get_vadjustment().set_value(value)
        return GLib.SOURCE_REMOVE

    def _message(self, text: str) -> None:
        self._set_items([Item("message", text)], remember=False)

    def set_info(self, text: str, error: bool = False) -> None:
        self._info = text
        self.info.set_text(text)
        self.info.set_tooltip_text(text or None)
        lit(self.info, error, "error")
        if not error:
            entry = self._cache.get(self._cache_key())
            if entry is not None:
                entry[1] = text

    def _sync_chrome(self) -> None:
        setup = self.in_setup
        app, prefs = self.app, self.app.prefs
        self.clear_find.set_visible(bool(self.query))
        self.crumb.set_visible(self.page is not None and not self.query and not setup)
        overview = self._overview() and not setup
        self.shelf.set_visible(overview)
        for key, b in self.kinds.items():
            lit(b, key == self.kind)
        self.sort.set_label(prefs.get("sort", "recent"))
        self.shape.set_label(LIST if prefs.get("grid", True) else GRID)
        self.provider_dd.set_visible(self.on_tab("library") and len(self.providers) > 1 and not setup
                                     and not app.connect_mode)
        self.clear_btn.set_visible(self.on_queue and not setup and not app.connect_mode and not app._demo)
        self.reload_btn.set_visible(not self.on_tab("song") and not setup)
        self.foot.set_visible(not setup and not self.on_tab("song"))
        self.bar.set_visible(not setup and not self.query)
        self.facet_bar.set_visible(not setup and bool(self.query))
        self.find.set_visible(not setup)
        need = (not app.api.connected) or app.model.needs_auth
        self.connect_btn.set_visible(need and not setup and not app._demo)
        if not setup and self.stack.get_visible_child_name() != self._view_name():
            self.stack.set_visible_child_name(self._view_name())
        if self.page:
            self._sync_crumb()
        self._schedule_jump()

    def _sync_crumb(self) -> None:
        page = self.page
        self.crumb_label.set_text(page.get("name", ""))
        self.crumb_label.set_tooltip_text(page.get("name") or None)
        self.crumb_sub.set_text(page.get("sub") or "")
        self.crumb_sub.set_visible(bool(page.get("sub")))
        self.crumb_sub.set_tooltip_text(page.get("desc") or None)
        self.pin.set_visible(self.app.connect_mode and page.get("id") != LIKED)
        lit(self.pin, page.get("id") in self.app.prefs.get("pins", []))
        art = page.get("big") or page.get("art")
        self.crumb_cover.set_paintable(self.app.liked_texture() if page.get("id") == LIKED
                                       else self.app.placeholder_texture())
        if art:
            self.app.images.load(art, lambda tex: self.page is page and self.crumb_cover.set_paintable(tex), 2 * SMALL)

    def _provider_name(self) -> str:
        for p in self.providers:
            if p.get("key") == self.provider:
                return p.get("name", self.provider)
        return self.provider.capitalize()

    def _fail(self, exc, what: str) -> None:
        if getattr(exc, "needs_auth", False):
            self.app.set_needs_auth(True)
            self._message("Spotify isn't connected yet. Click connect spotify below; it takes one browser approval.")
            self.set_info("Spotify not connected", error=True)
        elif getattr(exc, "code", "") == "timeout":
            self._message(f"{what}: cliamp didn't answer in time. Spotify may be rate-limiting the shared client ID; "
                          "connect Spotify with your own app to fix that.")
            self.set_info("timed out", error=True)
        else:
            self._message(f"{what} failed: {exc}")
            self.set_info(str(exc), error=True)
        self._sync_chrome()

    def reload(self, force: bool = True) -> None:
        app = self.app
        if self.query:
            self.run_search(force)
            return
        if self.on_tab("song"):
            self.song.refresh(force)
            return
        if app._demo:
            self.demo_view()
            return
        if self.on_tab("foryou"):
            self.load_foryou(force)
            return
        if not app.model.connected:
            self._message("waiting for the cliamp engine…")
            return
        if self.on_tab("library") and app.connect_mode:
            self.show_library(force)
            return
        if not self.providers and not app.connect_mode:
            self.load_providers()
        if self.provider == "spotify" and not self.on_queue and not sp.read_client_id():
            # The shared client ID is throttled (24 h Retry-After) and a
            # library call would wedge cliamp; send people to setup instead.
            self._message("Connect Spotify first: Omaamp needs your own Spotify app because Spotify throttles "
                          "the shared client ID. Click connect spotify below.")
            self.set_info("")
            self._sync_chrome()
            return
        cached = self._cache.get(self._cache_key())
        if not force and cached and not (self.on_queue and self.queue_dirty):
            self._set_items(cached[0], remember=False)
            self.set_info(cached[1])
            if self.on_queue:
                self.scroll_to_current()
            return
        if self.page:
            self.load_page(self.page)
        elif self.on_queue:
            self.load_queue(force=force)
        else:
            self.load_library()

    # ------------------------------------------------------------- providers
    def load_providers(self) -> None:
        def done(value):
            result, _snap = value
            providers = [p for p in result.get("providers", []) if p.get("key") != "local"]
            if not providers:
                return
            self.providers = providers
            keys = [p["key"] for p in providers]
            self.provider_model.splice(0, self.provider_model.get_n_items(), [p["name"] for p in providers])
            if self.provider not in keys:
                self.provider = "spotify" if "spotify" in keys else keys[0]
            self.provider_dd.set_selected(keys.index(self.provider))
            self._sync_chrome()

        self.app.engine.call("provider.list", {}, done, lambda e: None)

    def _on_provider(self, dd, _pspec):
        idx = dd.get_selected()
        if idx == Gtk.INVALID_LIST_POSITION or idx >= len(self.providers):
            return
        key = self.providers[idx]["key"]
        if key == self.provider:
            return
        self.provider = key
        self.app.prefs["provider"] = key
        self.page = None
        self.query = ""
        self._sync_chrome()
        self.reload()

    # ----------------------------------------------------------------- queue
    def load_queue(self, force=False) -> None:
        if self.app.connect_mode:
            if self.get_mapped():
                self._load_queue_connect(force=force)
            else:
                self.queue_dirty = True
            return
        self._generation += 1
        gen = self._generation
        tracks: list[dict] = []

        def page(offset: int):
            self.app.engine.call("queue.list", {"offset": offset, "limit": 500}, lambda v: got(v, offset),
                                 lambda e: self._fail(e, "Queue"))

        def got(value, offset):
            if gen != self._generation or not self.on_queue:
                return
            result, _snap = value
            batch = result.get("tracks") or []
            tracks.extend(batch)
            if batch and len(tracks) < int(result.get("total") or 0):
                page(offset + len(batch))
                return
            self.queue_dirty = False
            items, secs = [], 0
            for i, t in enumerate(tracks):
                dur = int(t.get("duration_secs") or 0)
                secs += dur
                items.append(Item("track", t.get("title") or t.get("path", "?"), fmt_time(dur) if dur else "", t, i,
                                  f"{i + 1}", sub=_sub(t), art=t.get("album_art_url")))
            if not items:
                self._message("the queue is empty: pick something from the library, or press / to search")
            else:
                self._set_items(items)
                self.scroll_to_current()
            self.set_info(f"{len(items)} tracks · {fmt_time(secs)}")

        page(0)

    def _load_queue_connect(self, force=False) -> None:
        self._generation += 1
        gen = self._generation

        def done(data):
            if gen != self._generation or not self.on_queue:
                return
            self.queue_dirty = False
            rows = []
            current = sp.track_info(data.get("currently_playing") or {}) if data.get("currently_playing") else None
            queued = [t for t in (sp.track_info(i or {}) for i in data.get("queue") or []) if t]
            tracks = ([current] if current else []) + queued
            for i, t in enumerate(tracks):
                dur = t.get("duration_secs")
                item = Item("track", t["title"], fmt_time(dur) if dur else "", t, i, "▶" if i == 0 and current else f"{i}",
                            sub=_sub(t), art=t.get("album_art_url"), group=tracks)
                rows.append(item)
            if rows:
                self._set_items(rows, remember=False)
                self.scroll_to_current()
            else:
                self._message("nothing queued: play something from the library, or press / to search")
            device = self.app.model.snapshot.get("device") or "no device"
            self.set_info(f"up next on {device}" if self.app.model.snapshot.get("device") else "nothing playing")

        def fail(exc):
            if gen == self._generation and self.on_queue:
                self._fail(exc, "Queue")

        self.app.request_queue(done, fail, force=force)

    def mark_current(self):
        model = self.app.model
        if self.on_queue and not self.app.connect_mode:
            idx = model.index
            item = self.store.get_item(idx) if model.track and 0 <= idx < self.store.get_n_items() else None
            if item and (item.kind != "track" or item.index != idx):
                item = None
        else:
            item = self._by_path.get(model.track.get("path"))
        if self._current_item is not item:
            if self._current_item:
                self._current_item.current = False
            self._current_item = item
            if item:
                item.current = True
        self._schedule_jump()

    def _user_scroll(self, *_):
        self._last_scroll = time.monotonic()
        self._glide = None
        return False

    def _schedule_jump(self, *_):
        if not self._jump_pending:
            self._jump_pending = True
            GLib.idle_add(self._update_jump)

    def _update_jump(self):
        self._jump_pending = False
        item, row = self._current_item, self._current_row
        show = bool(item and self.view.get_mapped())
        if show and row and row.get_mapped():
            ok, rect = row.compute_bounds(self.scroller)
            if ok:
                show = jump_visible(rect.origin.y, rect.origin.y + rect.size.height, self.scroller.get_height())
        if self.jump_btn.get_visible() != show:
            self.jump_btn.set_visible(show)

    def scroll_to_current_now(self):
        self.scroll_to_current(force=True)

    def scroll_to_current(self, force=False):
        """Glide until the playing song sits a third down the list, unless the user is browsing."""
        if not self._current_item or not self.view.get_mapped():
            return
        if not force and not can_autoscroll(time.monotonic(), self._last_scroll):
            return
        pos = _find(self.selection, self._current_item)
        if pos is None:
            return
        adj, n = self.scroller.get_vadjustment(), self.store.get_n_items()
        page, whole = adj.get_page_size(), adj.get_upper()
        if self.app.window and self.app.window.animate and page > 0 and whole > page:
            each = whole / n
            goal = round((pos * each - page * 0.3) / each) * each
            self._glide = [None, adj.get_value(), max(0.0, min(whole - page, goal))]
            self.app.window.kick_frames()
        else:
            self.view.scroll_to(pos, Gtk.ListScrollFlags.NONE, None)
        self._schedule_jump()

    def step(self, now: float) -> None:
        """Called every frame: the glide, and the live bars on the playing row."""
        if self._glide:
            if self._glide[0] is None:
                self._glide[0] = now
            t, a, b = self._glide
            u = (now - t) / GLIDE_S
            self.scroller.get_vadjustment().set_value(a + (b - a) * quint(u))
            if u >= 1:
                self._glide = None
        if self._current_row is not None:
            self._current_row.live.queue_draw()
        if self.query and self.get_width() != self._facet_width:  # resized: is there room for the numbers now?
            self._sync_facets()

    def clear_queue(self) -> None:
        rev = self.app.model.snapshot.get("playlist_revision")
        self.app.engine.call("queue.clear", {"if_revision": rev} if rev else {}, self.app.after_op, self.app.op_failed)

    # --------------------------------------------------------------- library
    @property
    def kind(self) -> str:
        kind = self.app.prefs.get("shelf", "playlists")
        return kind if kind in dict(KINDS) else "playlists"

    def set_kind(self, kind: str) -> None:
        self.app.prefs["shelf"] = kind
        self.app.prefs.save()
        self._show()

    def _next_sort(self) -> None:
        keys = [k for k, _t in SORTS]
        self.app.prefs["sort"] = keys[(keys.index(self.app.prefs.get("sort", "recent")) + 1) % len(keys)]
        self.app.prefs.save()
        self._show()

    def toggle_grid(self) -> None:
        if not self._overview():
            return
        self.app.prefs["grid"] = not self.app.prefs.get("grid", True)
        self.app.prefs.save()
        self._show()

    def toggle_pin(self) -> None:
        pid = (self.page or {}).get("id")
        if pid:
            self.set_pin(pid, pid not in self.app.prefs.get("pins", []))

    def set_pin(self, pid: str, on: bool) -> None:
        pins = [p for p in self.app.prefs.get("pins", []) if p != pid]
        self.app.prefs["pins"] = [pid, *pins] if on else pins
        self.app.prefs.save()
        self.app.model.say("pinned to the top" if on else "unpinned")
        self._sync_chrome()
        if self._overview():
            self.show_library()

    def _used(self, pid: str) -> None:
        """Remember what was opened or played last, for the "recent" order."""
        used = {**self.app.prefs.get("used", {}), pid: int(time.time())}
        self.app.prefs["used"] = dict(sorted(used.items(), key=lambda kv: -kv[1])[:200])
        self.app.prefs.save()

    def shelf_entries(self) -> list[dict]:
        """The chosen shelf in the chosen order, pins first."""
        lib, prefs = self.library, self.app.prefs
        if self.kind == "playlists":
            entries = ([lib.liked()] if lib.data["liked_total"] else []) + lib.playlists
        elif self.kind == "albums":
            entries = list(lib.albums)
        else:
            entries = [artist_entry(a) for a in lib.artists]
        used, pins = prefs.get("used", {}), prefs.get("pins", [])
        order = prefs.get("sort", "recent")
        if order == "name":
            entries = sorted(entries, key=lambda e: fold(e["name"]))
        elif order == "size":
            entries = sorted(entries, key=lambda e: -(e.get("track_count") or 0))
        else:
            entries = sorted(entries, key=lambda e: -used.get(e["id"], 0))
        return sorted(entries, key=lambda e: pins.index(e["id"]) if e["id"] in pins else len(pins))

    def show_library(self, force: bool = False) -> None:
        lib = self.library
        self._generation += 1
        if force:
            self._cache.clear()
        started = lib.refresh(self.app.api, self._library_changed, force=force or lib.empty)
        if lib.empty:
            self._message("reading your Spotify library…" if started or lib.syncing else
                          "No playlists yet. Save or follow some in Spotify and they appear here.")
            self.set_info(lib.progress)
            return
        pins = self.app.prefs.get("pins", [])
        self._set_items([Item(kind_of(e), e["name"], str(e.get("track_count") or ""), e,
                              sub=("★ " if e["id"] in pins else "") + (e.get("sub") or ""), art=e.get("art") or "")
                         for e in self.shelf_entries()], remember=False)
        self._library_info()
        self.app.set_needs_auth(False)

    def _library_info(self) -> None:
        lib = self.library
        self.set_info(lib.progress or f"{many(len(lib.playlists), 'playlist')} · {many(len(lib.albums), 'album')} · "
                      f"{many(len(lib.songs), 'song')}")

    def _library_changed(self, kind: str) -> None:
        if kind in ("lists", "songs"):
            GLib.idle_add(lambda: (self.song.sync_where(), GLib.SOURCE_REMOVE)[1])
        if self._overview() and not self.app._demo:
            if kind in ("progress", "stopped"):
                self._library_info()
            elif kind == "lists" or self.kind == "artists" or not self.library.progress:
                value = self.scroller.get_vadjustment().get_value()
                self._want_scroll = value
                self.show_library()
            if kind == "stopped" and self.library.empty:
                self._message("Spotify did not answer. Press the reload button below to try again.")

    def load_library(self) -> None:
        """The engine's own library listing (no Web API account)."""
        self._generation += 1
        gen = self._generation
        provider = self.provider
        self._message(f"Loading {self._provider_name()} library…")
        self.set_info("")
        playlists: list[dict] = []

        def page(offset: int):
            self.app.engine.call(
                "provider.playlists", {"provider": provider, "offset": offset, "limit": PAGE},
                lambda v: got(v, offset), lambda e: gen == self._generation and self._fail(e, "Library"), timeout=45,
            )

        def got(value, offset):
            if gen != self._generation:
                return
            result, _snap = value
            batch = result.get("playlists") or []
            playlists.extend(batch)
            if batch and len(playlists) < int(result.get("total") or 0):
                page(offset + len(batch))
                return
            if provider == "spotify":
                self.app.set_needs_auth(False)
            items, section = [], None
            for pl in playlists:
                sec = pl.get("section") or "Playlists"
                if sec != section:
                    section = sec
                    items.append(Item("section", sec.upper()))
                count = pl.get("track_count")
                pid = str(pl.get("id", ""))
                item = Item("playlist", pl.get("name") or pid or "?", f"{count}" if count else "", pl,
                            sub="Album" if pid.startswith("spotify:album:") else "")
                items.append(item)
            if not playlists:
                self._message("No playlists found. Save or follow playlists in Spotify to see them here.")
            else:
                self._set_items(items)
            self.set_info(f"{len(playlists)} playlists & albums · double-click to open")
            self._sync_chrome()

        page(0)

    # --------------------------------------------------------------- pages
    def open_playlist_item(self, pl: dict) -> None:
        if pl.get("id") != LIKED:
            self._used(str(pl.get("id", "")))
        self._go(pl)

    def open_album(self, album: dict) -> None:
        """``album`` as the Web API or the library describes it."""
        aid = str(album.get("id") or "")
        if not aid.startswith("spotify:album:"):
            from .library import album_entry

            album = album_entry(album)
        self.open_playlist_item(album)

    def open_artist(self, name: str, artist_id: str = "", art: str = "") -> None:
        self._go(artist_entry({"name": name, "id": artist_id or self.library.data["artist_ids"].get(name, ""),
                               "art": art, "count": len(self.library.by_artist(name))}))

    def load_page(self, page: dict) -> None:
        if page.get("artist_page"):
            self._load_artist(page)
        elif self.app.connect_mode or self.app.api.connected:
            self._load_tracks_connect(page)
        else:
            self.load_playlist_tracks(page)

    def load_playlist_tracks(self, pl: dict) -> None:
        self._generation += 1
        gen = self._generation
        provider = pl.get("provider") or self.provider
        self._message(f"Loading {pl.get('name', '')}…")
        tracks: list[dict] = []

        def page(offset: int):
            self.app.engine.call(
                "provider.tracks", {"provider": provider, "playlist": pl.get("id"), "offset": offset, "limit": PAGE},
                lambda v: got(v, offset), lambda e: gen == self._generation and self._fail(e, "Playlist"), timeout=45,
            )

        def got(value, offset):
            if gen != self._generation:
                return
            result, _snap = value
            batch = result.get("tracks") or []
            tracks.extend(batch)
            if batch and len(tracks) < int(result.get("total") or 0):
                page(offset + len(batch))
                return
            items, secs = [], 0
            for i, t in enumerate(tracks):
                dur = int(t.get("duration_secs") or 0)
                secs += dur
                items.append(Item("track", t.get("title") or "?", fmt_time(dur) if dur else "", t, i, f"{i + 1}", sub=_sub(t)))
            if items:
                self._set_items(items)
            else:
                self._message("No playable tracks here. Spotify only lists items of playlists you own or collaborate on.")
            self.set_info(f"{len(items)} tracks · {fmt_time(secs)} · double-click plays from there")

        page(0)

    @staticmethod
    def _track_items(tracks, start=0) -> list[Item]:
        return [Item("track", t.get("title") or "?", _length(t), t, i, f"{i + 1}", sub=_sub(t),
                     art=t.get("album_art_url")) for i, t in enumerate(tracks[start:], start)]

    def _more_tracks(self, tracks: list[dict]) -> None:
        """The rest of a list whose first songs are shown: selection and scroll stay."""
        more, self._open_tracks = self._track_items(tracks, len(self._open_tracks)), tracks
        for item in more:
            self._by_path.setdefault(item.data.get("path"), item)
        self.store.splice(self.store.get_n_items(), 0, more)
        self._cache[self._cache_key()] = [[self.store.get_item(i) for i in range(self.store.get_n_items())], ""]
        self.mark_current()
        self._tracks_info(tracks)

    def _tracks_shown(self, tracks: list[dict]) -> None:
        self._open_tracks = tracks
        items = self._track_items(tracks)
        if items:
            self._set_items(items)
        else:
            self._message("no songs to show")
        self._tracks_info(tracks)

    def _tracks_info(self, tracks) -> None:
        secs = sum(int(t.get("duration_secs") or 0) for t in tracks)
        self.set_info(f"{many(len(tracks), 'song')} · {fmt_time(secs)}")

    def _load_tracks_connect(self, pl: dict) -> None:
        self._generation += 1
        gen = self._generation
        api = self.app.api
        pid = str(pl.get("id", ""))
        self._open_tracks = []
        known = self.library.tracks_of(pid)
        if known is not None:
            self._tracks_shown(known)
            return
        self._message(f"loading {pl.get('name', '')}…")
        self.set_info("")

        def first(rows):
            """A long list shows its first songs while the rest is on its way."""
            if gen == self._generation:
                self._tracks_shown([t for t in rows if t])
                self.set_info(f"loading the rest of {pl.get('track_count') or 'them'}…")
            return GLib.SOURCE_REMOVE

        def pages(path, make, max_pages=40):
            out, url, params, n = [], path, {"limit": 50}, 0
            while url and n < max_pages:
                data = api.get_sync(url, params)
                params = None
                out += [make(i) for i in data.get("items") or [] if i]
                url, n = data.get("next"), n + 1
                if n == 1 and url:
                    GLib.idle_add(first, list(out))
            return out

        def work():
            if pid == LIKED:
                return pages("/me/tracks", lambda i: sp.track_info(i.get("track") or {}))
            if pid.startswith("spotify:album:"):
                album = api.get_sync(f"/albums/{pid.rsplit(':', 1)[-1]}")
                items = list((album.get("tracks") or {}).get("items") or [])
                nxt = (album.get("tracks") or {}).get("next")
                while nxt:
                    page = api.get_sync(nxt)
                    items += page.get("items") or []
                    nxt = page.get("next")
                return [sp.track_info(t, album) for t in items]
            return pages(f"/playlists/{pid}/items", lambda i: sp.track_info(i.get("item") or i.get("track") or {}))

        def done(tracks):
            if gen == self._generation:
                tracks = [t for t in tracks if t]
                if self._open_tracks:  # the first ones are there: add, do not jump
                    self._more_tracks(tracks)
                else:
                    self._tracks_shown(tracks)

        def failed(exc):
            if gen != self._generation:
                return
            if getattr(exc, "status", 0) in (403, 404):
                self._message("Spotify only lists the songs of playlists you own or collaborate on. "
                              "play still plays this one.")
                self.set_info("")
            else:
                self._fail(exc, "playlist")

        api.run(work, done, failed)

    def _load_artist(self, page: dict) -> None:
        """An artist: your songs, their best known ones, their records."""
        self._generation += 1
        gen, api, name = self._generation, self.app.api, page["name"]
        mine = self.library.by_artist(name)
        self._open_tracks = mine
        first = self._section("yours", mine)
        self._set_items(first or [Item("message", f"loading {name}…")], remember=False)
        self.set_info("")

        def work():
            aid = page.get("artist_id")
            if not aid:
                found = api.get_sync("/search", {"q": f'artist:"{name}"', "type": "artist", "limit": 5})
                hits = [a for a in (found.get("artists") or {}).get("items") or [] if a]
                aid = next((a["id"] for a in hits if fold(a.get("name")) == fold(name)), hits[0]["id"] if hits else "")
            songs = api.get_sync("/search", {"q": f'artist:"{name}"', "type": "track", "limit": 10})
            albums = api.get_sync(f"/artists/{aid}/albums", {"include_groups": "album,single", "limit": 10}) if aid else {}
            return _tracks((songs.get("tracks") or {}).get("items")), albums.get("items") or []

        def done(value):
            if gen != self._generation:
                return
            songs, albums = value
            have = {t["path"] for t in mine}
            items = list(first) + self._section("popular", [t for t in songs if t["path"] not in have])
            seen, records = set(), []
            for a in albums:
                if a and a.get("id") and a["id"] not in seen:
                    seen.add(a["id"])
                    records.append(a)
            items += self._records("records", records)
            self._open_tracks = mine or songs
            self._set_items(items or [Item("message", "nothing found")])
            self.set_info((f"{many(len(mine), 'song')} of yours · " if mine else "") + many(len(records), "record"))

        api.run(work, done, lambda e: gen == self._generation and (self.set_info(str(e), error=True) if first
                                                                   else self._fail(e, "artist")))

    def play_page(self) -> None:
        if self.page and self.page.get("artist_page"):
            self.app.play_tracks(self._open_tracks, 0)
        else:
            self.play_playlist(self.page)

    def _play_liked(self, start: int = 0) -> None:
        tracks = self.library.tracks_of(LIKED)
        if tracks:
            self.app.play_tracks(tracks[start:], 0)
            return
        api = self.app.api

        def work():
            data = api.get_sync("/me/tracks", {"limit": 50, "offset": start})
            return [sp.track_info(i.get("track") or {}) for i in data.get("items") or []]

        api.run(work, lambda tracks: self.app.play_tracks([t for t in tracks if t], 0),
                lambda e: self.app.connect_error(e))

    def play_playlist(self, pl: dict | None, start: int = 0) -> None:
        if not pl:
            return
        if self.app.connect_mode:
            pid = str(pl.get("id", ""))
            self.app.model.say(f"Playing {pl.get('name', '')}", 2.5)
            if pid == "YOUR MUSIC":
                tracks = getattr(self, "_open_tracks", []) if (self.page or {}).get("id") == pid else []
                if tracks:
                    self.app.play_tracks(tracks, start)
                else:
                    self._play_liked(start)
            elif pid.startswith("spotify:album:"):
                self.app.connect.play_context(pid, start if start else None)
            else:
                self.app.connect.play_context(pl.get("uri") or f"spotify:playlist:{pid}", start if start else None)
            self.queue_dirty = True
            return
        provider = pl.get("provider") or self.provider
        self.app.model.say(f"LOADING {pl.get('name', '').upper()}", 3)

        def done(value):
            self.app.after_op(value)
            _result, snap = value
            self.queue_dirty = True
            if start > 0:
                params = {"index": start}
                rev = (snap or {}).get("playlist_revision")
                if rev:
                    params["if_revision"] = rev
                self.app.engine.call("queue.play", params, self.app.after_op, self.app.op_failed)

        self.app.engine.call("provider.load", {"provider": provider, "playlist": pl.get("id")}, done,
                             self.app.op_failed, timeout=60)

    # --------------------------------------------------------------- for you
    def load_foryou(self, force: bool = False) -> None:
        api = self.app.api
        if not api.connected:
            self._message("For you uses your Spotify listening: more by the current artist, picks in the same genres, "
                          "your top tracks and what you played recently. Click Connect Spotify below to turn it on.")
            self.set_info("")
            self._sync_chrome()
            return
        track = self.app.model.track
        key = (track.get("path"), self.app.artist_info.get("id"))
        cached = self._cache.get(("foryou",))
        if cached and not force and key == self._foryou_key:
            self._set_items(cached[0], remember=False)
            self.set_info(cached[1])
            return
        self._foryou_key = key
        self._generation += 1
        gen = self._generation
        self._message("Finding music for you…")
        artist_hint = dict(self.app.artist_info)
        tid = sp.spotify_id(track.get("path", ""), "track")

        def work():
            sections = []
            artist = artist_hint
            if tid and not artist:
                t = api.get_sync(f"/tracks/{tid}")
                if t.get("artists"):
                    artist = api.get_sync(f"/artists/{t['artists'][0]['id']}")
            genres = list(artist.get("genres") or [])
            if artist.get("name"):
                res = api.get_sync("/search", {"q": f'artist:"{artist["name"]}"', "type": "track", "limit": 10})
                sections.append((f"more by {artist['name']}", _tracks(res.get("tracks", {}).get("items"))))
            if not genres:
                top_artists = api.get_sync("/me/top/artists", {"time_range": "medium_term", "limit": 10})
                for a in top_artists.get("items") or []:
                    genres += [g for g in a.get("genres") or [] if g not in genres]
            for g in genres[:2]:
                res = api.get_sync("/search", {"q": f'genre:"{g}"', "type": "track", "limit": 10,
                                               "offset": random.randint(0, 40)})
                picks = [t for t in _tracks(res.get("tracks", {}).get("items"))
                         if not artist.get("name") or artist["name"] not in t.get("artist", "")]
                if picks:
                    sections.append((f"in the same vein · {g}", picks))
            top = api.get_sync("/me/top/tracks", {"time_range": "short_term", "limit": 20})
            sections.append(("your top songs, last 4 weeks", _tracks(top.get("items"))))
            recent = api.get_sync("/me/player/recently-played", {"limit": 30})
            seen, rec = set(), []
            for it in recent.get("items") or []:
                info = sp.track_info(it.get("track") or {})
                if info and info["path"] not in seen:
                    seen.add(info["path"])
                    rec.append(info)
            sections.append(("recently played", rec[:20]))
            return [(title, tracks) for title, tracks in sections if tracks]

        def done(sections):
            if gen != self._generation or not self.on_tab("foryou"):
                return
            items, n = [], 0
            for title, tracks in sections:
                items.append(Item("section", title))
                for i, t in enumerate(tracks):
                    dur = t.get("duration_secs")
                    items.append(Item("track", t["title"], fmt_time(dur) if dur else "", t, i, sub=_sub(t),
                                      art=t.get("album_art_url"), group=tracks))
                    n += 1
            info = f"{n} suggestions"
            if items:
                self._set_items(items, remember=False)
                self._cache[("foryou",)] = [items, info]
            else:
                self._message("Nothing to suggest yet. Play a few songs and come back.")
            self.set_info(info)

        def fail(exc):
            if gen == self._generation:
                self._message(f"Couldn't load suggestions: {exc}")
                self.set_info(str(exc), error=True)

        api.run(work, done, fail)

    # ---------------------------------------------------------------- search
    def focus_search(self) -> None:
        if self.in_setup:
            self.show_setup(False)
        self.search.grab_focus()

    def searching(self) -> bool:
        focus = self.get_root().get_focus() if self.get_root() else None
        return bool(self.query) or (focus is not None and focus.is_ancestor(self.search))

    def _set_query(self, text: str, facet: str = "all") -> None:
        """Change the box without starting a search from its changed signal."""
        self._set_facet(facet)
        self.query, self.need = text, words(text)
        if self.search.get_text() != text:
            self._quiet = True
            self.search.set_text(text)
            self._quiet = False
        if not text:
            self.count.set_text("")
            if self._typing:
                GLib.source_remove(self._typing)
                self._typing = 0

    def _typed(self, entry) -> None:
        if self._quiet:
            return
        text = entry.get_text()
        if not text.strip():
            if self.query:
                self._leave_search()
            return
        if not self.query:  # remember the list the search started in
            self.history.append(self._state())
            self._base = [self.store.get_item(i) for i in range(self.store.get_n_items())]
        self.query, self.need, self._chosen = text, words(text), False
        self._sync_chrome()
        self.run_search()

    def _leave_search(self) -> None:
        self._set_query("")
        self._base = []
        if self.history:
            self._return()
        else:
            self._show()

    def end_search(self) -> None:
        self.app.window.tiles.grab_focus()
        if self.query:
            self._leave_search()

    def _entered(self) -> None:
        """Enter: play or open the selected result."""
        if self.query and not self.app.connect_mode and not self.app.api.connected and not self._chosen \
                and self.provider == "spotify" and not self.app._demo:
            self._engine_search(self.query)
            return
        self.activate_selected()

    def search_key(self, name: str) -> bool:
        """Keys the list wants while the box has the focus."""
        if name in ("tab", "iso_left_tab") and self.query:
            step = 1 if name == "tab" else -1
            self.show_facet(FACETS[(FACETS.index(self.facet) + step) % len(FACETS)])
            return True
        if name in ("down", "up", "page_down", "page_up"):
            self.move({"down": 1, "up": -1, "page_down": 8, "page_up": -8}[name])
            self._chosen = True
            return True
        return False

    # -- which kind of result is shown
    def _set_facet(self, key: str) -> None:
        self.facet = key
        if not self.facets[key].get_active():
            self._quiet = True
            self.facets[key].set_active(True)
            self._quiet = False

    def _on_facet(self, tab, key) -> None:
        if tab.get_active() and not self._quiet:
            self.show_facet(key)

    def show_facet(self, key: str) -> None:
        """Another kind of result, from what the search already found."""
        self._set_facet(key)
        self._chosen = False
        if self.query:
            self._results()

    def _sync_facets(self) -> None:
        """How many there are of each kind; the numbers go when the tile is too narrow for them."""
        counts = dict.fromkeys(FACETS, 0)
        for kind, rows in self._found:
            counts[kind] += len(rows) - 1
        box = self.facets["all"].get_parent()
        for numbers in (True, False):
            for key, tab in self.facets.items():
                n = counts[key]
                tab.get_child().set_markup(f'{key} <span alpha="60%">{n}</span>' if n and numbers else key)
                lit(tab, key != "all" and not n and not self._asking, "none")
            room = self._facet_width = self.get_width()
            if room <= 0 or box.measure(Gtk.Orientation.HORIZONTAL, -1)[1] <= room:
                break
        GLib.idle_add(self._reveal_facet)

    def _reveal_facet(self) -> bool:
        tab = self.facets[self.facet]
        ok, area = tab.compute_bounds(self.facets["all"].get_parent())
        if ok:
            self.facet_bar.get_hadjustment().clamp_page(area.get_x() - 24, area.get_x() + area.get_width() + 24)
        return GLib.SOURCE_REMOVE

    def _section(self, title, tracks, note=None) -> list[Item]:
        if not tracks:
            return []
        return [Item("section", title)] + [
            Item("track", t.get("title") or "?", _length(t), t, i, sub=(note or _sub)(t), art=t.get("album_art_url"),
                 group=tracks) for i, t in enumerate(tracks)]

    def _records(self, title, albums) -> list[Item]:
        from .library import album_entry

        entries = [a if str(a.get("id", "")).startswith("spotify:album:") else album_entry(a) for a in albums]
        return ([Item("section", title)] if entries else []) + [
            Item("album", e["name"], e.get("year") or "", e, sub=e.get("artist") or e.get("sub") or "",
                 art=e.get("art")) for e in entries]

    def _local_results(self) -> tuple[list[tuple], set]:
        """This list first, then the library, sections in the order of their best hit."""
        lib, found = self.library, self.library.find(self.query, songs=200, others=60)
        here = [i for i in self._base if filter_match(i, self.query) and i.kind == "track"]
        here = sorted(here, key=lambda i: -score(self.need, fold(i.title), fold(i.sub)))[:50]
        out: list[tuple] = []
        if here:
            tab, page = (self.history[-1] if self.history else (self.tab, None))[:2]
            title = page["name"] if page else {"queue": "queue", "foryou": "for you"}.get(tab, "list")
            items = [Item("section", f"in {title}")]
            items += [Item("track", i.title, i.right, i.data, i.index, sub=i.sub, art=i.art, group=i.group) for i in here]
            for new, old in zip(items[1:], here):
                new.origin = old
            out.append(("songs", items))
        shown = {i.data.get("path") for i in here}
        where = {t["path"]: names for t, names in found["songs"]}

        def note(t):
            names = where.get(t["path"]) or []
            tail = f"in {names[0]}" + (f" +{len(names) - 1}" if len(names) > 1 else "") if names else ""
            return " · ".join(b for b in (t.get("artist"), tail) if b)

        songs = [t for t, _names in found["songs"] if t["path"] not in shown]
        parts = {"songs": self._section("your songs", songs, note),
                 "playlists": self._entries("your playlists", found["playlists"]),
                 "artists": self._entries("your artists", [artist_entry(a) for a in found["artists"]]),
                 "albums": self._entries("your albums", found["albums"])}
        out += [(kind, parts[kind]) for kind in found["order"] if parts[kind]]
        shown |= {t["path"] for t in songs} | {a["id"] for a in found["albums"]} | {p["id"] for p in found["playlists"]}
        shown |= {fold(a["name"]) for a in found["artists"]}
        return out, shown | ({None} if lib.empty else set())

    @staticmethod
    def _entries(title, entries) -> list[Item]:
        return ([Item("section", title)] if entries else []) + [
            Item(kind_of(e), e["name"], str(e.get("track_count") or ""), e, sub=e.get("sub") or "", art=e.get("art") or "")
            for e in entries]

    def _online_results(self, found, shown) -> list[tuple]:
        from .library import playlist_entry

        songs = [t for t in _tracks((found.get("tracks") or {}).get("items")) if t["path"] not in shown]
        albums = [a for a in (found.get("albums") or {}).get("items") or [] if a and a.get("id")
                  and "spotify:album:" + a["id"] not in shown]
        artists = [a for a in (found.get("artists") or {}).get("items") or [] if a and fold(a.get("name")) not in shown]
        lists = [p for p in (found.get("playlists") or {}).get("items") or [] if p and p.get("id") and p["id"] not in shown]
        exact = [a for a in artists if fold(a.get("name")) == fold(self.query.strip())]
        cast = self._entries("artists on Spotify", [
            artist_entry({"name": a["name"], "id": a["id"], "art": best_image(a.get("images"), 160) or "", "count": 0})
            for a in artists])
        parts = [("songs", self._section("songs on Spotify", songs)), ("artists", cast),
                 ("albums", self._records("albums on Spotify", albums)),
                 ("playlists", self._entries("playlists on Spotify", [playlist_entry(p, self.library.data["me"])
                                                                      for p in lists]))]
        if exact:
            parts[:2] = parts[1::-1]
        return [part for part in parts if part[1]]

    def run_search(self, force: bool = False) -> None:
        """Own library at once; Spotify when the typing pauses."""
        query = self.query.strip()
        self._generation += 1
        gen = self._generation
        mine, shown = self._local_results()
        self._found, self._asking, self._refused = mine, False, ""
        online = self._online.get(query.casefold())
        api = self.app.api
        if online is not None and not force:
            self._found = mine + self._online_results(online, shown)
            self._results()
            return
        self._asking = waiting = api.connected and len(query) > 1 and not self.app._demo
        self._results()
        if self._typing:
            GLib.source_remove(self._typing)
            self._typing = 0
        if not waiting:
            return

        def ask():
            self._typing = 0
            api.get("/search", {"q": query, "type": "track,artist,album,playlist", "limit": 10}, done, failed)
            return GLib.SOURCE_REMOVE

        def done(found):
            self._online[query.casefold()] = found
            while len(self._online) > 50:
                self._online.pop(next(iter(self._online)))
            if gen == self._generation:
                self._found, self._asking = mine + self._online_results(found, shown), False
                self._results(more=True)

        def failed(exc):
            if gen == self._generation:
                self._asking, self._refused = False, self.app.limit_note() or f"Spotify search: {exc}"
                self._results(more=True)

        self._typing = GLib.timeout_add(0 if force else TYPING_MS, ask)

    def _results(self, more=False) -> None:
        """Show what was found of the chosen kind; the first hit stays selected unless the user moved away from it."""
        waiting, every = self._asking, self.facet == "all"
        items = [i for kind, rows in self._found if every or kind == self.facet
                 for i in (rows[:1 + FEW.get(kind, 3)] if every else rows)]
        keep = self.selected_item() if more and self._chosen else None
        n = sum(i.kind in PLAYABLE for i in items)
        if more and keep is not None:  # append only, so the selection survives
            old = self.store.get_n_items()
            self.store.splice(old, 0, items[old:])
        elif items:
            self._want_scroll = 0.0
            self._set_items(items, remember=False)
            self._select(next((k for k, i in enumerate(items) if i.kind in PLAYABLE), 0))
        else:
            hint = "" if waiting or self.app.api.connected or self.app._demo else " Press enter to search Spotify."
            what = "nothing matches" if every or not self._found else f"no {self.facet} match"
            self._message("searching Spotify…" if waiting else f"{what} “{self.query.strip()}”.{hint}")
        self._sync_facets()
        self.count.set_text(str(sum(len(rows) - 1 for _kind, rows in self._found) or ""))
        if self._refused:
            self.set_info(self._refused, error=True)
            return
        self.set_info("asking Spotify…" if waiting and items else "enter plays or opens · q adds to the queue" if n else "")

    def _engine_search(self, query: str) -> None:
        """No Web API account: cliamp's own search, on enter."""
        self._generation += 1
        gen = self._generation
        self._message(f"searching for “{query}”…")

        def done(value):
            if gen != self._generation:
                return
            result, _snap = value
            tracks = result.get("tracks") or []
            rows = self._section(f"songs on {self._provider_name()}", tracks)
            self._found = [("songs", rows)] if rows else []
            if rows:
                self._set_facet("songs")  # it finds nothing else
                if self.provider == "spotify":
                    self.app.set_needs_auth(False)
            self._results()
            self._sync_chrome()

        self.app.engine.call("provider.search", {"provider": self.provider, "query": query, "limit": 30}, done,
                             lambda e: gen == self._generation and self._fail(e, "Search"), timeout=45)

    # ------------------------------------------------------------- selection and activation
    def _select(self, pos: int) -> None:
        if 0 <= pos < self.store.get_n_items():
            self.selection.select_item(pos, True)

    def selected_items(self):
        selected = self.selection.get_selection()
        return [self.selection.get_item(selected.get_nth(i)) for i in range(selected.get_size())]

    def selected_item(self):
        chosen = self.selected_items()
        return chosen[0] if chosen else None

    def move(self, by: int) -> None:
        """Move the selection over rows that can be played or opened."""
        n = self.store.get_n_items()
        if not n or self.on_tab("song"):
            return
        chosen = self.selection.get_selection()
        if chosen.is_empty():
            at = _find(self.selection, self._current_item) if self._current_item else None
            pos = -1 if at is None else at - (by > 0) + (by < 0)
        else:
            pos = chosen.get_minimum() if by < 0 else chosen.get_maximum()
        step, pos = (1 if by > 0 else -1), pos + by
        pos = max(0, min(n - 1, pos))
        while 0 <= pos < n and self.store.get_item(pos).kind not in PLAYABLE:
            pos += step
        if 0 <= pos < n:
            self._select(pos)
            self._user_scroll()
            view = self.grid if self._view_name() == "grid" else self.view
            view.scroll_to(pos, Gtk.ListScrollFlags.NONE, None)
        if self.app.window:
            self.app.window.tiles.heat("list")

    def _on_right(self, gesture, _n, x, y):
        view = gesture.get_widget()
        row = view.pick(x, y, Gtk.PickFlags.DEFAULT)
        while row is not None and not isinstance(row, Shown):
            row = row.get_parent() if row is not view else None
        if row is not None and row.item is not None:
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self.row_menu(row.item, view, x, y)

    def _on_activate(self, _view, position):
        item = self.selection.get_item(position)
        if item is not None:
            self.activate_item(item)

    def activate_selected(self) -> None:
        item = self.selected_item()
        if item is not None and item.kind in PLAYABLE:
            self.activate_item(item)

    def activate_item(self, item: Item) -> None:
        app = self.app
        item = getattr(item, "origin", item)
        if item.kind in ("playlist", "album", "artist"):
            if item.kind == "artist":
                self._used(item.data["id"])
                self._go(item.data)
            else:
                self.open_playlist_item(item.data)
        elif item.kind == "track":
            base = self.history[-1] if self.query and self.history and item in self._base else (self.tab, self.page)
            tab, page = base[0], base[1]
            if item.group:
                app.play_tracks(item.group, item.index)
            elif page:
                self.play_playlist(page, start=item.index)
            elif tab == "queue" and app.connect_mode:
                app.play_tracks([item.data], 0)
            elif tab == "queue":
                rev = app.model.snapshot.get("playlist_revision")
                params = {"index": item.index}
                if rev:
                    params["if_revision"] = rev
                app.engine.call("queue.play", params, app.after_op, app.op_failed)
            else:
                app.engine.call("track.play", {"track": item.data}, app.after_op, app.op_failed)
            self.queue_dirty = True

    def play_next(self, item: Item) -> None:
        app = self.app
        if app.connect_mode:
            app.enqueue_tracks([item.data])
            app.model.say(f"queued: {item.title}", 2.0)
            self.queue_dirty = True
            return
        if self.on_queue:
            rev = app.model.snapshot.get("playlist_revision")
            params = {"index": item.index}
            if rev:
                params["if_revision"] = rev
            app.engine.call("queue.enqueue", params, app.after_op, app.op_failed)
        else:
            app.engine.call("track.queue", {"track": item.data}, app.after_op, app.op_failed)
        app.model.say(f"plays next: {item.title}", 2.0)
        self.queue_dirty = True

    def queue_selected(self) -> None:
        tracks = [i for i in self.selected_items() if i.kind == "track"]
        if len(tracks) == 1:
            self.play_next(tracks[0])
        elif tracks:
            self.app.enqueue_tracks([i.data for i in tracks])

    def remove_selected(self) -> None:
        chosen = self.selected_items()
        if len(chosen) == 1:
            self.remove(chosen[0])

    def remove(self, item: Item) -> None:
        if not self.on_queue or item.kind != "track" or self.app.connect_mode:
            return
        rev = self.app.model.snapshot.get("playlist_revision")
        params = {"index": item.index}
        if rev:
            params["if_revision"] = rev
        self.app.engine.call("queue.remove", params, self.app.after_op, self.app.op_failed)

    def row_menu(self, item: Item, row, x: float, y: float) -> None:
        pos = _find(self.selection, item)
        if pos is not None and item.kind in PLAYABLE and not self.selection.is_selected(pos):
            self.selection.select_item(pos, True)
        selected = self.selected_items()
        if item.kind == "track" and len(selected) > 1 and all(i.kind == "track" for i in selected):
            tracks = [i.data for i in selected]
            popup_menu(row, x, y, [
                (f"Play {len(tracks)} songs", lambda: self.app.play_tracks(tracks)),
                (f"Add {len(tracks)} to queue", lambda: self.app.enqueue_tracks(tracks)),
            ])
            return
        entries = []
        connect = self.app.connect_mode
        if item.kind == "track":
            entries.append(("Play", lambda: self.activate_item(item)))
            if item.group:
                entries.append(("Play just this song", lambda: self.app.play_tracks([item.data], 0)
                                if connect else self.app.engine.call(
                                    "track.play", {"track": item.data}, self.app.after_op, self.app.op_failed)))
            entries.append(("Add to queue" if connect else "Play next", lambda: self.play_next(item)))
            artist = (item.data.get("artist") or "").split(", ")[0]
            if artist and connect:
                entries += [None, (f"More by {artist}", lambda: self.open_artist(artist))]
                entries += [(f"Open {p['name']}", lambda p=p: self.open_playlist_item(p))
                            for p in self.library.playlists if p["name"] in self.library.where(item.data.get("path"))][:6]
            if self.on_queue and not connect:
                entries += [("Remove from queue", lambda: self.remove(item)), None, ("Clear queue", self.clear_queue)]
        elif item.kind in ("playlist", "album"):
            entries += [("Open", lambda: self.activate_item(item)), ("Play", lambda: self.play_playlist(item.data))]
        elif item.kind == "artist":
            entries.append(("Open", lambda: self.activate_item(item)))
        if item.kind in ("playlist", "album", "artist") and connect and item.data.get("id") != LIKED:
            pinned = item.data["id"] in self.app.prefs.get("pins", [])
            entries.append(("Unpin" if pinned else "Pin to the top", lambda: self.set_pin(item.data["id"], not pinned)))
        if entries:
            popup_menu(row, x, y, entries)

    # ----------------------------------------------------------------- events
    def _mapped(self, *_):
        if self.on_queue and self.queue_dirty and self.app.connect_mode:
            self._load_queue_connect()
        self._schedule_jump()

    def queue_changed(self):
        self.queue_dirty = True
        if self.on_queue and self.view.get_mapped():
            self.load_queue()

    def on_snapshot(self, old: dict, new: dict) -> None:
        changed = (old.get("track") or {}).get("path") != (new.get("track") or {}).get("path")
        if self.app.connect_mode:
            if changed or (old.get("device_id") or old.get("device")) != (new.get("device_id") or new.get("device")):
                self.queue_changed()
        elif old.get("playlist_revision") != new.get("playlist_revision"):
            self.queue_changed()
        if changed or old.get("index") != new.get("index"):
            self.mark_current()
            self.scroll_to_current()

    def on_connection(self, connected: bool) -> None:
        if connected:
            self.queue_dirty = True
            for key in [k for k in self._cache if k != ("foryou",)]:
                self._cache.pop(key)
            if self.app.connect_mode:
                self.library.refresh(self.app.api, self._library_changed)
            self._sync_chrome()
            self.reload(force=False)
        elif not self.on_tab("foryou"):
            self._message("cliamp engine offline, starting it…")
            self.set_info("")

    # ------------------------------------------------------------------- demo
    def demo_fill(self) -> None:
        self._open_tab("queue")
        self._set_tab("queue")

    def demo_view(self) -> None:
        """--demo: every view from made-up music, no account and no network."""
        from . import demo

        songs, lib = demo.tracks(), self.library
        if self.page:
            self._tracks_shown(self.library.by_artist(self.page["name"]) if self.page.get("artist_page")
                               else lib.tracks_of(self.page["id"]) or songs[::3])
        elif self.on_tab("library"):
            self._set_items([Item(kind_of(e), e["name"], str(e.get("track_count") or ""), e, sub=e.get("sub") or "",
                                  art=e.get("art") or "") for e in self.shelf_entries()], remember=False)
            self._library_info()
        elif self.on_tab("foryou"):
            self._set_items(self._section("more by The Night Shift Ensemble", songs[:4])
                            + self._section("recently played", songs[12:30]), remember=False)
            self.set_info("22 suggestions")
        else:
            self._set_items([Item("track", t["title"], fmt_time(t["duration_secs"]), t, i, str(i + 1), sub=_sub(t))
                             for i, t in enumerate(songs)], remember=False)
            self.set_info(f"{len(songs)} songs · {fmt_time(sum(t['duration_secs'] for t in songs))}")
            self.scroll_to_current()


def kind_of(entry: dict) -> str:
    if entry.get("artist_page"):
        return "artist"
    return "album" if str(entry.get("id", "")).startswith("spotify:album:") else "playlist"


def artist_entry(a: dict) -> dict:
    """An artist as something the list can show, pin and open."""
    count = a.get("count") or 0
    return {"id": f"artist:{a['name']}", "artist_page": True, "artist_id": a.get("id") or "", "name": a["name"],
            "track_count": count, "sub": many(count, "song") if count else "artist", "art": a.get("art") or "",
            "big": a.get("art") or "", "provider": "spotify"}


def _length(t: dict) -> str:
    return fmt_time(int(t["duration_secs"])) if t.get("duration_secs") else ""


def _sub(t: dict) -> str:
    return " · ".join(b for b in (t.get("artist"), t.get("album")) if b)


def _tracks(items) -> list[dict]:
    out = []
    for t in items or []:
        info = sp.track_info(t or {})
        if info and not info.get("unplayable"):
            out.append(info)
    return out


def _find(model, item):
    return next((i for i, candidate in enumerate(model) if candidate is item), None)
