"""Omaamp on the Mac's desktop: media keys and Now Playing, and the menu bar item that stands in for the bar widget.

It takes the place of ``mpris.MprisServer`` and is told of changes the same way. What it shows is decided by plain
functions; ``Desk`` only hands that to AppKit and MediaPlayer.
"""

from __future__ import annotations

import sys

from gi.repository import GLib

from . import control
from .speakers import speaker_pref

SKIP_TITLE = 38  # characters of the title in the menu bar


def short(text: str, n: int = SKIP_TITLE) -> str:
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def bar_title(app) -> str:
    """The text beside the note in the menu bar: the song while it plays, nothing otherwise."""
    t = app.model.track or {}
    return short(t.get("title") or "") if app.model.playing and app.prefs.get("mac_bar_title", True) else ""


def menu(app) -> list:
    """(label, action, options) for each line; None is a divider. A list as action is a submenu, a tuple
    ("slider", value, setter) the volume."""
    m, t = app.model, app.model.track or {}
    lines: list = []
    if t:
        lines.append((short(t.get("title") or "", 60), app.restore, {}))
        if t.get("artist"):
            lines.append((short(t["artist"], 60), None, {}))
        lines.append(None)
    lines += [("Pause" if m.playing else "Play", lambda: app.action("pause" if m.playing or m.paused else "play"), {}),
              ("Next", lambda: app.action("next"), dict(enabled=bool(t))),
              ("Previous", lambda: app.action("prev"), dict(enabled=bool(t))), None]
    rows = control.records(app)
    speaker, driver = control.target(app) if app.speakers else (None, None)
    if m.snapshot.get("device") and not control.amplifier(app, speaker, driver):
        cap = speaker_pref(app.prefs, speaker.id, "volume_cap") if speaker else None
        top = 1.0 if cap is None else cap / 100
        lines.append(("Volume", ("slider", min(top, m.volume_frac), top, lambda v: app.set_volume(v, final=True)), {}))
    elif m.snapshot.get("device"):
        lines.append(("Volume is on the amplifier", None, {}))
    if rows:
        lines.append(("Speakers", [(r["name"], lambda i=r["id"]: app.play_on_speaker(i),
                                    dict(on=r["active"], enabled=r["reachable"])) for r in rows], {}))
    if app.has_sound:
        on = app.prefs["call_action"] != "off"
        lines.append(("Pause during calls", lambda: set_calls(app, "off" if on else "pause"), dict(on=on)))
    lines += [None, ("Open Omaamp", app.restore, {}), ("Quit and stop music", app.quit_all, {})]
    return lines


def set_calls(app, what: str) -> None:
    app.prefs.update(call_action=what, call_autopause=what == "pause")
    app.prefs.save()


def now_playing(model) -> dict:
    """What macOS shows in Control Center, by MediaPlayer's own keys."""
    t = model.track or {}
    if not t:
        return {}
    info = {"title": t.get("title") or "", "artist": t.get("artist") or "", "albumTitle": t.get("album") or "",
            "playbackDuration": float(model.duration or 0), "MPNowPlayingInfoPropertyElapsedPlaybackTime": float(model.position()),
            "MPNowPlayingInfoPropertyPlaybackRate": 1.0 if model.playing else 0.0}
    return info


