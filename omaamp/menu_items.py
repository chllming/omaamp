"""One menu tree shared by the player and its contextual popovers."""
from .menus import Item, Submenu
from .theme import THEME_CHOICES
from . import __version__, host, viz


def choices(group, pairs, current, setter):
    return [Item(label, lambda key=key: setter(key), key == current, group) for key, label in pairs]


def room_question(app):
    lines = ("The scene cannot hear this speaker,", "but a microphone can. It is on only",  # short: tiles are narrow
             "while Omaamp shows and music plays", "elsewhere. Nothing is saved or sent.")
    return [*(Item(line, lambda: None, enabled=False) for line in lines), None,
            Item("Listen with the microphone", lambda: app.set_room("on")),
            Item("No, keep it simulated", lambda: app.set_room("off"))]


def room(app):
    state = app.prefs.get("room")
    on = Item("React to the music in the room", lambda: app.set_room("off" if state == "on" else "on"), state == "on")
    pick = app.prefs.get("room_mic") or ""
    found = [(m.name, m.description) for m in app.mics]
    return [on, Submenu("Microphone", choices("mic", [("", "Automatic"), *found], pick, app.set_room_mic))]


def visualizer(app):
    now = app.viz_mode()

    def scenes(kin):
        return choices("viz", [(m, viz.MODE_LABELS[m]) for m in kin], now, app.set_viz_mode)

    here = viz.kind(now)
    others = [Submenu(name, scenes(viz.FAMILIES[k])) for k, name in
              (("party", "Party scenes"), ("concert", "Concerts"), ("chill", "Chill scenes")) if k != here]
    colors = [(k, viz.SCHEME_LABELS[k]) for k in viz.SCHEMES]
    return [Item("Chill", app.toggle_chill, app.chill, accel="z"), Item("Concert", app.toggle_concert, app.concert, accel="b"), None,
            *scenes(viz.FAMILIES[here]), *choices("viz", [("off", "Off")], now, app.set_viz_mode),
            *others, None,
            Submenu("Colours", choices("colors", colors, app.viz_colors(), app.set_viz_colors)),
            Submenu("Bling", choices("bling", [(0.0, "None"), (0.35, "Some"), (0.7, "Plenty"), (1.0, "All of it")],
                                     app.prefs["bling"], app.set_bling)),
            Submenu("Frames", choices("fps", [(60, "60 a second"), (30, "30 a second")], app.prefs["scene_fps"],
                                      app.set_scene_fps)),
            *([Submenu("Speakers elsewhere", room(app))] if app.has_sound else []),
            Item("Change scenes by itself", app.toggle_auto, app.prefs["scene_auto"], accel="a"),
            Item(app.scene_note(), app.retry_scene, enabled=app.window.scene.state == "failed")]


def application(app, show_output):
    p, m = app.prefs, app.model

    def pref(key):
        def set_value(value):
            p[key] = value
            if key == "local_player" and app.connect:
                app.connect.configure_local(p)
                app.refresh_outputs()
            if key == "call_action":
                p["call_autopause"] = value == "pause"
            p.save()
            app.window.redraw()
        return set_value

    presets = choices("layout", [("tiles", "Tiles"), ("full", "Full scene"), ("mini", "Mini")],
                      app.layout_preset(), app.set_layout_preset)
    for i, preset in enumerate(presets, 1):
        preset.accel = f"<Alt>{i}"
    view = [Submenu("Layout", presets), Item("Compact rows", app.toggle_dense, p["pl_dense"]),
            Item("Equalizer", app.toggle_eq, app.panel_visible("eq"), accel="e"),
            Item("List", app.toggle_pl, app.panel_visible("pl")),
            Item("Show remaining time", app.toggle_time_mode, p["time_remaining"]),
            Item("Keys…", lambda: app.window.toggle_keys(True), accel="question")]
    look = [Submenu("Theme", choices("theme", THEME_CHOICES, p["theme"], app.set_theme)),
            Submenu("Text size", choices("size", [(v, v.title()) for v in ("compact","reading","large")],
                                         p["text_size"], app.set_text_size)),
            Submenu("Scene", visualizer(app))]
    calls = choices("calls", [("pause", "Pause"), ("lower", "Lower volume"), ("off", "Do nothing")],
                    p["call_action"], pref("call_action"))
    calls += [Item("An output behind an amplifier pauses instead", lambda: None, enabled=False),
              Item("Resume after calls", lambda: app._toggle_pref("call_autoresume"), p["call_autoresume"])]
    standby = choices("idle", [(0, "Off"), (10, "10 minutes"), (20, "20 minutes"), (60, "1 hour")],
                      p["standby_after_min"], pref("standby_after_min"))
    handoff = [Item("Wake on play", lambda: pref("wake_on_play")(not p["wake_on_play"]), p["wake_on_play"]),
               Submenu("Standby after", standby),
               Item("Standby on quit", lambda: pref("standby_on_quit")(not p["standby_on_quit"]), p["standby_on_quit"])]
    repeat = choices("repeat", [("off", "Off"), ("all", "All"), ("one", "One")], m.repeat, app._set_repeat)
    playback = [Item("Shuffle", lambda: app.action("shuffle"), m.shuffle), Submenu("Repeat", repeat),
                *([Submenu("Calls", calls)] if app.has_sound else []), Submenu("Speaker hand-off", handoff)]
    local = choices("local", [("auto","Automatic"), ("soloist","Soloist"), ("desktop","Spotify app")],
                    p["local_player"], pref("local_player"))
    spotify = [Item("Account…" if app.api.connected else "Connect Spotify…", app.open_setup),
               Item("Disconnect", app.disconnect_spotify, enabled=app.api.connected)]
    if not host.MAC:
        spotify += [Submenu("Local player", local), Item("Restart cliamp engine", app.restart_engine)]
    eq = [] if not app.has_sound else [Submenu("Equalizer", [Item("Auto headroom", lambda: app._toggle_pref("eq_auto_headroom"),
                                                         p["eq_auto_headroom"])])]
    updates = [Item(app.update_note or "Look for a newer version", (lambda: host.open_url(app.update_url)) if app.update_url
                    else app.look_for_update, enabled=not app.update_note or bool(app.update_url)),
               Item("Update by itself", lambda: app._toggle_pref("auto_update"), p["auto_update"]),
               Item(f"This is {__version__}", lambda: None, enabled=False)]
    return [Submenu("View", view), Submenu("Look", look), Submenu("Playback", playback),
            *eq, Item("Speakers…", show_output, enabled=app.connect_mode), Submenu("Spotify", spotify), Submenu("Updates", updates),
            Item("Minimize" if host.MAC else "Minimize to the bar", app.minimize),
            Item("Quit and stop music", app.quit_all, accel="<Meta>q" if host.MAC else "<Control>q")]
