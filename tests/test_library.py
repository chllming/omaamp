"""The library index: what it asks Spotify for, and what it finds."""

import stat
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gi.repository import GLib  # noqa: E402

from omaamp import library  # noqa: E402
from omaamp.spotify import SpotifyError  # noqa: E402


def song(n, title, artist="Someone", album="Album"):
    return {"id": f"t{n}", "uri": f"spotify:track:t{n}", "name": title, "duration_ms": 1000,
            "artists": [{"name": artist, "id": f"id-{artist}"}], "album": {"name": album}}


class Spotify:
    """A small fake account that counts requests."""

    def __init__(self):
        self.asked = []
        self.lists = {"mix": ("s1", [song(1, "Midnight City", "M83"), song(2, "Café del Mar", "Energy 52")]),
                      "run": ("s1", [song(1, "Midnight City", "M83"), song(3, "Run", "Snow Patrol")]),
                      "theirs": ("s1", [song(9, "Secret")])}
        self.liked = [song(3, "Run", "Snow Patrol")]
        self.fail = {}

    def get(self, path, params=None):
        self.asked.append(path)
        if path in self.fail:
            raise SpotifyError(self.fail[path], "no")
        if path == "/me":
            return {"id": "me"}
        if path == "/me/playlists":
            return {"items": [{"id": k, "name": {"mix": "Night Mix", "run": "Running", "theirs": "Night Radio"}[k],
                               "snapshot_id": s, "owner": {"id": "dj" if k == "theirs" else "me", "display_name": "DJ"},
                               "tracks": {"total": len(t)}} for k, (s, t) in self.lists.items()]}
        if path == "/me/albums":
            return {"total": 1, "items": [{"added_at": "1", "album": {"id": "a", "name": "Hurry Up", "artists": [
                {"name": "M83"}], "release_date": "2011-01-01", "total_tracks": 22}}]}
        if path == "/me/tracks":
            return {"total": len(self.liked), "items": [{"added_at": str(len(self.liked)), "track": t}
                                                        for t in self.liked]}
        if path == "/page2":
            return {"items": [{"item": song(4, "Second Page")}]}
        pid = path.split("/")[2]
        return {"items": [{"item": t} for t in self.lists[pid][1]], "next": "/page2" if pid == "mix" else None}


def settle():
    while GLib.MainContext.default().iteration(False):
        pass


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.lib, self.api = library.Library(Path(self.dir.name) / "library.json"), Spotify()

    def sync(self):
        self.api.asked.clear()
        self.lib.sync(self.api.get)
        settle()
        return self.api.asked

    def test_first_sync_reads_own_playlists_and_never_the_followed_one(self):
        asked = self.sync()
        self.assertIn("/playlists/mix/items", asked)
        self.assertNotIn("/playlists/theirs/items", asked)
        self.assertEqual({s["track"]["title"] for s in self.lib.songs},
                         {"Midnight City", "Café del Mar", "Second Page", "Run"})

    def test_second_sync_reads_only_what_changed(self):
        self.sync()
        self.assertEqual(self.sync(), ["/me", "/me/playlists", "/me/albums", "/me/tracks"])
        self.api.lists["run"] = ("s2", [song(5, "New One")])
        self.assertEqual(self.sync()[4:], ["/playlists/run/items"])
        self.assertEqual([t["title"] for t in self.lib.tracks_of("run")], ["New One"])
        self.assertNotIn("run", self.lib._by_uri["spotify:track:t1"]["in"])

    def test_a_song_says_which_playlists_it_is_in(self):
        self.sync()
        self.assertEqual(self.lib.where("spotify:track:t3"), ["Running", "Liked Songs"])
        (track, where), *_ = self.lib.find("midnight")["songs"]
        self.assertEqual((track["title"], where), ("Midnight City", ["Night Mix", "Running"]))

    def test_search_ignores_accents_and_case_and_needs_every_word(self):
        self.sync()
        self.assertEqual(self.lib.find("CAFE mar")["songs"][0][0]["title"], "Café del Mar")
        self.assertEqual(self.lib.find("midnight m83")["songs"][0][0]["title"], "Midnight City")
        self.assertEqual(self.lib.find("midnight patrol")["songs"], [])
        self.assertEqual(self.lib.find("  ")["songs"], [])

    def test_followed_playlists_are_found_by_name(self):
        self.sync()
        self.assertEqual([p["name"] for p in self.lib.find("night")["playlists"]], ["Night Mix", "Night Radio"])

    def test_a_name_typed_in_full_leads(self):
        self.sync()
        self.assertEqual(self.lib.find("m83")["order"][0], "artists")
        self.assertEqual(self.lib.find("mid")["order"][0], "songs")

    def test_saved_privately_and_loaded_again(self):
        self.sync()
        self.assertEqual(stat.S_IMODE(self.lib.path.stat().st_mode), 0o600)
        again = library.Library(self.lib.path)
        self.assertTrue(again.load())
        self.assertEqual(len(again.songs), len(self.lib.songs))
        again.forget()
        self.assertFalse(self.lib.path.exists())
        self.assertTrue(again.empty)

    def test_a_refused_playlist_is_not_asked_again(self):
        self.api.fail["/playlists/run/items"] = 403
        self.sync()
        self.assertIsNone(self.lib.tracks_of("run"))
        self.assertNotIn("/playlists/run/items", self.sync())

    def test_a_rate_limit_keeps_what_was_read(self):
        self.api.fail["/playlists/run/items"] = 429
        with self.assertRaises(SpotifyError):
            self.lib.sync(self.api.get)
        settle()
        self.assertTrue(self.lib.tracks_of("mix"))
        self.assertEqual(self.lib.data["synced"], 0)  # so the next start carries on
        self.api.fail.clear()
        self.assertNotIn("/playlists/mix/items", self.sync())

    def test_matched_letters(self):
        self.assertEqual("".join("x" if on else "." for on in library.spans("Café Mar", ["cafe", "ar"])), "xxxx..xx")

    def test_five_thousand_songs_answer_while_typing(self):
        import time

        self.lib.data["playlists"] = [{"id": "big", "name": "Big", "owned": True}]
        self.lib.data["tracks"]["big"] = {"items": [
            {"path": f"p{i}", "title": f"Song number {i}", "artist": f"Artist {i % 400}", "album": "X"} for i in range(5000)]}
        self.lib._index()
        t0 = time.perf_counter()
        self.assertEqual(len(self.lib.find("song 42")["songs"]), 30)
        self.assertLess(time.perf_counter() - t0, 0.1)


if __name__ == "__main__":
    unittest.main()