class Desk:
    """Started once; never fatal: without it Omaamp has no media keys, nothing else changes."""

    def __init__(self, app):
        self.app = app
        self.owned = False
        self.conn = None  # as MprisServer has: no D-Bus here
        self._item = self._target = self._ns = None
        self._keep: list = []
        self._last: tuple = ()
        self._title = None

    def start(self) -> None:
        if self._ns is not None:
            return
        try:
            self._load()
            self._keys()
            self._bar()
            self.owned = True
            self.changed()
        except Exception as exc:  # noqa: BLE001 - see the class
            print(f"omaamp: no media keys or menu bar item: {exc}", file=sys.stderr)

    def _load(self) -> None:
        from rubicon import objc
        from rubicon.objc import runtime

        for name in ("AppKit", "MediaPlayer"):
            runtime.load_library(name)
        self._ns = objc

        desk = self

        class OmaampDeskTarget(objc.NSObject):
            @objc.objc_method
            def act_(self, sender) -> None:
                desk._act(int(sender.tag))

            @objc.objc_method
            def slide_(self, sender) -> None:
                desk._slide(float(sender.doubleValue))

            @objc.objc_method
            def menuNeedsUpdate_(self, menu) -> None:
                desk._fill(menu)

        self._target = OmaampDeskTarget.alloc().init()

    # ------------------------------------------------------------- media keys
    def _keys(self) -> None:
        objc, app = self._ns, self.app
        centre = objc.ObjCClass("MPRemoteCommandCenter").sharedCommandCenter()

        def play():
            if not app.model.playing:
                app.action("pause" if app.model.paused else "play")

        def pause():
            if app.model.playing:
                app.action("pause")

        def add(command, act):
            def pressed(event: objc.objc_id) -> int:
                GLib.idle_add(lambda: (act(), False)[1])
                return 0  # MPRemoteCommandHandlerStatusSuccess

            block = objc.Block(pressed)
            self._keep.append(block)  # Objective-C calls it later; Python must not free it
            command.enabled = True
            command.addTargetWithHandler_(block)

        add(centre.togglePlayPauseCommand, lambda: app.action("pause"))
        add(centre.playCommand, play)
        add(centre.pauseCommand, pause)
        add(centre.nextTrackCommand, lambda: app.action("next"))
        add(centre.previousTrackCommand, lambda: app.action("prev"))

        def seek(event: objc.objc_id) -> int:
            at = float(objc.ObjCInstance(event).positionTime)
            GLib.idle_add(lambda: (app.seek_to(at), False)[1])
            return 0

        block = objc.Block(seek)
        self._keep.append(block)
        centre.changePlaybackPositionCommand.enabled = True
        centre.changePlaybackPositionCommand.addTargetWithHandler_(block)

    # ----------------------------------------------------------- the menu bar
    def _bar(self) -> None:
        objc = self._ns
        self._item = objc.ObjCClass("NSStatusBar").systemStatusBar.statusItemWithLength_(-1.0)
        self._item.retain()
        image = objc.ObjCClass("NSImage").imageWithSystemSymbolName_accessibilityDescription_("music.note", "Omaamp")
        self._item.button.image = image
        self._item.button.imagePosition = 2  # NSImageLeft
        menu = objc.ObjCClass("NSMenu").alloc().init()
        menu.autoenablesItems = False
        menu.delegate = self._target
        self._item.menu = menu

    def _fill(self, menu) -> None:
        menu.removeAllItems()
        self._acts: list = []
        self._lines(menu, globals()["menu"](self.app))

    def _lines(self, menu, lines) -> None:
        objc = self._ns
        Item = objc.ObjCClass("NSMenuItem")
        for line in lines:
            if line is None:
                menu.addItem_(Item.separatorItem())
                continue
            text, act, how = line
            item = Item.alloc().initWithTitle_action_keyEquivalent_(text, None, "")
            item.enabled = act is not None and how.get("enabled", True)
            item.state = 1 if how.get("on") else 0
            if isinstance(act, list):
                sub = objc.ObjCClass("NSMenu").alloc().init()
                sub.autoenablesItems = False
                self._lines(sub, act)
                item.submenu = sub
            elif isinstance(act, tuple):
                item.view = self._slider(act)
            elif act is not None:
                item.target = self._target
                item.action = objc.SEL("act:")
                item.tag = len(self._acts)
                self._acts.append(act)
            menu.addItem_(item)

    def _slider(self, act):
        objc = self._ns
        _, value, top, self._slid = act
        box = objc.ObjCClass("NSView").alloc().initWithFrame_(objc.NSMakeRect(0, 0, 220, 26))
        slider = objc.ObjCClass("NSSlider").sliderWithValue_minValue_maxValue_target_action_(
            value, 0.0, top, self._target, objc.SEL("slide:"))
        slider.continuous = False  # one volume command when it is let go: Spotify counts them
        slider.frame = objc.NSMakeRect(14, 3, 192, 20)
        box.addSubview_(slider)
        return box

    def _act(self, tag: int) -> None:
        if 0 <= tag < len(self._acts):
            act = self._acts[tag]
            GLib.idle_add(lambda: (act(), False)[1])

    def _slide(self, value: float) -> None:
        GLib.idle_add(lambda: (self._slid(value), False)[1])

    # ----------------------------------------------------------------- changes
    def changed(self) -> None:
        if not self.owned:
            return
        m = self.app.model
        title = bar_title(self.app)
        if title != self._title:
            self._title = title
            self._item.button.title = f" {title}" if title else ""
        key = (m.playing, m.paused, (m.track or {}).get("path"), (m.track or {}).get("title"), round(m.duration or 0))
        jumped = bool(self._last) and abs(m.position() - self._expected()) > 2.0
        if key == self._last and not jumped:
            return
        self._last = key
        self._at = (GLib.get_monotonic_time() / 1e6, m.position())
        objc = self._ns
        centre = objc.ObjCClass("MPNowPlayingInfoCenter").defaultCenter()
        info = now_playing(m)
        centre.nowPlayingInfo = objc.ns_from_py(info) if info else None
        centre.playbackState = 1 if m.playing else 2 if m.paused else 3

    def _expected(self) -> float:
        then, at = self._at
        return at + (GLib.get_monotonic_time() / 1e6 - then if self.app.model.playing else 0.0)

    def stop(self) -> None:
        if not self.owned:
            return
        self.owned = False
        objc = self._ns
        objc.ObjCClass("MPNowPlayingInfoCenter").defaultCenter().playbackState = 3
        objc.ObjCClass("NSStatusBar").systemStatusBar.removeStatusItem_(self._item)
