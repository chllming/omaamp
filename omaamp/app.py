"""Omaamp: a Spotify player for Omarchy, as flat tiles over a 3D scene that plays along.

This is the application: playback, speakers, equalizer, sign-in and settings. The window and its
tiles are in window.py, tiles.py, deck.py and playlist.py; the scene is in scene/. Without a Spotify
account of its own, audio, EQ and FFT live in the cliamp daemon (see engine.py); artwork, artist pages
and suggestions come from the Spotify Web API with the user's own app (see spotify.py and signin.py).
"""

from __future__ import annotations

import copy
import os
import subprocess
import sys
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

from . import engine as eng  # noqa: E402
from . import host, paths, soloist_run  # noqa: E402
from . import spotify as sp  # noqa: E402
from . import __version__, callguard, dsp, hypr, macaudio, macdesk, outputs, pweq, room, signalpath, update, viz  # noqa: E402
from .analyzer import Analyzer  # noqa: E402
from .backends.connect import Connect  # noqa: E402
from .bluetooth import drop_should_pause, follow_sink, reconnect_target, set_codec, sink_address  # noqa: E402
from .outputpanel import OutputPanel, preset_for_sink  # noqa: E402
from .speakers import SpeakerHub, set_speaker_pref, speaker_pref  # noqa: E402
from .mpris import MprisServer  # noqa: E402
from .images import ImageLoader  # noqa: E402
from .library import Library  # noqa: E402
from .queueing import Queue  # noqa: E402
from .handoff import Handoff  # noqa: E402
from . import control, menu_items  # noqa: E402
from .look import Look, desktop_metrics  # noqa: E402
from .menus import popup_menu  # noqa: E402
from .model import EQ_FREQS, EQ_PRESETS, VOL_MAX_DB, VOL_MIN_DB, DEFAULT_PREFS, Model, Prefs, fmt_time  # noqa: E402
from .scene import MODES  # noqa: E402
from .signin import SignInFlow, focus_window  # noqa: E402
from .theme import ThemeWatcher, hex_to_rgb, load_palette, resolve_fonts  # noqa: E402
from .tiles import LAYOUTS  # noqa: E402
from .window import OmaampWindow  # noqa: E402

APP_ID = paths.APP_ID
SCRATCH_PLAYLIST = "Omaamp"  # cliamp local playlist used to load album/suggestion lists


def scroller_text(track: dict) -> str:
    """The sine scroller's line: the song, and the greetings no demo goes without."""
    when = f"{track['album']} ({track['year']})" if track.get("album") and track.get("year") else track.get("album")
    song = [b for b in (track.get("title"), track.get("artist") or track.get("station"), when) if b]
    return "  *  ".join([*[s[:90] for s in song], "omaamp sends greetings to everyone still awake"]).upper()


