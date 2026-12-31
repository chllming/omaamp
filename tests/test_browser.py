"""The list tile: search, pages and the way back, the library's shelves, and what enter does."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from gi.repository import Gdk, GLib  # noqa: E402

from omaamp import playlist  # noqa: E402
from omaamp.playlist import Item, can_autoscroll, filter_match, jump_visible, marked, row_title  # noqa: E402
from window import build, settle  # noqa: E402


def song(title):
    return Item("track", title, data={"title": title, "artist": "MØ", "album": "Straße", "path": title})


class Rows(unittest.TestCase):
    def test_a_filter_matches_title_artist_and_album_without_case(self):
        for needle in ("aIr", "mø", "STRASSE", "mø air"):
            self.assertTrue(filter_match(song("Air"), needle), needle)
        self.assertFalse(filter_match(song("Air"), "Rain"))
        self.assertFalse(filter_match(Item("section", "songs"), "songs"))

    def test_the_jump_button_shows_only_when_the_song_is_off_screen(self):
        self.assertTrue(jump_visible(500, 528, 400))
        self.assertTrue(jump_visible(-30, -2, 400))
        self.assertFalse(jump_visible(120, 148, 400))
        self.assertFalse(jump_visible(-2, 24, 400))

    def test_the_list_waits_after_the_user_scrolled(self):
        self.assertFalse(can_autoscroll(9.99, 0))
        self.assertTrue(can_autoscroll(10, 0))

    def test_dense_rows_carry_the_artist(self):
        self.assertEqual(row_title(song("Morning"), True), "Morning · MØ")
        self.assertEqual(row_title(song("Morning"), False), "Morning")

    def test_matches_are_marked_and_markup_in_titles_is_not_markup(self):
        self.assertEqual(marked("a <b> & c", [], "#fff"), "a &lt;b&gt; &amp; c")
        self.assertEqual(marked("Air", ["ai"], "#fff"),
                         '<span foreground="#fff" underline="single">Ai</span>r')


class Browser(unittest.TestCase):
    def setUp(self):
        self.app = build()
        self.pl, self.api = self.app.window.pl, self.app.api
        self.pl.show_tab("library")
        self.addCleanup(self.app.window.destroy)

    def rows(self, kind=None):
        items = [self.pl.store.get_item(i) for i in range(self.pl.store.get_n_items())]
        return [i.title for i in items if kind is None or i.kind == kind]

    def type(self, text):
        self.pl.search.set_text(text)

    # -- library
    def test_the_library_opens_from_the_index_without_asking_spotify(self):
        self.assertEqual(self.rows()[:2], ["Liked Songs", "Late Night Drive"])
        self.assertEqual(self.api.asked, [])
        self.pl.set_kind("albums")
        self.assertEqual(len(self.rows("album")), 9)
        self.pl.set_kind("artists")
        self.assertIn("Velvet Static", self.rows("artist"))

    def test_pins_lead_then_what_was_used_last(self):
        self.pl.set_pin("demo5", True)
        self.pl._used("demo9")
        self.pl.show_library()
        self.assertEqual(self.rows()[:3], ["Run Faster", "Basement Tapes", "Liked Songs"])
        self.app.prefs["sort"] = "name"
        self.pl.show_library()
        self.assertEqual(self.rows()[:3], ["Run Faster", "Basement Tapes", "Deep Focus"])

    def test_covers_or_list(self):
        self.assertEqual(self.pl.stack.get_visible_child_name(), "grid")
        self.pl.toggle_grid()
        self.assertEqual(self.pl.stack.get_visible_child_name(), "list")
        self.pl.show_tab("queue")
        self.pl.toggle_grid()  # nothing to turn into covers here
        self.assertFalse(self.app.prefs["grid"])

    # -- pages
    def test_a_playlist_opens_as_a_page_and_back_returns(self):
        self.pl.activate_item(self.pl.store.get_item(1))
        self.assertEqual(self.pl.page["name"], "Late Night Drive")
        self.assertEqual(len(self.rows("track")), 21)
        self.assertEqual(self.api.asked, [], "an indexed playlist needs no request")
        self.assertTrue(self.pl.crumb.get_visible())
        self.assertTrue(self.pl.go_back())
        self.assertIsNone(self.pl.page)
        self.assertIn("Liked Songs", self.rows())
        self.assertFalse(self.pl.go_back())

    def test_a_song_in_a_playlist_plays_that_playlist_from_there(self):
        self.pl.activate_item(self.pl.store.get_item(1))
        with patch.object(self.pl, "play_playlist") as play:
            self.pl.activate_item(self.pl.store.get_item(4))
        self.assertEqual(play.call_args.args[0]["name"], "Late Night Drive")
        self.assertEqual(play.call_args.kwargs, {"start": 4})

    def test_a_followed_playlist_spotify_will_not_list_can_still_be_played(self):
        from omaamp.spotify import SpotifyError

        self.api.answers["/playlists/demo3/items"] = SpotifyError(403, "Forbidden")
        self.pl.open_playlist_item(next(p for p in self.app.library.playlists if p["id"] == "demo3"))
        self.assertIn("play still plays this one", self.rows()[0])

    def test_an_artist_page_shows_your_songs_then_theirs_then_records(self):
        self.api.answers["/search"] = {"artists": {"items": [{"id": "vs", "name": "Velvet Static"}]},
                                       "tracks": {"items": [raw("New One", "Velvet Static")]}}
        self.api.answers["/artists/vs/albums"] = {"items": [{"id": "r1", "name": "First"}, {"id": "r1", "name": "First"}]}
        self.pl.open_artist("Velvet Static")
        self.assertEqual(self.rows("section"), ["yours", "popular", "records"])
        self.assertEqual(self.rows("album"), ["First"])

    def test_a_long_list_shows_its_first_songs_while_the_rest_loads(self):
        self.app.library.data["tracks"].clear()
        self.api.answers["/me/tracks"] = {"items": [{"track": raw(f"S{i}", "x")} for i in range(50)], "next": "/page2"}
        self.api.answers["/page2"] = {"items": [{"track": raw(f"S{i}", "x")} for i in range(50, 70)]}
        self.api.hold = True
        self.pl.open_playlist_item(self.app.library.liked())
        settle(20)
        self.assertEqual(len(self.rows("track")), 50)
        self.assertIn("loading the rest", self.pl.info.get_text())
        self.pl.selection.select_item(3, True)
        tell, value = self.api.held.pop()
        tell(value)
        self.assertEqual((len(self.rows("track")), self.pl.selected_item().title), (70, "S3"))
        self.assertIn("70 songs", self.pl.info.get_text())

    def test_the_player_runs_a_step_in_every_state(self):
        """A step that raises stops the clock, the visualizer and the colours, and nothing else notices."""
        for snap in ({"state": "playing"}, {"state": "paused"}, {"state": "stopped", "track": None}):
            for layout in ("tiles", "full", "mini"):
                self.app.model.apply({**self.app.model.snapshot, **snap})
                self.app.prefs["layout"] = layout
                self.assertEqual(self.app._tick(), GLib.SOURCE_CONTINUE)

    def test_a_resize_draws_again_when_nothing_plays_and_the_scene_sleeps(self):
        """Hyprland gives the tile a new size while the music is off: 1.1.0 kept the old picture, stretched."""
        w = self.app.window
        self.app.model.apply({**self.app.model.snapshot, "state": "stopped", "track": None})
        self.app.feed = type(self.app.feed)()
        w.tiles.size_allocate(self.box(380, 1040), -1)
        w.tiles.shot = w._shot()
        self.assertFalse(w.wants_frames())
        started = []
        w.kick_frames = lambda: started.append(1)
        w.tiles.size_allocate(self.box(700, 500), -1)
        self.assertTrue(started)
        self.assertTrue(w.wants_frames(), "until a picture for this size is there")
        w._asked = w._shot()
        w._on_frame(bytes(16), 2, 2)
        self.assertFalse(w.wants_frames())
        w.tiles.size_allocate(self.box(380, 1040), -1)
        w.scene.state = "failed"
        self.assertFalse(w.wants_frames(), "no 3D: the flat view needs no picture")

    @staticmethod
    def box(w, h):
        r = Gdk.Rectangle()
        r.width, r.height = w, h
        return r

    # -- search
    def test_typing_searches_the_own_library_at_once_and_spotify_once_it_pauses(self):
        for text in ("n", "ne", "neo", "neon"):
            self.type(text)
        self.assertIn("Neon Weather", self.rows("playlist"))
        self.assertEqual(self.api.asked, [])
        self.api.answers["/search"] = {"tracks": {"items": [raw("Neon Rain", "Somebody"), None]}}
        settle(playlist.TYPING_MS + 60)
        self.assertEqual([a[1]["q"] for a in self.api.asked], ["neon"])
        self.assertEqual(self.api.asked[0][1]["type"], "track,artist,album,playlist")
        self.assertIn("Neon Rain", self.rows("track"))
        self.assertIn("songs on Spotify", self.rows("section"))
        self.type("neo")
        self.type("neon")
        settle(playlist.TYPING_MS + 60)
        self.assertEqual(len(self.api.asked), 1, "an answer is kept")

    def test_what_is_yours_is_not_listed_again_under_spotify(self):
        mine = self.app.library.songs[0]["track"]
        self.type(mine["title"])
        self.api.answers["/search"] = {"tracks": {"items": [{**raw(mine["title"], "x"), "uri": mine["path"]}]}}
        settle(playlist.TYPING_MS + 60)
        self.assertEqual(self.rows("track").count(mine["title"]), 1)
        self.assertNotIn("songs on Spotify", self.rows("section"))

    def test_a_late_answer_does_not_replace_newer_results(self):
        self.api.hold = True
        self.api.answers["/search"] = {"tracks": {"items": [raw("Old Answer", "x")]}}
        self.type("glass")
        settle(playlist.TYPING_MS + 60)
        self.type("frost")
        tell, value = self.api.held.pop(0)
        tell(value)
        self.assertNotIn("Old Answer", self.rows())
        self.assertIn("Frost", self.rows("track"))

    def test_escape_returns_to_the_list_the_search_started_in(self):
        self.pl.open_playlist_item(self.app.library.playlists[0])
        self.type("night")
        self.assertFalse(self.pl.crumb.get_visible())
        self.pl.end_search()
        self.assertEqual((self.pl.query, self.pl.page["name"]), ("", "Late Night Drive"))
        self.assertEqual(len(self.rows("track")), 21)
        self.assertTrue(self.pl.go_back())
        self.assertIsNone(self.pl.page)

    def test_a_hit_in_the_open_list_plays_that_list_from_there(self):
        self.pl.open_playlist_item(self.app.library.playlists[0])
        wanted = self.rows("track")[5]
        self.type(wanted)
        self.assertEqual(self.rows("section")[0], "in Late Night Drive")
        with patch.object(self.pl, "play_playlist") as play:
            self.pl._entered()
        self.assertEqual((play.call_args.args[0]["name"], play.call_args.kwargs), ("Late Night Drive", {"start": 5}))

    def test_enter_plays_the_best_hit_and_arrows_skip_headings(self):
        self.type("frost")
        self.assertEqual(self.pl.selected_item().title, "Frost")
        self.pl._entered()
        self.assertEqual((self.app.played[-1][0][0], self.app.played[-1][1]), ("Frost", 0))
        self.type("neon")
        kinds = set()
        for _ in range(self.pl.store.get_n_items()):
            self.pl.search_key("down")
            kinds.add(self.pl.selected_item().kind)
        self.assertNotIn("section", kinds)

    def test_a_title_beats_an_album_name_in_the_open_list_too(self):
        self.pl._set_items([Item("track", t, data={"title": t, "path": t}, index=i, sub=s) for i, (t, s) in
                            enumerate((("Cold Open", "Paper Satellites · Glass Elevator"), ("Glass Elevator", "x")))])
        self.type("glass")
        self.assertEqual(self.pl.selected_item().title, "Glass Elevator")

    def test_opening_a_result_and_going_back_keeps_the_search(self):
        self.type("neon weather")
        self.pl.activate_item(next(i for i in self.pl.store if i.kind == "playlist"))
        self.assertEqual((self.pl.query, self.pl.page["name"]), ("", "Neon Weather"))
        self.pl.go_back()
        self.assertEqual((self.pl.query, self.pl.search.get_text()), ("neon weather", "neon weather"))
        self.pl.go_back()
        self.assertEqual(self.pl.query, "")
        self.assertIn("Liked Songs", self.rows())

    def both(self):
        """A search with hits of every kind, here and on Spotify."""
        self.api.answers["/search"] = {
            "tracks": {"items": [raw(f"Neon {i}", "Somebody") for i in range(9)]},
            "albums": {"items": [{"id": f"a{i}", "name": f"Neon Album {i}", "artists": [{"name": "x"}]} for i in range(7)]},
            "artists": {"items": [{"id": "n", "name": "Neon Choir"}]},
            "playlists": {"items": [{"id": "pp", "name": "Neon Mix", "owner": {"id": "z"}}]}}
        self.type("neon")
        settle(playlist.TYPING_MS + 60)

    def test_result_tabs_show_all_of_one_kind_without_asking_again(self):
        self.assertFalse(self.pl.facet_bar.get_visible())
        self.both()
        self.assertTrue(self.pl.facet_bar.get_visible())
        self.assertFalse(self.pl.bar.get_visible())
        spotify = [t for t in self.rows("album") if t.startswith("Neon Album")]
        self.assertEqual(len(spotify), 3, "the overview shows a few of each")
        asked = len(self.api.asked)
        self.pl.facets["albums"].set_active(True)
        self.assertEqual(len([t for t in self.rows("album") if t.startswith("Neon Album")]), 7)
        self.assertEqual(self.rows("track") + self.rows("artist") + self.rows("playlist"), [])
        self.assertEqual(self.pl.selected_item().kind, "album")
        self.pl.show_facet("artists")
        self.assertIn("Neon Choir", self.rows("artist"))
        self.assertEqual(self.rows("album"), [])
        self.assertEqual(len(self.api.asked), asked)

    def test_tab_steps_through_the_kinds_and_typing_on_keeps_the_kind(self):
        self.both()
        seen = []
        for _ in playlist.FACETS:
            seen.append(self.pl.facet)
            self.assertTrue(self.pl.search_key("tab"))
        self.assertEqual((tuple(seen), self.pl.facet), (playlist.FACETS, "all"))
        self.pl.search_key("iso_left_tab")
        self.assertEqual(self.pl.facet, "playlists")
        self.pl.search.insert_text(" w", 4)  # typing on; set_text would empty the box first
        self.assertEqual((self.pl.facet, self.rows("track")), ("playlists", []))
        self.assertIn("Neon Weather", self.rows("playlist"))
        self.pl.end_search()
        self.assertTrue(self.pl.bar.get_visible())
        self.assertFalse(self.pl.search_key("tab"))
        self.type("neon")
        self.assertEqual(self.pl.facet, "all")

    def test_back_from_a_result_returns_to_its_tab(self):
        self.both()
        self.pl.show_facet("playlists")
        self.pl.activate_selected()
        self.assertEqual((self.pl.query, self.pl.facet), ("", "all"))
        self.pl.go_back()
        self.assertEqual((self.pl.query, self.pl.facet), ("neon", "playlists"))
        self.assertEqual(self.rows("track"), [])

    def test_a_late_answer_lands_in_the_open_tab(self):
        self.api.hold = True
        self.both()
        self.pl.show_facet("artists")
        self.assertEqual(self.rows("artist"), ["Neon Weather"])
        tell, value = self.api.held.pop(0)
        tell(value)
        self.assertEqual(self.rows("artist"), ["Neon Weather", "Neon Choir"])
        self.assertEqual(self.rows("track"), [])

    def test_a_kind_without_hits_says_so_and_a_refusal_stays_visible(self):
        self.api.answers["/search"] = RuntimeError("rate limited")
        self.type("frost")
        settle(playlist.TYPING_MS + 60)
        self.pl.show_facet("artists")
        self.assertIn("no artists match", self.rows("message")[0])
        self.assertIn("rate limited", self.pl.info.get_text())
        self.assertTrue(self.pl.facets["artists"].has_css_class("none"))
        self.assertFalse(self.pl.facets["songs"].has_css_class("none"))

    def test_a_refused_search_keeps_the_own_results(self):
        self.api.answers["/search"] = RuntimeError("rate limited")
        self.type("frost")
        settle(playlist.TYPING_MS + 60)
        self.assertIn("Frost", self.rows("track"))
        self.assertIn("rate limited", self.pl.info.get_text())

    # -- selection
    def test_several_songs_play_or_queue_together(self):
        self.pl.open_playlist_item(self.app.library.playlists[0])
        self.pl.selection.select_range(0, 2, True)
        titles = self.rows("track")[:2]
        with patch("omaamp.playlist.popup_menu") as popup, patch.object(self.app, "enqueue_tracks") as queue:
            self.pl.row_menu(self.pl.store.get_item(1), None, 1, 2)
            entries = popup.call_args.args[-1]
            self.assertEqual([e[0] for e in entries], ["Play 2 songs", "Add 2 to queue"])
            for entry in entries:
                entry[1]()
        self.assertEqual(self.app.played[-1], (titles, 0))
        self.assertEqual([t["title"] for t in queue.call_args.args[0]], titles)

    def test_the_playing_song_is_marked_wherever_it_is_listed(self):
        self.pl.open_playlist_item(self.app.library.playlists[0])
        self.assertEqual([i.title for i in self.pl.store if i.current], [self.app.model.track["title"]])

    def test_a_theme_change_keeps_list_and_selection_usable(self):
        self.type("frost")
        self.app.on_theme()
        self.assertIn("Frost", self.rows("track"))


class Memory(unittest.TestCase):
    """Things thrown away are gone. In 0.9.1 every row ever shown stayed in memory, cover and all."""

    def test_rows_cards_and_speaker_panels_are_freed(self):
        import gc
        import weakref

        from gi.repository import Gtk
        from omaamp.menus import release
        from omaamp.outputpanel import _button, _choice

        app = build()
        self.addCleanup(app.window.destroy)
        kept = []
        for kind in (playlist.Row, playlist.Card):
            row = kind(app.window.pl)
            row.bind(Item("playlist", "x", data={"id": "a", "big": "demo:1"}, art="demo:1"))
            row.unbind()
            kept.append(weakref.ref(row))
        box = Gtk.Box()

        class Line:  # as in the speakers panel: the handler reaches the line, the line holds the box
            pass

        line = Line()
        line.box = box
        box.append(_button("a", lambda: line.box))
        box.append(_choice("b", ["1", "2"], [1, 2], 1, lambda _v: line.box))
        release(box)
        kept.append(weakref.ref(line))
        del row, line, box
        settle()
        gc.collect()
        self.assertEqual([k() for k in kept], [None, None, None])


def raw(title, artist):
    return {"id": title.replace(" ", ""), "uri": "spotify:track:" + title.replace(" ", ""), "name": title,
            "duration_ms": 1000, "artists": [{"name": artist, "id": artist}], "album": {"name": "A", "images": []}}


if __name__ == "__main__":
    unittest.main()
