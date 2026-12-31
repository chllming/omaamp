"""Measure and render the Output panel from recorded data on an isolated GTK display.

GDK_BACKEND=broadway BROADWAY_DISPLAY=:17 python3 tools/render_output_panel.py OUT.png 300 --bt --detail
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib, Gsk, Gtk  # noqa: E402

from omaamp.devices.base import BtDevice  # noqa: E402
from omaamp.devices.merge import merge  # noqa: E402
from omaamp.outputpanel import OutputPanel  # noqa: E402
from omaamp.speakers import set_speaker_pref  # noqa: E402
from omaamp.look import Look  # noqa: E402
from omaamp.theme import load_palette  # noqa: E402
from test_bluetooth import CARD, KEF_BT, KEF_SINK  # noqa: E402
from test_output_panel import HIFI_ID, KEF_ID, drivers  # noqa: E402
from test_speaker_hub import fake_app, make_hub  # noqa: E402
from test_speaker_merge import CONNECT, USB, lan_services  # noqa: E402


def main(args):
    width, height = args.width, args.height
    bt = [BtDevice(KEF_BT, CONNECT[0]["name"], True, True, True, 80, "audio-card"),
          BtDevice("AA:BB:CC:DD:EE:FF", "JBL Go 3", False, False, False, None, "audio-card")] if args.bt else []
    sinks = USB + ([KEF_SINK] if bt else [])
    speakers = merge(lan_services(), CONNECT, sinks, bt)
    hub, _ = make_hub(speakers)
    app = fake_app(device="Hifi" if args.hifi else CONNECT[0]["name"], hub=hub)
    app.connect.devices = CONNECT
    app.refresh_outputs = app.toggle_airplay = lambda: None
    app.bt_devices = lambda: bt
    app._sink_cache = sinks
    app.prefs = {"speakers": {}, "bt_preferred": KEF_BT}
    if args.hidden:
        phone = next(sp for sp in speakers if sp.kind == "phone")
        set_speaker_pref(app.prefs, phone.id, "hidden", True)
    css = Gtk.CssProvider()
    css.load_from_string(Look(load_palette()).css())
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
    win = Gtk.Window(default_width=width, default_height=height)
    win.add_css_class("omaamp-output")
    frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, halign=Gtk.Align.CENTER)
    frame.add_css_class("omaamp-output")
    fixture = drivers()
    fixture[KEF_ID].state.playing = not args.hifi
    fixture[HIFI_ID].state.playing = args.hifi
    panel = OutputPanel(app, drivers=fixture)
    panel._cards = {CARD["name"]: CARD}
    stack = panel.build(width, height)
    frame.append(stack)
    if args.detail:
        panel.show_detail(HIFI_ID if args.hifi else KEF_ID)
    win.set_child(frame)
    win.present()
    loop = GLib.MainLoop()
    GLib.timeout_add(450, loop.quit)
    loop.run()

    w, h = stack.get_width(), stack.get_height()
    if win.get_width() != width or win.get_height() != height or not (0 < w <= width and 0 < h <= height - 48):
        raise RuntimeError(f"requested {width}x{height}, window {win.get_width()}x{win.get_height()}, panel {w}x{h}")
    page = stack.get_visible_child()
    if page.get_hadjustment().get_upper() > page.get_width():
        raise RuntimeError(f"horizontal overflow at {width}")
    if args.hidden and phone.id in panel.lines:
        raise RuntimeError("hidden phone visible")
    if len([line for line in panel.lines.values() if line.row.expanded]) != 1:
        raise RuntimeError("expected one expanded line")
    snap = Gtk.Snapshot()
    Gtk.WidgetPaintable.new(frame).snapshot(snap, frame.get_width(), frame.get_height())
    node = snap.to_node()
    if node is None:
        raise RuntimeError("no render node")
    renderer = Gsk.CairoRenderer()
    renderer.realize_for_display(win.get_display())
    try:
        tex = renderer.render_texture(node, None)
    finally:
        renderer.unrealize()
    if not tex.save_to_png(args.out):
        raise RuntimeError(f"could not write {args.out}")
    print(f"wrote {args.out} (window {width}x{height}, panel {w}x{h}, content {page.get_vadjustment().get_upper():g})")
    win.destroy()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out")
    parser.add_argument("width", nargs="?", type=int, default=360)
    parser.add_argument("--height", type=int, default=760)
    for option in ("bt", "detail", "hidden", "hifi"):
        parser.add_argument("--" + option, action="store_true")
    main(parser.parse_args())