class OmaampApp(Gtk.Application):
    def __init__(self, isolated: bool = False):
        flags = Gio.ApplicationFlags.HANDLES_COMMAND_LINE
        if isolated or host.MAC:  # a Mac has no session bus; macOS itself keeps an app to one copy
            # Test/demo runs must never be forwarded to the user's running player.
            flags |= Gio.ApplicationFlags.NON_UNIQUE
        super().__init__(application_id=APP_ID, flags=flags)
        self._isolated = isolated
        self.prefs = Prefs()
        self.model = Model(self.prefs)
        self.window: OmaampWindow | None = None
        self.engine = None
        self.api = sp.SpotifyAPI()
        self.images = ImageLoader()
        self.library = Library()
        self.artist_info: dict = {}
        self.pal = None
        self._fonts = None
        self._css = Gtk.CssProvider()
        self._last_state_poll = 0.0
        self._volume_sent = 0.0
        self._snapshot_seen = False
        self.flow: SignInFlow | None = None
        self.connect: Connect | None = None
        self.speakers: SpeakerHub | None = None  # KEF/Sonos drivers; None in demo and test renders
        self.output_panel: OutputPanel | None = None
        self._speaker_volume_sent: dict[str, float] = {}
        self._dsp_pending: dict[str, tuple] = {}
        self._sinks_known = False  # the first sink list is a baseline, not a change
        self._pending_bt_play = ""  # a Bluetooth speaker asked to play here: use its output once it appears
        self._pending_airplay = ""  # likewise for an AirPlay speaker (by name) while discovery finds it
        self._bt_reconnect_done = False  # key -> (value, until): shown until the speaker confirms
        self.queue = Queue(self)
        self.control = control.Control(self)
        self.handoff = Handoff(self)
        self._nudge_timer = 0
        self._standby_timer = 0
        self.mpris: MprisServer | macdesk.Desk | None = None
        self.update_note = self.update_url = ""  # what the menu says about a newer version
        self.calls: callguard.InApp | None = None  # a Mac; on Omarchy it is a service
        self._volume_settle = 0
        self._on_screen = (0.0, True)  # (checked at, answer), see connect_on_screen
        self._announced_block = 0.0
        if host.MAC:
            self.pweq = macaudio.TapEQ()
            self.pweq.on_state = lambda: GLib.idle_add(self._tap_changed)
            self.analyzer = macaudio.TapAnalyzer(self.pweq)
            self.room = macaudio.MacRoom()
        else:
            self.pweq = pweq.PipeWireEQ()
            self.analyzer = Analyzer()
            self.room = room.Room()  # the scene's ear when another device plays
        self.mics: list[room.Mic] = []
        self._dead_mics: set[str] = set()
        self._room_wanted = self._room_checked = 0.0
        self._room_busy = False
        self.feed = viz.Feed()
        self.colors = viz.Colors()
        self.look: Look | None = None
        self.rendering = False  # an offscreen render: act as if focused and visible
        self._auto_mode = ""  # the scene the automatic changes picked, until the user picks one
        self._feed_eq_key = None
        self._album_url = None
        self._scroller = None
        self._eq_anim = None
        self._eq_anim_bands = None
        self._eq_anim_preamp = 0.0
        self._last_eq_push = 0.0
        self._clip_until = 0.0  # the EQ's CLIP light stays lit until then
        self._stream_spec = ""  # the Spotify app's stream format, refreshed with the sinks
        self._audio_busy = False
        self._finishing = self._quitting = False
        self._local_checked = 0.0
        self._sink_cache: list = []
        self._snapshot_path = None
        self._demo = False
        self._autostart = True
        self.add_main_option("snapshot", 0, GLib.OptionFlags.NONE, GLib.OptionArg.STRING, "Render the window to a PNG and exit (testing)", "FILE")
        self.add_main_option("no-engine", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE, "Do not auto-start cliamp", None)
        self.add_main_option("demo", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE, "Show fake playback state (testing)", None)
        self.add_main_option("connect", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE, "Open the Connect Spotify page", None)
        self._open_setup = False

    @property
    def connect_mode(self) -> bool:
        """Spotify plays on a Spotify Connect device, driven over the Web API.

        Spotify refuses audio keys to open-source engines (librespot) on many
        accounts, so Connect is the default whenever Omaamp has a Web API token.
        """
        return (not self._demo and self.api.connected
                and self.prefs.get("backend", "connect") == "connect")

    @property
    def has_sound(self) -> bool:
        """Can Omaamp hear, equalize and route sound on this computer? Always on Omarchy; a Mac needs macOS 14.2."""
        return not host.MAC or macaudio.available()

    def _tap_changed(self) -> bool:
        """A Mac: what the equalizer does changed (see macaudio.TapEQ)."""
        if self._finishing:
            return GLib.SOURCE_REMOVE
        if self.pweq.state == "gone":
            self._refresh_sinks()  # may pause: the output left
        if self.window:
            self.window.redraw()
        return GLib.SOURCE_REMOVE

    @property
    def uses_engine(self) -> bool:
        """Playback by the embedded engine instead of Spotify Connect: only by choice, and never on a Mac."""
        return not host.MAC and self.prefs.get("backend", "connect") != "connect"

    def _start_connect(self) -> None:
        if self.connect is None:
            self.connect = Connect(self.api, self.on_connect_snapshot, self.connect_error, self.connect_on_screen)
            self.connect.preferred = self.prefs.get("connect_device") or ""
            self.connect.on_queue = self.queue_changed
        if self.mpris is None:
            self.mpris = macdesk.Desk(self) if host.MAC else MprisServer(self)
        self.engine.autostart = False
        self.model.connected = True
        self.model.engine_note = ""
        self.connect.start()
        if not self._snapshot_path:  # test renders never claim MPRIS or start services
            self.connect.configure_local(self.prefs)
            self._start_speakers()
            self.mpris.start()
            if not self._standby_timer:
                self._standby_timer = GLib.timeout_add_seconds(1, self.handoff.tick)
            self.refresh_outputs()
            if not host.MAC:
                host.spawn("systemctl", "--user", "start", "omaamp-callguard.service")
            elif self.has_sound and self.calls is None:
                self.calls = callguard.InApp(self, macaudio.captures_now)
                GLib.timeout_add(500, lambda: not self._finishing and self.calls.tick())
        if self.window:
            self.window.pl.on_connection(True)
            self.window.redraw()

    # -------------------------------------------------------------- speakers
    def _start_speakers(self) -> None:
        if self.speakers is not None or self._demo:
            return
        try:
            self.speakers = SpeakerHub(self._on_speakers_changed, prefs=self.prefs,
                                       on_driver_event=self._on_speaker_event, on_state=self._on_speaker_state)
            self.speakers.start()
        except Exception as exc:  # noqa: BLE001 - no speaker list: Connect alone, as before 0.8
            print(f"omaamp: speakers unavailable: {exc}", file=sys.stderr)
            self.speakers = None
            return
        self.connect.pushing = lambda: bool(self.speakers and self.speakers.pushing(*control.identity(self.model.snapshot)))
        self._feed_connect(self.connect.devices)

    def _feed_connect(self, devices) -> None:
        """Spotify Connect devices for the speaker list, always including the one playing now."""
        if not self.speakers:
            return
        here_name = host.name()
        local = self.connect.local_device() if self.connect else None
        name, kind, current_id = control.identity(self.model.snapshot)
        devs = [d for d in devices or [] if d.get("name") != soloist_run.device_name()
                and not (d.get("name", "").casefold() == here_name.casefold() and d.get("type") == "Computer")]
        # Keep the launch action even if neither local backend is running.
        here = name.casefold() == here_name.casefold() and kind in ("", "Computer")
        devs.append({"name": here_name, "type": "Computer",
                     "id": current_id if here else (local or {}).get("id", "")})
        if name and not here and not any(
                (d.get("id") == current_id if current_id else d.get("name") == name) for d in devs):
            devs.append({"name": name, "type": kind, "id": current_id})
        self.speakers.registry.update_connect(devs)

    def _active_driver(self):
        """(speaker, driver) for the Connect device playing now; either may be None."""
        if not self.speakers:
            return None, None
        speaker = self.speakers.active(*control.identity(self.model.snapshot))
        return (speaker, self.speakers.driver(speaker.id)) if speaker else (None, None)

    def _play_driver(self):
        """Choose the same destination as Connect, including an idle selection."""
        device = self.connect.play_target
        if not device or not self.speakers:
            return self._active_driver()
        speaker = self.speakers.active("", "", device)
        return (speaker, self.speakers.driver(speaker.id)) if speaker else (None, None)

    def _on_speakers_changed(self, speakers) -> None:
        self.control.publish()
        self.speakers.follow(*control.identity(self.model.snapshot))
        bluez = getattr(self.speakers.registry, "bluez", None)
        if bluez is not None and bluez.devices and not self._bt_reconnect_done:
            self._bt_reconnect_done = True
            addr = reconnect_target(bluez.devices, self.prefs)
            if addr:
                bluez.connect(addr)
        # A Bluetooth speaker came or went: its PipeWire output follows a second or two later.
        GLib.timeout_add(2000, self._refresh_sinks)
        if self.output_panel:
            self.output_panel.refresh()
        if self.window:
            self.window.redraw()

    def _is_active(self, speaker) -> bool:
        active = self.speakers.active(*control.identity(self.model.snapshot)) if self.speakers else None
        return active is not None and active.id == speaker.id

    def _on_speaker_state(self, speaker, state) -> None:
        self.control.publish()
        if self.output_panel:
            self.output_panel.refresh()
        if not self._is_active(speaker):
            return
        d = self.speakers.driver(speaker.id, start=False)
        if (d is not None and "volume" in d.caps and state.volume is not None and "volume" not in self.model.drag):
            self.model.snapshot["volume_pct"] = state.volume  # the speaker's own volume, no Web API call
        if self.window:
            self.window.redraw()

    def _speaker_dsp(self) -> list:
        """The active speaker's own sound settings, with values just set shown until the speaker confirms."""
        _, d = self._active_driver()
        if d is None or "dsp" not in d.caps:
            return []
        now = time.monotonic()
        out = []
        for c in d.dsp_controls():
            pending = self._dsp_pending.get(c.key)
            if pending is not None:
                value, until = pending
                if value == c.value or now > until:
                    self._dsp_pending.pop(c.key, None)
                else:
                    c = type(c)(c.key, c.label, c.kind, c.values, value, c.unit, c.default)
            out.append(c)
        return out

    def set_speaker_dsp(self, key: str, value) -> None:
        _, d = self._active_driver()
        if d is None or "dsp" not in d.caps:
            return
        self._dsp_pending[key] = (value, time.monotonic() + 4.0)
        try:
            d.set_dsp(key, value)
        except NotImplementedError:
            self._dsp_pending.pop(key, None)
            self.model.say("This speaker does not offer that setting", 2)
            return
        if self.window:
            self.window.redraw()

    def show_speaker_settings(self) -> None:
        """The Output panel's "Sound settings": show the EQ panel, which holds the speaker's settings."""
        self._show_panel("eq")

    def _on_speaker_event(self, speaker, state) -> None:
        """Playing or the track changed on the active speaker: one Connect refresh instead of waiting a poll."""
        if self.connect and self._is_active(speaker):
            self.connect.refresh(min_age=1.0)

    # --------------------------------------------------------------- startup
    def do_startup(self):  # once, in the first instance only
        real = not (self._isolated or {"--demo", "--snapshot"} & set(sys.argv))
        if real and (os.environ.get("WAYLAND_DISPLAY") or host.MAC):
            update.trying()  # before GTK: a version that cannot open its window must count too
        Gtk.Application.do_startup(self)

    def do_command_line(self, command_line):
        opts = command_line.get_options_dict().end().unpack()
        if self.window is None:
            self._snapshot_path = opts.get("snapshot")
            self._demo = bool(opts.get("demo"))
            self._autostart = not opts.get("no-engine") and not self._demo
            self.prefs.readonly = self._demo or bool(self._snapshot_path)
        self._open_setup = bool(opts.get("connect"))
        self.activate()
        return 0

    def do_activate(self):
        if self.window is not None:
            self.restore()
            if self._open_setup:
                self.open_setup()
            return
        self._fonts = resolve_fonts()
        if not self._demo and self.api.connected:
            self.library.load()
        self.rendering = bool(self._snapshot_path)
        self._load_look()
        self.theme_watch = ThemeWatcher(self.on_theme)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), self._css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
        self.window = OmaampWindow(self)
        self._tell_colors()
        self.window.connect("close-request", self._on_close_request)
        self.window.connect("notify::is-active", self._on_window_active)
        if host.MAC:  # what the application menu's Quit and the Dock's call
            leave = Gio.SimpleAction(name="quit")
            leave.connect("activate", lambda *_: self.quit_all())
            self.add_action(leave)
            self.set_accels_for_action("app.quit", ["<Meta>q"])
        if self._demo:
            self.engine = _NullEngine()
            self._load_demo()
        else:
            self.engine = eng.Engine(self.on_snapshot, self.on_connection)
            self.engine.autostart = self._autostart
            # Without a private client ID the shared one is throttled and wedges
            # cliamp's library calls, so send people to setup first.
            if not self.api.connected and (host.MAC or not sp.read_client_id()):
                self._open_setup = True
            if self.connect_mode:
                GLib.idle_add(lambda: (self._start_connect(), GLib.SOURCE_REMOVE)[1])
            elif host.MAC:  # no engine to fall back on
                self.engine.autostart = False
                self.model.engine_note = "connect spotify to begin"
            elif not self._autostart:
                self.model.engine_note = "cliamp not running (--no-engine)"
                self.engine.start()
            else:
                if not eng.socket_alive():
                    self.model.engine_note = "starting cliamp"
                    try:
                        eng.start_engine()
                    except (OSError, FileNotFoundError) as exc:
                        self.model.engine_note = str(exc)
                self.engine.start()
        GLib.timeout_add(33, self._tick)
        self.window.present()
        if self._open_setup:
            self.open_setup()
        if not (self._isolated or self._demo or self._snapshot_path):
            self._watch_updates()
        if self._snapshot_path:
            GLib.timeout_add(int(os.environ.get("OMAAMP_SNAPSHOT_DELAY", "300")), self._write_snapshot)

    def _load_look(self):
        self.pal = load_palette(self.prefs.get("theme", "auto"), self._fonts)
        self.look = Look(self.pal, self.prefs.get("text_size", "reading"))
        self._css.load_from_string(self.look.css())

    def on_theme(self):
        self._fonts = resolve_fonts()
        self._load_look()
        if self.window:
            self._tell_colors()
            self.window.pl.restyle()
            self.window.redraw()
            self.window.relayout()

    def set_theme(self, choice: str):
        self.prefs["theme"] = choice
        self.prefs.save()
        self.on_theme()
        self.model.say(self.pal.name.lower(), 1.5)

    def set_text_size(self, size: str):
        self.prefs["text_size"] = size
        self.prefs.save()
        self.on_theme()

    def window_active(self) -> bool:
        return bool(self.window and self.window.is_active())

    # ---------------------------------------------------------------- layout
    def layout_preset(self) -> str:
        name = self.prefs.get("layout")
        return name if name in LAYOUTS else "tiles"

    def set_layout_preset(self, name: str):
        old = self.layout_preset()
        if old != name:
            if old != "full":
                self.prefs["layout_back"] = old
            self.prefs["layout"] = name
        self.window.woke()
        self._layout_changed()

    def toggle_focus(self):
        """The whole window for the scene, and back to what was there before."""
        back = self.prefs.get("layout_back")
        self.set_layout_preset((back if back in ("tiles", "mini") else "tiles") if self.layout_preset() == "full"
                               else "full")

    def toggle_mini(self):
        self.set_layout_preset("tiles" if self.layout_preset() == "mini" else "mini")

    def _layout_changed(self):
        self.prefs.save()
        self.window.relayout()
        self.window.redraw()

    def panel_visible(self, panel: str) -> bool:
        return self.layout_preset() != "full" and bool(self.prefs.get(panel + "_visible")) and not (
            panel == "eq" and self.layout_preset() == "mini")

    def _show_panel(self, panel, show=True):
        if show and (self.layout_preset() == "full" or (panel == "eq" and self.layout_preset() == "mini")):
            self.prefs["layout"] = "tiles"
        self.prefs[panel + "_visible"] = show
        self._layout_changed()

    def toggle_eq(self):
        self._show_panel("eq", not self.panel_visible("eq"))

    def toggle_pl(self):
        self._show_panel("pl", not self.panel_visible("pl"))
        if self.panel_visible("pl"):
            self.window.pl.reload(force=False)

    def show_tab(self, name: str):
        self._show_pl()
        self.window.pl.show_tab(name)

    def toggle_dense(self):
        self.prefs["pl_dense"] = not self.prefs.get("pl_dense", False)
        self.window.pl.sync_density()
        self.prefs.save()

    def toggle_time_mode(self):
        self.prefs["time_remaining"] = not self.prefs["time_remaining"]
        self.prefs.save()

    # ------------------------------------------------------------ visualizer
    def viz_mode(self) -> str:
        mode = self._auto_mode or self.prefs.get("viz_mode") or "bars"
        return mode if mode in MODES or mode == "off" else "bars"

    def viz_colors(self) -> str:
        scheme = self.prefs.get("viz_colors") or "theme"
        return scheme if scheme in viz.SCHEMES else "theme"

    def set_viz_mode(self, mode: str) -> None:
        self._auto_mode = ""
        self.prefs["viz_mode"] = mode
        if mode != "off":
            kind = viz.kind(mode)
            self.prefs[kind + "_mode"] = mode
            if kind != "chill":
                self.prefs["loud"] = kind
        self.prefs.save()
        self.model.say(viz.MODE_LABELS.get(mode, mode).lower())
        if self.window:
            if mode == "off":
                self.window.scene_off()
            elif self.window.scene.state == "failed":
                self.window.scene.retry()
            self.window.kick_frames()

    def set_viz_colors(self, scheme: str) -> None:
        self.prefs["viz_colors"] = scheme
        self.prefs.save()
        label = "cover colours" if scheme == "album" else viz.SCHEME_LABELS.get(scheme, scheme).lower()
        self.model.say(label + (" (this cover has none)" if scheme == "album" and not self.colors.album else ""))
        self._tell_colors()

    def scene_stops(self) -> list:
        """The scene's gradient. It is always a dark room, so schemes are never darkened for light themes."""
        scheme = self.viz_colors()
        if scheme == "album" and self.colors.album:
            low, mid, high = self.colors.album
            return [(0.0, low), (0.55, mid), (1.0, high)]
        if scheme in viz.FIXED:
            return [(o, hex_to_rgb(c)) for o, c in viz.FIXED[scheme]]
        if scheme == "rainbow":
            return self.colors.stops(scheme, self.pal, 0.0)[1]
        return self.look.stops

    def _tell_colors(self) -> None:
        if self.window:
            self.window.scene.tell("theme", self.look.bg)
            self.window.set_colors(self.scene_stops())

    def cycle_vis(self):
        self.set_viz_mode(viz.after(self.viz_mode()))

    @property
    def chill(self) -> bool:
        return self.viz_mode() in viz.CHILL

    @property
    def concert(self) -> bool:
        return self.viz_mode() in viz.CONCERT

    def _go_to(self, kind: str) -> None:
        """The scene last used of this kind."""
        kin = viz.FAMILIES.get(kind, viz.PARTY)
        mode = self.prefs.get(kind + "_mode")
        self.set_viz_mode(mode if mode in kin else kin[0])

    def toggle_chill(self):
        """Between the quiet scenes and the loud ones, back to the one last used of each."""
        self._go_to(self.prefs.get("loud") or "party" if self.chill else "chill")

    def toggle_concert(self):
        self._go_to("party" if self.concert else "concert")

    def auto_scene(self) -> None:
        """The next scene, picked by the player; the user's own choice stays saved."""
        self._auto_mode = viz.after(self.viz_mode())

    def toggle_auto(self):
        self.prefs["scene_auto"] = not self.prefs.get("scene_auto")
        self.prefs.save()
        if not self.prefs["scene_auto"] and self._auto_mode:
            self.prefs["viz_mode"], self._auto_mode = self._auto_mode, ""
        self.model.say("scenes change by themselves" if self.prefs["scene_auto"] else "this scene stays")

    def set_bling(self, value: float) -> None:
        self.prefs["bling"] = round(max(0.0, min(1.0, value)), 2)
        self.prefs.save()
        self.model.say(f"bling {self.prefs['bling'] * 100:.0f}%")
        self.window.kick_frames()

    def set_scene_fps(self, fps: int) -> None:
        self.prefs["scene_fps"] = fps
        self.prefs.save()
        self.window.kick_frames()

    def cycle_colors(self):
        scheme = self.viz_colors()
        self.set_viz_colors(viz.SCHEMES[(viz.SCHEMES.index(scheme) + 1) % len(viz.SCHEMES)])

    def scene_note(self) -> str:
        """The menu's line about what draws the scene."""
        scene = self.window.scene
        if scene.state == "failed":
            return "3D unavailable: try again"
        return f"3D on {scene.gpu}" if getattr(scene, "gpu", "") else "3D scene"

    def retry_scene(self) -> None:
        self.window.scene.retry()
        self.window.kick_frames()

    def show_viz_menu(self, widget, x, y):
        def show(found=None):
            self.mics = self.mics if found is None else found
            if self.window and widget.get_mapped():
                popup_menu(widget, x, y, menu_items.visualizer(self))

        if self.mics or self._demo or not self.connect_mode:
            show()
        else:  # the menu lists the microphones
            self.api.run(room.mics, show, lambda _exc: show())

    def eq_moving(self) -> bool:
        return self._eq_anim is not None

    def update_feed(self, now: float) -> None:
        m = self.model
        st = self.eq_state()
        key = (tuple(round(b, 2) for b in st["bands"]), st["on"])
        if key != self._feed_eq_key:
            self._feed_eq_key = key
            self.feed.set_eq(st["bands"], st["on"])
        an = self.analyzer if self.analyzer is not None and self.analyzer.fresh() and st["mode"] == "local" else None
        if an is not None and st["on"] and dsp.clip_risk(getattr(an, "peak_dbfs", -96.0), st["bands"],
                                                         st["preamp"] - st["headroom"]):
            self._clip_until = time.monotonic() + 1.0
        engine_bars = None
        if an is None and not self.connect_mode and not self._demo:
            bands, at = self.engine.bands()
            if time.monotonic() - at < 0.5 and bands:
                engine_bars = bands
        track = m.track or {}
        self.feed.sim.seed(track.get("path") or track.get("title") or "")
        hears = an is None and self.room.hears_music()
        if hears:
            an = self.room
        self.feed.update(now, analyzer=an, engine_bars=engine_bars, room=hears,
                         simulate=an is None and engine_bars is None and m.playing)

    # ---------------------------------------------------------------- the room
    def plays_elsewhere(self) -> bool:
        """Music on a device whose sound never passes through this computer."""
        return (self.connect_mode and not self._demo and self.has_sound and self.model.playing
                and self.eq_mode() in ("remote", "speaker"))

    def _sync_room(self, now: float) -> None:
        """Open the microphone only while there is something to hear and someone to see it."""
        if (self.prefs.get("room") == "on" and not self._finishing and self.plays_elsewhere()
                and self.viz_mode() != "off" and self.connect_on_screen()):
            self._room_wanted = now
        elif self.room.running and now - self._room_wanted > 2.0:  # not for the moment between two songs
            self.room.stop()
            self._dead_mics.clear()  # a muted one may be back by the next song
        if self._room_wanted != now:
            return
        if self.room.dead(now):
            self._dead_mics.add(self.room._target)
            self.room.stop()
            self._room_checked = 0.0
        if not self.room.running and not self._room_busy and now - self._room_checked > 5.0:
            self._room_checked, self._room_busy = now, True
            self.api.run(room.mics, self._open_room, lambda _exc: setattr(self, "_room_busy", False))

    def _open_room(self, found) -> None:
        self._room_busy, self.mics = False, found
        if self.prefs.get("room") != "on" or self._finishing or time.monotonic() - self._room_wanted > 2.0:
            return
        mic = room.choose(found, self.prefs.get("room_mic") or "", self._dead_mics)
        if mic is not None:
            self.room.start(mic.name)

    def set_room(self, choice: str) -> None:
        self.prefs["room"] = choice
        self.prefs.save()
        if choice != "on":
            self.room.stop()
        self._room_checked = 0.0
        self._dead_mics.clear()
        self.model.say("listening to the room" if choice == "on" else "the microphone stays off")

    def set_room_mic(self, name: str) -> None:
        self.prefs["room_mic"] = name
        self.room.stop()
        self.set_room("on")

    def ask_room(self, widget, x=0, y=0) -> None:
        """The one question before the microphone is used for the first time."""
        popup_menu(widget, x, y, menu_items.room_question(self))

    def room_note(self) -> str:
        """What the microphone is doing, for a tooltip."""
        if not self.room.running:
            return "no microphone gives a sound" if self._dead_mics else ""
        name = next((m.description for m in self.mics if m.name == self.room._target), self.room._target)
        return f"{name} {'moves the scene' if self.room.hears_music() else 'is on, but hears no music yet'}"

    def _sync_album_colors(self) -> None:
        """A new song: its cover goes to the scene, its colours to the gradient that follows covers."""
        if (text := scroller_text(self.model.track or {})) != self._scroller:
            self._scroller = text
            self.window.set_text(text)
        url = (self.model.track or {}).get("album_art_url") or None
        key = url, self.model.track.get("path") if url is None else None
        if key == self._album_url:
            return
        self._album_url = key
        self.colors.album = None
        if not url:
            self.window.set_cover(None)
            self._tell_colors()
            return

        def got(texture, want=key):
            if self._album_url == want and texture is not None:
                self.colors.album = viz.album_colors(texture)
                self.window.set_cover(texture)
                if self.viz_colors() == "album":
                    self._tell_colors()

        self.images.load(url, got)

    def _show_pl(self):
        if not self.panel_visible("pl"):
            self._show_panel("pl")

    def open_search(self):
        self._show_pl()
        self.window.pl.focus_search()

    def open_setup(self):
        self._show_pl()
        self.window.pl.show_setup(True)

    # ---------------------------------------------------------------- engine
    def on_connection(self, connected: bool):
        self.model.connected = connected
        if connected:
            self.model.engine_note = ""
            self._snapshot_seen = False
        elif self.flow is None:
            self.model.engine_note = "starting cliamp" if self.engine and self.engine.autostart else "cliamp not running"
        if self.window:
            self.window.pl.on_connection(connected)
            self.window.redraw()

    def on_snapshot(self, snap: dict):
        old = self.model.snapshot
        self.model.apply(snap)
        if not self._snapshot_seen:
            self._snapshot_seen = True
            self._restore_engine_settings()
        if self.prefs["eq_on"]:
            bands = snap.get("eq_bands")
            if isinstance(bands, list) and len(bands) == 10:
                self.prefs["eq_bands"] = bands
                self.prefs["eq_preset"] = snap.get("eq_preset") or "Custom"
        if "volume" not in self.model.drag:
            self.prefs["volume_db"] = self.model.volume_db
        if self.window:
            self.window.pl.on_snapshot(old, snap)
            if (old.get("track") or {}).get("path") != (snap.get("track") or {}).get("path"):
                self.artist_info = {}
            self._sync_art()
            self.window.redraw()

    def on_connect_snapshot(self, snap: dict):
        self.control.publish()
        old = self.model.snapshot
        if self.connect_mode and "volume_pct" in snap and "volume" not in self.model.drag:
            self.prefs["connect_volume"] = snap["volume_pct"]
        self.model.apply(snap)
        if self.speakers and control.identity(snap) != control.identity(old):
            self._dsp_pending.clear()
            self.model.drag.pop("volume", None)
            self._feed_connect(self.connect.devices if self.connect else [])
            self.speakers.follow(*control.identity(snap))
        if self.window:
            self.window.pl.on_snapshot(old, snap)
            if (old.get("track") or {}).get("path") != (snap.get("track") or {}).get("path"):
                self.artist_info = {}
            self._sync_art()
            self.window.redraw()
        if self.mpris:
            self.mpris.changed()
        if not self._snapshot_path:
            self._manage_local_audio(snap)

    def connect_error(self, exc, quiet: bool = False, info: bool = False):
        status = getattr(exc, "status", 0)
        if quiet and status in (0, 204):
            return
        if status == 401 and "not connected" in str(exc):
            return
        if status == 429 and quiet:
            # Background polls stop while blocked; say it once per block. The
            # main display keeps a note up until the block clears.
            if self.api.blocked_until == self._announced_block:
                return
            self._announced_block = self.api.blocked_until
        print(f"omaamp: spotify: {exc}", file=sys.stderr)
        if not quiet or status == 429:
            text = str(exc) if info or str(exc).startswith("Spotify") else f"Spotify: {exc}"
            self.model.say(text, 8 if status == 429 else (6 if info else 4))

    def limit_note(self, short: bool = False) -> str:
        """Status-line text while Spotify refuses Web API calls, else ''."""
        if not self.connect_mode or self.api.blocked_for() <= 0:
            return ""
        back = time.strftime("%H:%M", time.localtime(self.api.blocked_until))
        what = "Quota used up" if self.api.block_reason == sp.QUOTA_EXCEEDED else "Rate limited"
        return f"{what} · back {back}" if short else f"Spotify {what.lower()} · back {back}"

    def connect_on_screen(self) -> bool:
        """Is the window where the user can see it? Sets the Connect poll rate.

        Minimized means hidden. A tile on a workspace no monitor shows is hidden
        too; only Hyprland knows that, so ask it at most every three seconds.
        """
        now = time.monotonic()
        checked, answer = self._on_screen
        if now - checked < 3.0:
            return answer
        w = self.window
        if w is None or not w.get_visible() or not w.get_mapped():
            answer = False
        else:
            shown = hypr.window_on_screen()
            answer = True if shown is None else shown
        self._on_screen = (now, answer)
        return answer

    def _on_window_active(self, window, _pspec):
        if window.is_active() and not self.rendering and desktop_metrics() != self.look.metrics:
            self.on_theme()  # Hyprland's gaps, border or rounding were changed meanwhile
        if window.is_active() and window.pl.in_setup:
            window.pl.sync_setup()
        if window.is_active() and self.connect:
            self._on_screen = (time.monotonic(), True)
            self.connect.refresh()

    def placeholder_texture(self):
        """Cover for playlists without one: a quiet tile with a note (cached per theme)."""
        key = self.pal.name if self.pal else ""
        cached = getattr(self, "_placeholder", None)
        if cached and cached[0] == key:
            return cached[1]
        import cairo

        size = 96
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
        cr = cairo.Context(surface)
        grad = cairo.LinearGradient(0, size, size, 0)
        grad.add_color_stop_rgb(0, *self.pal.raised)
        grad.add_color_stop_rgb(1, *self.pal.lifted)
        cr.set_source(grad)
        cr.rectangle(0, 0, size, size)
        cr.fill()
        cr.set_source_rgb(*self.pal.faint)
        for hx in (0.34, 0.66):  # two beamed eighth notes
            cr.save()
            cr.translate(size * hx, size * 0.68)
            cr.scale(1.0, 0.75)
            cr.arc(0, 0, size * 0.085, 0, 6.2832)
            cr.restore()
            cr.fill()
            cr.rectangle(size * hx + size * 0.065, size * 0.30, size * 0.035, size * 0.38)
            cr.fill()
        cr.move_to(size * 0.405, size * 0.30)
        cr.line_to(size * 0.725, size * 0.24)
        cr.line_to(size * 0.725, size * 0.33)
        cr.line_to(size * 0.405, size * 0.39)
        cr.close_path()
        cr.fill()
        surface.flush()
        texture = Gdk.MemoryTexture.new(size, size, Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED,
                                        GLib.Bytes.new(bytes(surface.get_data())), surface.get_stride())
        self._placeholder = (key, texture)
        return texture

    def liked_texture(self):
        """Liked Songs cover: a heart on the theme's brand sweep (cached per theme)."""
        key = self.pal.name if self.pal else ""
        cached = getattr(self, "_liked", None)
        if cached and cached[0] == key:
            return cached[1]
        import cairo

        size = 96
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
        cr = cairo.Context(surface)
        grad = cairo.LinearGradient(0, size, size, 0)
        grad.add_color_stop_rgb(0, *self.pal.grad_b)
        grad.add_color_stop_rgb(1, *self.pal.grad_a)
        cr.set_source(grad)
        cr.rectangle(0, 0, size, size)
        cr.fill()
        cr.set_source_rgb(1, 1, 1)
        cx = size / 2
        cr.move_to(cx, size * 0.76)
        cr.curve_to(size * 0.14, size * 0.50, size * 0.24, size * 0.18, cx, size * 0.36)
        cr.curve_to(size * 0.76, size * 0.18, size * 0.86, size * 0.50, cx, size * 0.76)
        cr.fill()
        surface.flush()
        texture = Gdk.MemoryTexture.new(size, size, Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED,
                                        GLib.Bytes.new(bytes(surface.get_data())), surface.get_stride())
        self._liked = (key, texture)
        return texture

    def on_artist_info(self, artist: dict):
        self.artist_info = artist or {}

    def _restore_engine_settings(self):
        pid = eng.engine_pid()
        if pid is None or pid == self.prefs.get("engine_pid"):
            return
        self.prefs["engine_pid"] = pid
        snap = self.model.snapshot
        vol = self.prefs.get("volume_db")
        if vol is not None and abs(float(vol) - self.model.volume_db) > 0.05:
            self.engine.call("volume", {"value": float(vol)})
        if self.prefs["eq_on"]:
            self._apply_eq(self.prefs.get("eq_preset"), self.prefs.get("eq_bands"))
        elif any(abs(b) > 0.01 for b in snap.get("eq_bands") or []):
            self.engine.call("eq", {"name": "Flat"})
        self.prefs.save()

    def _apply_eq(self, preset, bands):
        if preset and preset in EQ_PRESETS:
            self.engine.call("eq", {"name": preset}, self.after_op, self.op_failed)
            return
        for i, value in enumerate((bands or [0.0] * 10)[:10]):
            self.engine.call("eq", {"band": i, "value": float(value)}, self.after_op, self.op_failed)

    def after_op(self, value):
        _result, snap = value
        if snap:
            self.on_snapshot(snap)

    def op_failed(self, exc):
        if host.MAC and not self.connect_mode:  # there is no other player to ask
            self.open_setup()
        elif getattr(exc, "needs_auth", False):
            self.set_needs_auth(True)
            self.model.say("Spotify not connected: menu > Spotify account", 3)
        elif getattr(exc, "code", "") == "conflict":
            self.window.pl.queue_dirty = True
        else:
            self.model.say(f"Error: {exc}", 3.5)
        print(f"omaamp: {exc}", file=sys.stderr)

    def set_needs_auth(self, value: bool):
        if self.model.needs_auth != value:
            self.model.needs_auth = value
            if self.window:
                self.window.pl._sync_chrome()
                self.window.redraw()

    # -------------------------------------------------------- list playback
    def request_queue(self, done, fail, force=False):
        self.queue.request(done, fail, force)

    def queue_changed(self, upcoming=None):
        if self.window:
            self.window.song.queue_changed(refresh=True)
            self.window.pl.queue_changed()

    def enqueue_tracks(self, tracks):
        self.queue.enqueue(tracks)

    def play_tracks(self, tracks: list[dict], start: int = 0, label: str = ""):
        """Replace the live queue with ``tracks`` and play from ``start``.

        cliamp has no bulk "replace live playlist" operation, so the list is
        saved as cliamp's local playlist "Omaamp" and loaded from there; the
        metadata (art URL, duration, album) survives the round trip.
        """
        tracks = [t for t in tracks if t and t.get("path")][:300]
        if not tracks or not self.model.connected:
            return
        if label:
            self.model.say(f"Loading {label}", 2.5)
        if self.connect_mode:
            self.handoff.wake(*self._play_driver(), lambda: self.connect.play_uris([t["path"] for t in tracks], start))
            return

        def loaded(value):
            self.after_op(value)
            self.window.pl.queue_dirty = True
            _r, snap = value
            if start > 0:
                params = {"index": start}
                rev = (snap or {}).get("playlist_revision")
                if rev:
                    params["if_revision"] = rev
                self.engine.call("queue.play", params, self.after_op, self.op_failed)

        def saved(_value):
            self.engine.call("provider.load", {"provider": "local", "playlist": SCRATCH_PLAYLIST}, loaded, self.op_failed)

        self.engine.call("playlist.replace", {"provider": "local", "playlist": SCRATCH_PLAYLIST, "tracks": tracks},
                         saved, self.op_failed)

    def play_album(self, album: dict):
        if not self.api.connected or not album.get("id"):
            return
        self.model.say(f"Loading {album.get('name', 'album')}", 2.5)
        if self.connect_mode:
            uri = album.get("uri") or f"spotify:album:{album['id']}"
            self.handoff.wake(*self._play_driver(), lambda: self.connect.play_context(uri))
            return

        def work():
            full = self.api.get_sync(f"/albums/{album['id']}")
            items = list((full.get("tracks") or {}).get("items") or [])
            nxt = (full.get("tracks") or {}).get("next")
            while nxt and len(items) < 300:
                page = self.api.get_sync(nxt)
                items += page.get("items") or []
                nxt = page.get("next")
            return [t for t in (sp.track_info(i, full) for i in items) if t]

        self.api.run(work, lambda tracks: self.play_tracks(tracks), lambda e: self.model.say(f"Spotify: {e}", 3))

    # --------------------------------------------------------------- actions
    def action(self, name: str):
        if not self.model.connected or self._demo:
            return
        m = self.model
        if self.connect_mode:
            if name in ("play","pause") and not m.playing:
                speaker, driver = self._play_driver()
                self.handoff.wake(speaker, driver, lambda: self._transport(name))
            else:
                self.handoff.wake_id += 1
                self._transport(name)
            return
        self._transport(name)

    def _transport(self, name):
        m = self.model
        if self.connect_mode:
            c = self.connect
            if name == "play":
                if m.playing:
                    c.seek(0)
                    m.set_position(0)
                else:
                    c.play()
                    self._optimistic("playing")
            elif name == "pause":
                c.toggle()
                self._optimistic("paused" if m.playing else "playing")
            elif name == "stop":
                c.pause()
                c.seek(0)
                self._optimistic("paused")
                m.set_position(0)
            elif name == "next":
                c.next()
            elif name == "prev":
                c.previous()
            elif name == "shuffle":
                c.shuffle(not m.shuffle)
                m.say(f"Shuffle {'off' if m.shuffle else 'on'}", 1.2)
            elif name == "repeat":
                nxt = {"off": "all", "all": "one", "one": "off"}.get(m.repeat, "off")
                c.repeat(nxt)
                m.say(f"Repeat {nxt}", 1.2)
            return
        params: dict = {}
        if name == "play":
            if m.playing:
                op, params = "seek.absolute", {"value": 0}
                m.set_position(0)
            else:
                op = "play"
        elif name == "pause":
            op = "toggle"
        elif name in ("stop", "next", "prev"):
            op = name
        elif name == "shuffle":
            op, params = "shuffle", {"name": "toggle"}
            m.say(f"Shuffle {'off' if m.shuffle else 'on'}", 1.2)
        elif name == "repeat":
            nxt = {"off": "all", "all": "one", "one": "off"}.get(m.repeat, "off")
            op, params = "repeat", {"name": nxt}
            m.say(f"Repeat {nxt}", 1.2)
        else:
            return
        self.engine.call(op, params, self.after_op, self.op_failed)

    def _optimistic(self, state: str) -> None:
        """Show the expected state right away; the next poll confirms it."""
        if not self.model.track:
            return
        pos = self.model.position()
        self.model.snapshot["state"] = state
        self.model.set_position(pos)
        if self.mpris:
            self.mpris.changed()

    def seek_to(self, seconds: float):
        if self._demo or not self.model.connected:
            return
        if self.connect_mode:
            self.model.set_position(seconds)
            self.connect.seek(seconds)
            return
        self.model.set_position(seconds)
        self.engine.call("seek.absolute", {"value": float(seconds)}, self.after_op, self.op_failed)

    def nudge_seek(self, delta: float):
        if not self.model.track:
            return
        pos = max(0.0, self.model.position() + delta)
        if self.model.duration:
            pos = min(pos, self.model.duration - 1)
        self.model.say(f"Seek {fmt_time(pos)} / {fmt_time(self.model.duration)}", 1.0)
        self.seek_to(pos)

    def set_volume(self, frac: float, final: bool):
        frac = max(0.0, min(1.0, frac))
        db = VOL_MIN_DB + frac * (VOL_MAX_DB - VOL_MIN_DB)
        if self.connect_mode:
            speaker, driver = control.target(self)
            if control.amplifier(self, speaker, driver):
                self.model.drag.pop("volume", None)
                self.model.say("Volume is on your amplifier", 1.5)
                return
            self.control.publish()
            if self.handoff.call and self.handoff.call[1] is not None:
                self.handoff.call = None
            if self._volume_settle:
                GLib.source_remove(self._volume_settle)
                self._volume_settle = 0
            if final and self._nudge_timer:
                GLib.source_remove(self._nudge_timer)
                self._nudge_timer = 0
            cap = speaker_pref(self.prefs, speaker.id, "volume_cap") if speaker else None
            limited = cap is not None and frac > cap / 100
            if limited:
                frac = cap / 100
            direct = driver is not None and "volume" in driver.caps and driver.state.reachable
            self.model.drag["volume"] = frac
            self.model.say(f"Volume {int(round(frac * 100))}%" + ("  (this speaker's limit)" if limited else ""), 1.2)
            now = time.monotonic()
            # At most four intermediate writes per second to a driver, two to Spotify.
            if final or now - self._volume_sent > (0.25 if direct else 0.5):
                self._volume_sent = now
                if direct:
                    driver.set_volume(int(round(frac * 100)))
                else:
                    self.connect.volume(int(round(frac * 100)))
            if final:
                self._volume_settle = GLib.timeout_add(1500, self._settle_volume)
            return
        self.model.drag["volume"] = frac
        self.model.say(f"Volume {int(round(frac * 100))}%  ({db:+.1f} dB)", 1.2)
        now = time.monotonic()
        if final or now - self._volume_sent > 0.07:
            self._volume_sent = now
            if self.model.connected and not self._demo:
                self.engine.call("volume", {"value": round(db, 2)}, self._volume_done if final else None, self.op_failed)
            elif final:
                self.model.drag.pop("volume", None)
                self.model.snapshot["volume"] = db

    def _settle_volume(self):
        self.control.publish()
        self._volume_settle = 0
        self.model.drag.pop("volume", None)
        return GLib.SOURCE_REMOVE

    def _volume_done(self, value):
        self.model.drag.pop("volume", None)
        self.after_op(value)

    def nudge_volume(self, delta: float):
        if not self.connect_mode:
            return self.set_volume(self.model.volume_frac + delta, final=True)
        self.set_volume(self.model.volume_frac + delta, final=False)
        if "volume" not in self.model.drag:
            return
        if self._nudge_timer:
            GLib.source_remove(self._nudge_timer)
        destination = self.handoff.destination()

        def settle():
            self._nudge_timer = 0
            if destination == self.handoff.destination() and "volume" in self.model.drag:
                self.set_volume(self.model.drag["volume"], final=True)
            return GLib.SOURCE_REMOVE

        self._nudge_timer = GLib.timeout_add(260, settle)

    # -------------------------------------------------------------------- EQ
    def eq_mode(self) -> str:
        """Where the EQ acts: local (PipeWire, this computer), engine (cliamp),
        speaker (a KEF/Sonos driver offers the speaker's own sound settings),
        remote (a speaker/phone does its own sound), none (nothing playing),
        plain (a Mac that does not let Omaamp hear Spotify: an old macOS, or no permission)."""
        if self._demo:
            return os.environ.get("OMAAMP_DEMO_EQ_MODE", "local")  # testing: render the remote strip
        if not self.connect_mode:
            return "plain" if host.MAC else "engine"
        device = (self.model.snapshot.get("device") or "").lower()
        deaf = host.MAC and (not self.has_sound or self.pweq.refused)
        if not device:
            return "plain" if deaf else "none"
        if device == host.name().lower():
            return "plain" if deaf else "local"
        _, driver = self._active_driver()
        if driver is not None and "dsp" in driver.caps and driver.state.reachable and driver.dsp_controls():
            return "speaker"  # only once the speaker's settings have been read"
        return "remote"

    def eq_state(self) -> dict:
        mode = self.eq_mode()
        if mode == "engine" and not self._demo:
            bands = self.model.eq_bands if self.prefs["eq_on"] else (self.prefs.get("eq_bands") or [0.0] * 10)
            preset = self.model.eq_preset
        else:
            bands = list(self._eq_anim_bands or self.prefs.get("eq_bands") or [0.0] * 10)
            preset = self.prefs.get("eq_preset") or "Custom"
        if mode == "local" and self._demo:
            target = "Studio monitors"
        elif mode == "local":
            target = self.pweq.target if self.pweq and self.pweq.target else ""
            names = {s.name: s.description for s in self._sink_cache}
            target = names.get(target, target)
        elif mode in ("remote", "speaker"):
            target = self.model.snapshot.get("device") or ""
        elif mode == "engine":
            target = "Omaamp engine"
        elif mode == "plain":
            target = "this Mac" if self.model.snapshot.get("device") else ""
        else:
            target = "nothing playing"
        preamp = self._eq_anim_preamp if self._eq_anim_bands else float(self.prefs.get("eq_preamp") or 0.0)
        bands = [float(b) for b in bands][:10]
        on = bool(self.prefs["eq_on"])
        headroom = dsp.headroom_db(bands, preamp) if on and self.prefs.get("eq_auto_headroom", True) else 0.0
        return {"mode": mode, "bands": bands, "preamp": preamp, "on": on, "preset": preset, "target": target,
                "headroom": headroom, "clip": time.monotonic() < self._clip_until,
                "dsp": self._speaker_dsp() if mode == "speaker" else []}

    def _eq_output(self, bands=None, preamp=None) -> tuple[list, float]:
        """The gains and preamp PipeWire should play: flat when off, the preamp lowered by
        the curve's headroom when auto headroom is on (the user's preamp pref is unchanged)."""
        if not self.prefs["eq_on"]:
            return [0.0] * 10, 0.0
        bands = list(bands if bands is not None else self.prefs.get("eq_bands") or [0.0] * 10)
        preamp = preamp if preamp is not None else float(self.prefs.get("eq_preamp") or 0.0)
        if self.prefs.get("eq_auto_headroom", True):
            preamp -= dsp.headroom_db(bands, preamp)
        return bands, preamp

    def signal_path(self) -> signalpath.SignalPath:
        """What plays and through what, for the main window's readout row."""
        st = self.eq_state()
        target = self.pweq.target if self.pweq else ""
        sink = next((s for s in self._sink_cache if s.name == target), None)
        path = signalpath.describe(st["mode"], st.get("target") or "", st["on"], sink.codec if sink else "",
                                   self._stream_spec)
        if st["mode"] == "local" and self.model.snapshot.get("soloist"):
            path.hops[0] = "Soloist"
        return path

    def _push_eq(self, bands=None, preamp=None) -> None:
        if not self.pweq:
            return
        self.pweq.set(*self._eq_output(bands, preamp))

    def set_eq_band(self, i: int, db: float, final: bool):
        m = self.model
        if self.connect_mode or self._demo:
            self._eq_anim_bands = None
            bands = list(self.prefs.get("eq_bands") or [0.0] * 10)
            bands[i] = float(db)
            self.prefs["eq_bands"] = bands
            self.prefs["eq_preset"] = "Custom"
            if not self.prefs["eq_on"]:
                self.prefs["eq_on"] = True
            m.say(f"EQ {EQ_FREQS[i]} Hz: {db:+.1f} dB", 1.2)
            now = time.monotonic()
            if final or now - self._last_eq_push > 0.03:
                self._last_eq_push = now
                self._push_eq()
            if final:
                self.prefs.save()
            return
        if not self.prefs["eq_on"]:
            self.prefs["eq_on"] = True
        m.drag[f"eq{i}"] = db
        if final:
            m.say(f"EQ {EQ_FREQS[i]} Hz: {db:+.1f} dB", 1.2)

        def done(value):
            if final:
                m.drag.pop(f"eq{i}", None)
            self.after_op(value)

        if self.model.connected and not self._demo:
            self.engine.call("eq", {"band": i, "value": float(db)}, done, self.op_failed)
        elif final:
            bands = list(m.snapshot.get("eq_bands") or [0.0] * 10)
            bands[i] = db
            m.snapshot["eq_bands"] = bands
            m.drag.pop(f"eq{i}", None)

    def set_preamp(self, db: float, final: bool):
        self.prefs["eq_preamp"] = float(db)
        self.model.say(f"Preamp {db:+.1f} dB", 1.2)
        if not self.connect_mode:
            if final:
                self.model.say("The preamp applies to Spotify Connect playback on this computer", 2.5)
            return
        now = time.monotonic()
        if final or now - self._last_eq_push > 0.03:
            self._last_eq_push = now
            self._push_eq()
        if final:
            self.prefs.save()

    def toggle_eq_on(self):
        on = not self.prefs["eq_on"]
        if self.connect_mode:
            self.prefs["eq_on"] = on
            self._push_eq()
            if on:
                self.window.kick_frames()
        elif on:
            self.prefs["eq_on"] = True
            self._apply_eq(self.prefs.get("eq_preset"), self.prefs.get("eq_bands"))
        else:
            self.prefs["eq_bands"] = list(self.model.eq_bands)
            self.prefs["eq_preset"] = self.model.eq_preset
            self.prefs["eq_on"] = False
            self.engine.call("eq", {"name": "Flat"}, self.after_op, self.op_failed)
        self.model.say(f"EQ {'on' if on else 'off'}", 1.0)
        self.prefs.save()

    def _animate_eq(self, target, preamp=None):
        cur = self.eq_state()
        self._eq_anim = {"from": list(cur["bands"]), "to": [float(v) for v in target],
                         "pfrom": cur["preamp"], "pto": cur["preamp"] if preamp is None else float(preamp),
                         "t0": time.monotonic(), "dur": 0.4}
        self.window.kick_frames()

    def _step_eq_anim(self, now: float) -> None:
        anim = self._eq_anim
        if not anim:
            return
        t = dsp.ease_out_cubic((now - anim["t0"]) / anim["dur"])
        self._eq_anim_bands = [a + (b - a) * t for a, b in zip(anim["from"], anim["to"])]
        self._eq_anim_preamp = anim["pfrom"] + (anim["pto"] - anim["pfrom"]) * t
        if now - self._last_eq_push > 0.035 or t >= 1:
            self._last_eq_push = now
            self._push_eq(self._eq_anim_bands, self._eq_anim_preamp)  # an audible sweep, on purpose
        if t >= 1:
            self.prefs["eq_bands"] = anim["to"]
            self.prefs["eq_preamp"] = anim["pto"]
            self._eq_anim = None
            self._eq_anim_bands = None
            self.prefs.save()

    def set_eq_preset(self, name: str):
        self.prefs["eq_on"] = True
        self.prefs["eq_preset"] = name
        self.model.say(f"EQ preset: {name}", 1.5)
        if self.connect_mode:
            self._animate_eq(dsp.PRESETS.get(name, [0.0] * 10))
            return
        self.engine.call("eq", {"name": name}, self.after_op, self.op_failed)

    def reset_eq(self):
        if self.connect_mode:
            self.prefs["eq_preset"] = "Flat"
            self._animate_eq([0.0] * 10, 0.0)
        else:
            self.set_eq_preset("Flat")
        self.model.say("EQ reset to flat", 1.2)

    def _manage_local_audio(self, snap: dict) -> None:
        """Keep the PipeWire EQ and the analyzer in step with local playback."""
        now = time.monotonic()
        mode = self.eq_mode()
        local = mode == "local" or (mode == "plain" and self.has_sound and self.connect_mode
                                    and bool(self.model.snapshot.get("device")))  # refused: keep trying
        visible = bool(self.window and self.window.get_mapped())
        if local and not self._audio_busy and now - self._local_checked > 2.5:
            self._local_checked = now
            self._audio_busy = True
            requested = self.prefs.get("local_sink") or ""
            solo = bool(snap.get("soloist"))
            gains = self._eq_output()

            def inspect_audio():
                sinks = [s for s in outputs.sinks() if not s.name.startswith("omaamp_")]
                spec = self.pweq.spec if host.MAC else outputs.spotify_stream_spec(solo)
                return sinks, spec, pweq.destination(sinks, requested, outputs.default_sink())

            def current():
                return (not self._finishing and (self.prefs.get("local_sink") or "") == requested
                        and bool(self.model.snapshot.get("soloist")) == solo
                        and (self.model.snapshot.get("device") or "").lower() == host.name().lower())

            def complete(_):
                self._audio_busy = False

            def inspected(result):
                if not current():
                    return complete(None)
                sinks, self._stream_spec, target = result
                self._accept_sinks(sinks)  # may pause or choose a newly connected output
                if not target or not current():
                    return complete(None)

                def route():
                    if not current():
                        return
                    if self.pweq.running():
                        if self.pweq.target != target and current():
                            self.pweq.set_target(target)
                    elif not self.pweq.ensure(*gains, target):
                        return
                    if not solo and current():
                        self.pweq.route_spotify()

                self.api.run(route, complete, complete)

            self.api.run(inspect_audio, inspected, complete)
        want_analyzer = local and visible and snap.get("state") == "playing"
        if want_analyzer:
            self.analyzer.start(pweq.INPUT)
        elif self.analyzer.running:
            self.analyzer.stop()

    def _refresh_sinks(self):
        if not self._finishing:
            self.api.run(lambda: [s for s in outputs.sinks() if not s.name.startswith("omaamp_")],
                         self._accept_sinks)
        return GLib.SOURCE_REMOVE

    def _wait_for_sink(self):
        """Discovery can finish after the popover closes, even while playback is remote."""
        selection = self.connect._selection
        deadline = time.monotonic() + 30

        def check():
            if self._finishing or not self.connect or self.connect._selection != selection:
                return GLib.SOURCE_REMOVE
            if not (self._pending_airplay or self._pending_bt_play):
                return GLib.SOURCE_REMOVE
            if time.monotonic() >= deadline:
                self._pending_airplay = self._pending_bt_play = ""
                self.model.say("Output unavailable. Choose a speaker to try again.", 4)
                return GLib.SOURCE_REMOVE
            self.api.run(lambda: [s for s in outputs.sinks() if not s.name.startswith("omaamp_")],
                         self._accept_sinks)
            return GLib.SOURCE_CONTINUE

        GLib.timeout_add(1500, check)

    def _accept_sinks(self, sinks):
        before = self._sink_cache
        self._sink_cache = sinks
        if self._finishing:
            return sinks
        if self._pending_airplay or self._pending_bt_play or (
                self._sinks_known and {s.name for s in before} != {s.name for s in self._sink_cache}):
            self._sinks_changed(before, self._sink_cache)
        self._sinks_known = True
        if self.speakers:
            self.speakers.registry.update_sinks(self._sink_cache)
        return self._sink_cache

    def _sinks_changed(self, before, after) -> None:
        """An output came or went: pause if our Bluetooth speaker dropped; follow the preferred one."""
        local_sink = self.pweq.target or self.prefs.get("local_sink") or ""
        if drop_should_pause(before, after, local_sink, self.model.playing and self.eq_mode() == "local"):
            self.action("pause")
            self.model.say("Bluetooth speaker disconnected — paused", 4)
            return
        if self._pending_bt_play:
            sink = next((s for s in after if sink_address(s.name) == self._pending_bt_play), None)
            if sink is not None:
                self._pending_bt_play = ""
                self.choose_sink(sink)
                return
        if self._pending_airplay:
            sink = self._airplay_sink(self._pending_airplay, after)
            if sink is not None:
                self._pending_airplay = ""
                if self.connect and self.connect.local_device() is None:
                    self.use_local()
                self.choose_sink(sink)
                return
        if self._pending_airplay or self._pending_bt_play:
            return
        sink = follow_sink(before, after, self.prefs)
        if sink is not None:
            self.choose_sink(sink)

    # ----------------------------------------------------------------- menus
    def show_preset_menu(self, widget, x, y):
        state = self.eq_state()
        current = state["preset"] if state["on"] else ""
        entries = menu_items.choices("preset", [(n, n) for n in EQ_PRESETS], current, self.set_eq_preset)
        popup_menu(widget, x, y, entries)

    def show_app_menu(self, widget, x, y):
        popup_menu(widget, x, y, menu_items.application(self, lambda: self.show_output_menu(widget, x, y)))

    def _toggle_pref(self, key: str):
        self.prefs[key] = not self.prefs.get(key, True)
        self.prefs.save()
        label = {"call_autopause": "Pause during calls", "call_autoresume": "Resume after calls",
                 "eq_auto_headroom": "Auto headroom"}.get(key, key)
        self.model.say(f"{label}: {'on' if self.prefs[key] else 'off'}", 1.5)
        if key == "eq_auto_headroom":
            self._push_eq()

    def _set_repeat(self, mode):
        if self.connect_mode:
            self.connect.repeat(mode)
            return
        self.engine.call("repeat", {"name": mode}, self.after_op, self.op_failed)

    # ---------------------------------------------------------------- output
    def show_output_menu(self, widget, x, y):
        if not self.connect_mode:
            self.model.say("Output choice needs Spotify connected (menu > Spotify account)", 3)
            return
        if self.output_panel is None:
            self.output_panel = OutputPanel(self)
        self.output_panel.popup(widget, x, y)
        self.refresh_outputs()

    def refresh_outputs(self):
        """Re-read Spotify's device list; the open panel updates when it arrives."""
        if self.connect:
            self.connect.list_devices(lambda devs: (self._feed_connect(devs), self.output_panel and self.output_panel.refresh()),
                                      lambda e: None)

    def current_local_sink(self) -> str:
        """The PipeWire sink this computer plays on, when Spotify plays here; else ""."""
        if not self.has_sound or (self.model.snapshot.get("device") or "").lower() != host.name().lower():
            return ""
        return (self.pweq.target if self.pweq.running() else "") or outputs.spotify_sink() \
            or self.prefs.get("local_sink") or outputs.default_sink()

    def _speaker(self, speaker_id: str):
        return next((s for s in (self.speakers.speakers if self.speakers else []) if s.id == speaker_id), None)

    def play_on_speaker(self, speaker_id: str, route: str = ""):
        """Move playback to a speaker: over Spotify Connect, or through this computer to its sink."""
        sp = self._speaker(speaker_id)
        if sp is None or not self.connect:
            return False
        if not route:
            route = next((r for r in ("connect", "airplay", "bluetooth", "local")
                          if r in sp.routes and not (r == "airplay" and
                          speaker_pref(self.prefs, sp.id, "airplay_ok") is False)), "")
        if route not in sp.routes or (sp.ambiguous and not (route == "connect" and sp.connect_id)):
            self.model.say("No unambiguous route to this speaker", 3)
            return False
        self._pending_airplay = self._pending_bt_play = ""
        self.connect._selection += 1
        self.handoff.wake_id += 1
        if route == "connect":
            if sp.kind == "computer" and sp.name.casefold() == host.name().casefold():
                self.use_local()
                return True
            dev = next((d for d in self.connect.devices if sp.connect_id and d.get("id") == sp.connect_id
                        and not d.get("is_restricted")), None)
            if not dev:
                self.model.say("Speaker unavailable. Refreshing devices…", 3)
                self.refresh_outputs()
                return False
            if self.model.playing:
                self.handoff.wake(sp, self.speakers.driver(sp.id), lambda: self.choose_device(dev))
            else:
                self.choose_device(dev)
        elif route == "local":
            sink = next((s for s in self._sink_cache if s.name == sp.routes.get("local")), None)
            if not sink:
                return False
            self.choose_sink(sink)
        elif route == "airplay":
            if speaker_pref(self.prefs, sp.id, "airplay_ok") is False:
                return False
            self._play_airplay(sp)
        elif route == "bluetooth":
            self.bt_play_here(sp.routes.get("bluetooth") or "")
        return True

    def _airplay_sink(self, name: str, sinks):
        return next((s for s in sinks if s.kind == "airplay" and s.description.casefold() == name.casefold()), None)

    def _play_airplay(self, sp) -> None:
        """Play this computer's Spotify app to the speaker over AirPlay (PipeWire's raop sink)."""
        sink = self._airplay_sink(sp.name, self._sink_cache)
        if sink is not None:
            self._pending_airplay = ""
            if self.connect.local_device() is None:
                self.use_local()  # the music has to play on this computer first
            self.choose_sink(sink)
            return
        self._pending_airplay = sp.name
        self.model.say(f"Waiting for {sp.name} over AirPlay…", 4)
        self.api.run(lambda: outputs.airplay_enabled() or outputs.set_airplay(True), lambda _: None)
        self._wait_for_sink()

    def set_speaker_volume(self, speaker_id: str, pct: int, final: bool):
        """A card's volume slider: the active speaker goes through set_volume, others straight to their driver."""
        speaker, _ = control.target(self)
        if speaker is not None and speaker.id == speaker_id:
            self.set_volume(pct / 100, final)
            return
        d = self.speakers.driver(speaker_id) if self.speakers else None
        if d is None or "volume" not in d.caps:
            return
        cap = speaker_pref(self.prefs, speaker_id, "volume_cap")
        pct = min(pct, cap) if cap is not None else pct
        now = time.monotonic()
        if final or now - self._speaker_volume_sent.get(speaker_id, 0.0) > 0.25:
            self._speaker_volume_sent[speaker_id] = now
            d.set_volume(pct)

    def speaker_action(self, speaker_id: str, action: str, value=None):
        d = self.speakers.driver(speaker_id) if self.speakers else None
        if d is None:
            return
        try:
            if action in ("play", "pause", "next", "previous"):
                getattr(d, action)()
            elif action == "line_in":
                d.set_source("line_in")
                self.speakers.pending(speaker_id, "source", "line_in")
            elif action == "source":
                d.set_source(value)
                self.speakers.pending(speaker_id, "source", value)
            elif action == "power":
                d.set_power(bool(value))
                self.speakers.pending(speaker_id, "power", bool(value))
        except (NotImplementedError, AttributeError):
            self.model.say("This speaker does not offer that", 2)

    def set_speaker_pref(self, speaker_id: str, key: str, value):
        self.control.publish()
        set_speaker_pref(self.prefs, speaker_id, key, value)
        self.prefs.save()
        if key == "volume_cap":
            self.model.say(f"Volume limit {value}%" if value is not None else "Volume limit removed", 2)
        elif key == "eq_preset":
            self.model.say(f"EQ preset for this speaker: {value}" if value else "EQ preset forgotten", 2)
        if self.output_panel:
            self.output_panel.refresh()

    # ------------------------------------------------------------- bluetooth
    def _bluez(self):
        return getattr(self.speakers.registry, "bluez", None) if self.speakers else None

    # --------------------------------------------------------------- updates
    def _watch_updates(self) -> None:
        """This version works (its window is there); from now on look for a newer one once a day."""
        def good():
            update.started()
            return GLib.SOURCE_REMOVE

        def look():
            if self._finishing:
                return GLib.SOURCE_REMOVE
            if self.prefs.get("auto_update", True) and update.due():
                self.look_for_update(quiet=True)
            return GLib.SOURCE_CONTINUE

        GLib.timeout_add_seconds(8, good)
        GLib.timeout_add_seconds(90, lambda: (look(), GLib.SOURCE_REMOVE)[1])
        GLib.timeout_add_seconds(3600, look)

    def look_for_update(self, quiet: bool = False) -> None:
        """Fetch, check and put a newer version in place; it is used the next time Omaamp opens."""
        if self.update_note in ("looking…", "downloading…"):
            return
        place = update.here()

        def work():
            state = update.State()
            state["checked"] = time.time()
            state.save()
            release = update.newer()
            if release is None or update.State().get("ready") == release.version:
                return release, release is not None
            if place is not None:
                GLib.idle_add(lambda: setattr(self, "update_note", "downloading…") and False)
                update.install(release, place)
            return release, place is not None

        def done(result):
            release, ready = result
            self.update_note, self.update_url = "", ""
            if release is None:
                if not quiet:
                    self.model.say(f"Omaamp {__version__} is the newest", 3)
            elif ready:
                self.update_note = f"{release.version} is ready: used the next time Omaamp opens"
                self.model.say(f"Omaamp {self.update_note}", 6)
            else:
                self.update_note, self.update_url = f"{release.version} is out", update.RELEASES
                self.model.say(f"Omaamp {self.update_note}", 5)

        def failed(exc):
            self.update_note = ""
            if not quiet:
                self.model.say(f"No update: {exc}", 6)
            else:
                print(f"omaamp: update: {exc}", file=sys.stderr)

        self.update_note = "looking…"
        self.api.run(work, done, failed)

    def bt_devices(self) -> list:
        bz = self._bluez()
        return list(bz.devices) if bz is not None else []

    def bt_cards(self) -> dict:
        if host.MAC:
            return {}  # macOS picks the codec
        return outputs.bt_cards()

    def bt_play_here(self, address: str):
        """Connect a Bluetooth speaker and play this computer's music on it once its output appears."""
        bz = self._bluez()
        if bz is None or not address:
            return
        dev = next((d for d in bz.devices if d.address.upper() == address.upper()), None)
        self._pending_bt_play = address.upper()
        self._wait_for_sink()
        if dev is not None and dev.connected:
            sink = next((s for s in self._sink_cache if sink_address(s.name) == self._pending_bt_play), None)
            if sink is not None:
                self._pending_bt_play = ""
                self.choose_sink(sink)
            return
        self.model.say("Connecting over Bluetooth…", 3)
        bz.connect(address, fail=lambda msg: self.model.say(f"Bluetooth: {msg}", 4))

    def bt_action(self, address: str, what: str):
        bz = self._bluez()
        if bz is None:
            self.model.say("Bluetooth is not available", 3)
            return
        report = lambda msg: self.model.say(f"Bluetooth: {msg}", 4)  # noqa: E731
        if what == "connect":
            bz.connect(address, fail=report)
        elif what == "disconnect":
            bz.disconnect(address, fail=report)
        elif what == "pair":
            self.model.say("Pair it in Bluetooth settings; it appears here then" if host.MAC else
                           "Pairing… accept on the speaker if it asks", 4)
            bz.pair(address, done=lambda: self.model.say("Paired", 2), fail=report)
        elif what == "scan":
            self.model.say("Looking for the Bluetooth speakers this Mac knows" if host.MAC else
                           "Looking for Bluetooth speakers for 20 s (put yours in pairing mode)", 4)
            bz.scan(20)

    def set_bt_codec(self, card: str, codec: str):
        ok = set_codec(card, codec)
        self.model.say(f"Bluetooth codec: {codec.upper()}" if ok else "Could not change the codec", 2)

    def set_bt_pref(self, key: str, value):
        self.prefs[key] = value
        self.prefs.save()
        if self.output_panel:
            self.output_panel.refresh()

    def pair_bluetooth(self):
        host.spawn("omarchy-shell", "shell", "toggle", "omarchy.bluetooth")

    def airplay_on(self) -> bool:
        if host.MAC:
            return False
        return outputs.airplay_supported() and outputs.airplay_enabled()

    def toggle_airplay(self):
        if host.MAC:
            self.model.say("Pick the AirPlay speaker in Sound settings; it appears here then", 6)
            host.open_url("x-apple.systempreferences:com.apple.Sound-Settings.extension")
            return
        if not outputs.airplay_supported():
            self.model.say("AirPlay speakers need pipewire-zeroconf: omarchy pkg add pipewire-zeroconf", 4)
            return
        self._toggle_airplay(not outputs.airplay_enabled())

    def choose_device(self, device: dict):
        if not device.get("id") or device.get("is_restricted"):
            self.model.say("Spotify cannot control this device", 3)
            return
        self._pending_airplay = self._pending_bt_play = ""
        self.connect.lost_local = False
        self.prefs["connect_device"] = device.get("id", "")
        self.prefs.save()
        if not self.model.track and not self.model.playing:
            self.connect.preferred = device["id"]
            self.connect._selection += 1
            self.model.say(f"Selected {device.get('name')}", 2.5)
            return
        self.connect.transfer(device["id"])
        self.model.say(f"Switching to {device.get('name')}…", 2.5)

    def use_local(self):
        self.connect.preferred = ""
        self.model.say("Connecting to this computer…", 4)

        def ready(dev):
            self.choose_device(dev)

        self.connect.ensure_local(ready)

    def choose_sink(self, sink):
        self.control.publish()
        self.prefs["local_sink"] = sink.name
        self.prefs.save()
        selection = self.connect._selection

        def current():
            return (not self._finishing and self.connect and selection == self.connect._selection
                    and self.prefs["local_sink"] == sink.name)

        def move():
            running = self.pweq.running()
            if not current():
                return False
            return self.pweq.set_target(sink.name) if running else outputs.move_spotify(sink.name)

        def ready(moved):
            if not current():
                return
            local = self.connect.local_device()
            if local and self.model.snapshot.get("device_id") != local.get("id"):
                self.choose_device(local)
            elif not local and sink.kind != "airplay":
                self.use_local()
            self.control.publish()
            self.model.say(f"This computer plays on {sink.description}" + ("" if moved else " (from the next track)"), 3)
            preset = preset_for_sink(self.speakers.speakers if self.speakers else [], sink.name, self.prefs)
            if preset:
                self.set_eq_preset(preset)

        self.api.run(move, ready, lambda e: self.model.say("Could not switch output", 3))

    def _toggle_airplay(self, on: bool):
        ok = outputs.set_airplay(on)
        self.model.say(("Looking for AirPlay speakers; reopen Output in a few seconds" if on else "AirPlay discovery off")
                       if ok else "Could not change AirPlay discovery", 3)

    # ------------------------------------------------------- spotify sign-in
    def start_sign_in(self, client_id: str):
        if self.flow is not None or self._demo:
            return
        pl = self.window.pl
        pl.set_signing_in(True)
        pl.set_setup_status("Starting…")
        self.engine.autostart = False
        self.model.engine_note = "signing in to Spotify"

        def status(text, kind="info"):
            pl.set_setup_status(text, kind)
            self.model.say(text, 4)

        def finish(ok, message):
            self.flow = None
            pl.set_signing_in(False)
            self.engine.autostart = self.uses_engine
            self.engine.hold_autostart(0)
            if self.uses_engine and not eng.socket_alive() and not eng.cliamp_running():
                try:
                    eng.start_engine()
                except (OSError, FileNotFoundError):
                    pass
            if ok:
                self.set_needs_auth(False)
                pl.set_setup_status("Connected. Your library is loading.", "ok")
                self.model.engine_note = ""
                self.model.say("Spotify connected" if host.spotify_installed() else
                               f"Connected. To play on this computer too: {host.missing_spotify()}", 5)
                pl.show_setup(False)
                pl._covers = {}
                pl._cache.clear()
                pl.show_tab("library")
                self.window.song.refresh(force=True)
                if self.connect_mode:
                    self._start_connect()
                GLib.timeout_add(300, lambda: (focus_window(), GLib.SOURCE_REMOVE)[1])
            else:
                pl.set_setup_status(message, "error")
                self.model.say(f"Sign-in: {message}", 5)

        self.flow = SignInFlow(self, client_id, status, finish, with_engine=self.uses_engine)
        self.flow.start()

    def cancel_sign_in(self):
        if self.flow:
            self.flow.cancel()

    def disconnect_spotify(self):
        self.queue.reset()
        self.api.disconnect()
        self.library.forget()
        self.window.pl._sync_chrome()
        self.window.song.refresh(force=True)
        self.model.say("Omaamp is disconnected from Spotify", 3)
        if not self.uses_engine:
            self.open_setup()

    def restart_engine(self):
        if eng.engine_unit_installed():
            host.spawn("systemctl", "--user", "restart", eng.ENGINE_UNIT)
            self.model.say("Restarting the cliamp engine", 2)
        else:
            self.model.say("No omaamp-engine.service installed (install the omaamp package, or run omaamp setup)", 3)

    # ------------------------------------------------------------- lifecycle
    def close_clicked(self, stop_engine: bool):
        if stop_engine:
            self.quit_all()
            return
        if self.connect_mode and self.model.playing:
            self.minimize()  # keep the bar widget, media keys and call guard in control
            return
        self._finish(stop_engine=not self.model.playing)

    def quit_all(self):
        if self._quitting:
            return
        self._quitting = True
        if self.handoff.standby(quitting=True):
            GLib.timeout_add(450, lambda: (self._quit_after_standby(), GLib.SOURCE_REMOVE)[1])
        else:
            self._quit_after_standby()

    def _quit_after_standby(self):
        if self.connect_mode and self.model.playing:
            device = self.connect.snapshot.get("device_id")
            if self.connect.soloist_active:
                self.connect.pause()
                GLib.timeout_add(650, self._check_pause, device)
            else:
                self._check_pause(device, local=False)
            return
        self._finish(stop_engine=True)

    def _check_pause(self, device, local=True):
        def finish(_):
            self._finish(stop_engine=True)

        current = self.connect.snapshot
        if current.get("state") != "playing" or current.get("device_id") != device or (local and not device):
            finish(None)
        else:
            params = {"device_id": device} if device else None
            self.api.run(lambda: self.api.request_sync("PUT", "/me/player/pause", params), finish, finish)
        return GLib.SOURCE_REMOVE

    def minimize(self):
        """Hide to the bar: unmap the window, keep Omaamp (and the music) going.

        The process stays alive, so its MPRIS player keeps the bar widget, the
        media keys and the call guard working. A click on the bar widget,
        Super+Shift+M, or `omaamp` brings the window back as a tile.
        """
        self.prefs.save()
        if host.MAC and self.window:  # the Dock keeps it, there is no bar widget to bring it back
            self.window.minimize()
        elif self.window:
            self.window.set_visible(False)
        self._on_screen = (time.monotonic(), False)

    def restore(self):
        if not self.window:
            return
        self.window.set_visible(True)
        if host.MAC:
            self.window.unminimize()
        self.window.present()
        self._on_screen = (time.monotonic(), True)
        if self.connect:
            self.connect.refresh()
        self._sync_art()

    def _sync_art(self) -> None:
        """Bring Now Playing up to date if it is on screen (a no-op for an unchanged track).

        Refreshing only on a track change seen while mapped lost changes made while the
        window was minimized; the panel also refreshes itself when it is mapped."""
        if self.window is not None and self.window.song.get_mapped():
            self.window.song.refresh()

    def _on_close_request(self, _window):
        self.close_clicked(stop_engine=False)
        return True

    def _finish(self, stop_engine: bool):
        if self._finishing:
            return
        self._finishing = True
        self.prefs.save()
        if self.flow:
            self.flow.cancel()
        self.library.stop()
        self.window.scene.stop()
        self.analyzer.stop()
        self.room.stop()
        # Quit pauses the music, so the EQ goes too; a plain close while music
        # plays here keeps it, so the sound does not jump to another output.
        if not self._demo and self.pweq.running() and (host.MAC or stop_engine or not (self.eq_mode() == "local" and self.model.playing)):
            self.pweq.stop()  # the Spotify stream falls back to the default output
        if self.connect:
            self.connect.stop()
        if self.speakers:
            self.speakers.stop()
        if self.mpris:
            self.mpris.stop()
            if not host.MAC and not eng.engine_unit_active():
                host.spawn("systemctl", "--user", "stop", "omaamp-callguard.service")
        if self.engine:
            self.engine.autostart = False
            if stop_engine and not self._demo:
                eng.stop_engine()
            self.engine.shutdown()
        self.api.shutdown()
        self.quit()

    # ------------------------------------------------------------------ keys
    def on_key(self, _ctrl, keyval, _code, state):
        focus = self.window.get_focus()
        in_text = isinstance(focus, (Gtk.Text, Gtk.Editable)) or (
            focus is not None and focus.get_ancestor(Gtk.Entry) is not None
        ) or (focus is not None and focus.get_ancestor(Gtk.SearchEntry) is not None)
        name = (Gdk.keyval_name(keyval) or "").lower()
        ctrl = bool(state & (Gdk.ModifierType.CONTROL_MASK | (Gdk.ModifierType.META_MASK if host.MAC else 0)))
        alt = bool(state & Gdk.ModifierType.ALT_MASK)
        if focus is not None and focus.get_ancestor(Gtk.Popover):
            return False
        w, pl = self.window, self.window.pl
        w.woke()
        if name in ("f10", "menu") and not in_text:
            self.show_app_menu(w.tiles, 12, 12)
            return True
        if ctrl and name == "q":
            self.quit_all()
            return True
        if ctrl and name == "w" and host.MAC:
            self.close_clicked(stop_engine=False)
            return True
        if ctrl and name == "f":
            self.open_search()
            return True
        if alt and name in ("1", "2", "3"):
            self.set_layout_preset(LAYOUTS[int(name) - 1])
            return True
        if name == "escape":
            return self._escape(in_text)
        if in_text:
            return pl.search_key(name) if pl.searching() else False
        if ctrl or alt:
            return False
        if name in ("tab", "iso_left_tab"):  # the kinds of result, also from the list; else GTK moves the focus
            return pl.search_key(name)
        char = chr(Gdk.keyval_to_unicode(keyval) or 0)
        action = self._keys().get(char if char in "/?[]-+=1234" and char != "\0" else name)
        if action is None:
            return False
        action()
        return True

    def _escape(self, in_text: bool) -> bool:
        w, pl = self.window, self.window.pl
        if w.show_keys:
            w.toggle_keys(False)
        elif in_text or pl.searching():
            pl.end_search()
        elif self.layout_preset() == "full":
            self.toggle_focus()
        elif not pl.go_back():
            return False
        return True

    def _keys(self) -> dict:
        """One key, one action, whenever no text field has the focus."""
        pl, act = self.window.pl, self.action
        keys = {
            "space": lambda: act("pause"), "n": lambda: act("next"), "p": lambda: act("prev"),
            "x": lambda: act("play"), "s": lambda: act("shuffle"), "r": lambda: act("repeat"),
            "left": lambda: self.nudge_seek(-5), "right": lambda: self.nudge_seek(5),
            "[": lambda: self.nudge_volume(-0.04), "]": lambda: self.nudge_volume(0.04),
            "/": self.open_search, "?": self.window.toggle_keys,
            "j": lambda: pl.move(1), "k": lambda: pl.move(-1), "down": lambda: pl.move(1), "up": lambda: pl.move(-1),
            "return": pl.activate_selected, "kp_enter": pl.activate_selected, "q": pl.queue_selected,
            "delete": pl.remove_selected, "backspace": pl.go_back, "l": pl.scroll_to_current_now,
            "g": pl.toggle_grid, "v": self.cycle_vis, "z": self.toggle_chill, "b": self.toggle_concert, "c": self.cycle_colors, "a": self.toggle_auto,
            "-": lambda: self.set_bling(self.prefs["bling"] - 0.1), "+": lambda: self.set_bling(self.prefs["bling"] + 0.1),
            "=": lambda: self.set_bling(self.prefs["bling"] + 0.1),
            "e": self.toggle_eq, "f": self.toggle_focus, "m": self.toggle_mini,
            "o": self.window.now.show_output,
        }
        keys.update({str(i + 1): lambda t=t: self.show_tab(t) for i, (t, _l) in enumerate(pl.TABS)})
        return keys

    # ------------------------------------------------------------------ tick
    def _tick(self):
        if self.window is None:
            return GLib.SOURCE_REMOVE
        now = time.monotonic()
        m = self.model
        self.engine.set_spectrum_active(m.playing and self.window.get_mapped())
        self._step_eq_anim(now)
        self._sync_room(now)
        self._sync_album_colors()
        if (m.playing or self.feed.active) and not self.window.running:
            self.window.kick_frames()
        if m.connected and m.playing and now - self._last_state_poll > 2.0 and not self._demo and not self.connect_mode:
            self._last_state_poll = now
            self.engine.state(self._on_polled_state, lambda e: None)
        self.window.tick()
        return GLib.SOURCE_CONTINUE

    def _on_polled_state(self, snap):
        if snap.get("revision") == self.model.snapshot.get("revision"):
            self.model.apply(snap)
        else:
            self.on_snapshot(snap)

    # --------------------------------------------------------------- testing
    def _load_demo(self):
        from . import demo

        self.prefs.update(copy.deepcopy(DEFAULT_PREFS))
        self.images = demo.Images()
        demo.fill(self.library)
        self.prefs["layout"] = os.environ.get("OMAAMP_DEMO_LAYOUT", "tiles")
        if "OMAAMP_DEMO_DENSE" in os.environ:
            self.prefs["pl_dense"] = os.environ["OMAAMP_DEMO_DENSE"] == "1"
            self.window.pl.sync_density()
        self.analyzer = _DemoAnalyzer()
        self.prefs["eq_bands"] = [4.5, 3, 1, -1.5, -2, 0, 2, 4, 5, 5.5]
        demo_viz = os.environ.get("OMAAMP_VIZ", "")  # testing: mode[:colours]
        if demo_viz:
            mode, _, scheme = demo_viz.partition(":")
            self.prefs["viz_mode"] = mode
            if scheme:
                self.prefs["viz_colors"] = scheme
        self.prefs["eq_preamp"] = -2.0
        self.prefs["eq_preset"] = "Custom"
        self._stream_spec = "float32le 2ch 44100Hz"
        self.model.connected = True
        self.model.apply({
            "revision": 1, "playlist_revision": 1, "state": "playing", "device": "KEF",
            "track": {"title": "Midnight City Lights", "artist": "The Night Shift Ensemble", "album": "Neon Weather",
                      "year": 2024, "path": "spotify:track:demo", "duration_secs": 247,
                      "album_art_url": os.environ.get("OMAAMP_DEMO_ART", "demo:0")},
            "position": 83.0, "duration": 247, "seekable": True, "volume": -6.0, "index": 11, "total": 42,
            "shuffle": True, "repeat": "All", "eq_preset": "Custom", "eq_bands": [4, 3, 1, -1, -2, 0, 2, 4, 5, 5],
        })
        def fill():
            self.window.pl.demo_fill()
            self.window.song.refresh(force=True)
            if tab := os.environ.get("OMAAMP_DEMO_TAB"):
                self.window.pl.show_tab(tab)
            if query := os.environ.get("OMAAMP_DEMO_FIND"):
                self.window.pl.search.set_text(query)
            if self._open_setup:
                self.open_setup()
            return GLib.SOURCE_REMOVE

        GLib.idle_add(fill)

    def _write_snapshot(self):
        """Render the whole window offscreen (works on any GDK backend)."""
        w = self.window
        child = w.get_child()
        if not child.compute_bounds(w)[0] or child.get_width() <= 0:
            self._snapshot_tries = getattr(self, "_snapshot_tries", 0) + 1
            return GLib.SOURCE_CONTINUE if self._snapshot_tries < 40 else GLib.SOURCE_REMOVE
        from gi.repository import Gsk

        # Broadway may cap the outer window to its virtual monitor. Exercise the
        # requested child allocation and verify it before taking a demo snapshot.
        if self._demo and (size := os.environ.get("OMAAMP_TEST_SIZE")):
            width, height = map(int, size.lower().split("x"))
            child.allocate(width, height, -1, None)
            measured = (w.tiles.get_width(), w.tiles.get_height())
            if measured != (width, height):
                raise RuntimeError(f"Expected {size} layout, got {measured}")

        # offscreen backends barely tick the frame clock: draw the scene by hand
        for _ in range(int(os.environ.get("OMAAMP_SNAPSHOT_FRAMES", "150")) // 10):
            w.pump(10)
            w.tick()
            if self._demo and (size := os.environ.get("OMAAMP_TEST_SIZE")):
                child.allocate(*map(int, size.lower().split("x")), -1, None)
        w.immersed = self.layout_preset() == "full"
        child.queue_allocate()
        child.allocate(child.get_width(), child.get_height(), -1, None)
        w.pump(3)
        snap = Gtk.Snapshot()
        snap.scale(2, 2)
        child.do_snapshot(snap)
        node = snap.to_node()
        if node is None:
            self._snapshot_tries = getattr(self, "_snapshot_tries", 0) + 1
            if self._snapshot_tries < 40:
                return GLib.SOURCE_CONTINUE  # first frame not laid out yet
            print("omaamp: snapshot failed (no render node)", file=sys.stderr)
        else:
            renderer = Gsk.CairoRenderer()
            renderer.realize_for_display(w.get_display())
            texture = renderer.render_texture(node, None)
            renderer.unrealize()
            texture.save_to_png(self._snapshot_path)
            print(f"omaamp: wrote {self._snapshot_path} ({texture.get_width()}x{texture.get_height()})")
        self._finish(stop_engine=False)
        return GLib.SOURCE_REMOVE


class _DemoAnalyzer:
    """Synthetic, music-like spectrum for --demo renders (no audio)."""

    running = True

    def __init__(self):
        import math

        self._math = math
        self.freqs = dsp.log_freqs(160)
        self.spectrum = self.freqs * 0 - 90
        self.peaks = self.spectrum.copy()
        self.bars = [0.0] * 20
        self.bands = [0.0] * 10
        self.updated = 0.0

    def fresh(self):
        import numpy as np

        t = time.monotonic()
        if t - self.updated < 0.02:
            return True
        self.updated = t
        lf = np.log10(self.freqs)
        beat = max(0.0, self._math.sin(t * 2 * self._math.pi * 2.0)) ** 8
        base = -26 - 7 * np.abs(lf - 2.0) ** 1.6 - 4 * (lf - 2.0) + 6 * np.sin(lf * 5 + t * 1.3) + 4 * np.sin(lf * 11 - t * 2.1)
        base += 14 * beat * np.exp(-((lf - 1.9) ** 2) / 0.05)
        base[np.isnan(base)] = -90
        self.spectrum = np.maximum(base, self.spectrum - 2.0)
        self.peaks = np.maximum(self.peaks - 0.25, self.spectrum)
        self.bars = [float(min(1, max(0, (np.interp(np.log10(f), lf, self.spectrum) + 96) / 90)))
                     for f in np.geomspace(40, 16000, 20)]
        self.bands = [float(min(1, max(0, (np.interp(np.log10(f), lf, self.spectrum) + 80) / 70))) for f in dsp.FREQS]
        return True

    def start(self, target):
        pass

    def stop(self):
        pass


class _NullEngine:
    """Stand-in used by --demo so no request ever reaches a real cliamp."""

    connected = True
    autostart = False

    def call(self, *args, **kwargs):
        pass

    def state(self, *args, **kwargs):
        pass

    def start(self):
        pass

    def shutdown(self):
        pass

    def set_spectrum_active(self, active):
        pass

    def bands(self):
        return [], 0.0

    def hold_autostart(self, seconds):
        pass


def main(argv=None) -> int:
    argv = argv if argv is not None else sys.argv
    isolated = any(a == "--demo" or a.startswith("--snapshot") for a in argv[1:])
    app = OmaampApp(isolated=isolated)
    return app.run(argv)
