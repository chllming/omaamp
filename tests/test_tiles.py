"""Where the tiles go: nothing overlaps, nothing leaves the window, and the list survives."""

import itertools
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from omaamp import look, theme, tiles  # noqa: E402

SIZES = [(220, 56), (300, 160), (310, 300), (310, 480), (310, 1040), (345, 1040), (560, 1040), (640, 400),
         (900, 200), (1100, 1000), (1900, 1040), (3840, 1080)]


def visible(p, W, H):
    return {n: b for n, b in p.items() if n != "keys" and tiles.on_window(b, W, H)}


class Plan(unittest.TestCase):
    def test_visible_tiles_never_overlap_or_leave_the_window(self):
        for (W, H), layout, eq, pl in itertools.product(SIZES, ("tiles", "mini", "full"), (0, 1), (0, 1)):
            with self.subTest(size=(W, H), layout=layout, eq=eq, pl=pl):
                shown = visible(tiles.plan(W, H, 5, layout=layout, show_eq=eq, show_list=pl), W, H)
                self.assertIn("now", shown)
                for name, (x, y, w, h) in shown.items():
                    if name != "now" and layout != "full":  # a 56 px strip cannot hold the transport either
                        self.assertGreaterEqual(min(x, y), 0)
                        self.assertLessEqual((x + w, y + h), (W, H))
                for (a, p), (b, q) in itertools.combinations(shown.items(), 2):
                    apart = (p[0] + p[2] <= q[0] or q[0] + q[2] <= p[0] or p[1] + p[3] <= q[1] or q[1] + q[3] <= p[1])
                    self.assertTrue(apart, f"{a} over {b}")

    def test_the_list_stays_in_every_layout_but_full(self):
        for W, H in ((310, 480), (310, 1040), (1100, 1000), (1900, 1040)):
            for layout in ("tiles", "mini"):
                shown = visible(tiles.plan(W, H, 5, layout=layout), W, H)
                self.assertLessEqual({"now", "stage", "list"}, set(shown), (W, H, layout))
                self.assertGreaterEqual(shown["list"][3], tiles.LIST_MIN)

    def test_a_short_tile_gives_up_eq_then_stage_then_list(self):
        names = [set(visible(tiles.plan(310, h, 5), 310, h)) for h in (700, 420, 300, 180)]
        self.assertEqual(names, [{"now", "stage", "eq", "list"}, {"now", "stage", "list"}, {"now", "list"}, {"now"}])

    def test_full_scene_covers_the_window_when_nobody_moves(self):
        p = tiles.plan(800, 600, 5, layout="full", immersed=True)
        self.assertEqual(p["stage"], (0, 0, 800, 600))
        self.assertEqual(set(visible(p, 800, 600)), {"stage"})


class OldPicture(unittest.TestCase):
    """Until the scene has drawn the new size, its old picture is cropped, never bent."""

    def test_it_keeps_its_shape_and_covers_the_window(self):
        sizes = [(2068, 1040), (380, 1040), (1350, 513), (300, 513), (674, 1040), (240, 320)]
        for w0, h0 in sizes:
            shot = w0, h0, tiles.plan(w0, h0, 5)["stage"]
            for W, H in sizes:
                x, y, w, h = tiles.placed(shot, W, H, tiles.plan(W, H, 5)["stage"])
                self.assertAlmostEqual(w / h, w0 / h0, places=6)
                self.assertTrue(x <= 0 and y <= 0 and x + w >= W - 1e-6 and y + h >= H - 1e-6, (shot, W, H))

    def test_the_same_size_and_no_picture_fill_the_window(self):
        for shot in (None, (380, 1040, (5, 5, 370, 300))):
            self.assertEqual(tiles.placed(shot, 380, 1040, (5, 119, 370, 300)), (0, 0, 380, 1040))


class Looks(unittest.TestCase):
    THEMES = {
        "tokyo-night": {"background": "#1a1b26", "foreground": "#a9b1d6", "accent": "#7aa2f7", "magenta": "#bb9af7",
                        "cyan": "#7dcfff", "red": "#f7768e", "green": "#9ece6a"},
        "latte": {"background": "#eff1f5", "foreground": "#4c4f69", "accent": "#1e66f5", "magenta": "#ea76cb",
                  "cyan": "#179299"},
        "mono": {"background": "#000000", "foreground": "#ffffff", "accent": "#888888"},
    }

    def look(self, colors):
        roles = theme.roles_from_omarchy(colors)
        pal = theme.Palette(roles=roles, name="t", dark=roles["_dark"], glow=roles["_glow"])
        return look.Look(pal, metrics=look.Metrics(), colors=colors)

    def test_text_is_readable_in_every_theme(self):
        for name, colors in self.THEMES.items():
            lk = self.look(colors)
            self.assertGreaterEqual(theme.contrast(lk.dim, lk.bg), 4.5, name)
            self.assertGreaterEqual(theme.contrast(lk.fg, lk.bg), 7, name)

    def test_scene_colours_come_from_the_theme(self):
        lk = self.look(self.THEMES["tokyo-night"])
        self.assertEqual([o for o, _c in lk.stops], [0.0, 0.5, 1.0])
        self.assertGreater(len({theme.rgb_to_hex(c) for _o, c in lk.stops}), 2)
        self.assertEqual(len(self.look(self.THEMES["mono"]).stops), 3)  # no hues to borrow: still a ramp

    def test_css_parses(self):
        from gi.repository import Gtk

        bad = []
        css = Gtk.CssProvider()
        css.connect("parsing-error", lambda _p, section, err: bad.append((section.to_string(), err.message)))
        css.load_from_string(self.look(self.THEMES["latte"]).css())
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
