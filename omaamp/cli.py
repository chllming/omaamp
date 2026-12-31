"""Omaamp controls without launching a GTK window."""
import json
import sys
from gi.repository import Gio, GLib

from .control import INTERFACE, PATH
from . import mpris

TRANSPORT = {"play": "Play", "pause": "Pause", "toggle": "PlayPause", "next": "Next", "prev": "Previous"}
VERBS = {"speaker", "vol", *TRANSPORT}


def call(method, arg=None):
    transport = method in TRANSPORT.values()
    path = mpris.PATH if transport else PATH
    interface = "org.mpris.MediaPlayer2.Player" if transport else INTERFACE
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    if method == "VolumeFor":
        params = GLib.Variant("(ss)", arg)
    else:
        params = None if arg is None else GLib.Variant("(b)" if isinstance(arg, bool) else "(s)", (arg,))
    return bus.call_sync(mpris.BUS_NAME, path, interface, method, params, None,
                         Gio.DBusCallFlags.NO_AUTO_START, 5000, None).unpack()


def main(argv, request=call):
    verb, *rest = argv
    try:
        if verb == "speaker" and not rest:
            for row in json.loads(request("Speakers")[0]):
                print("*" if row["active"] else " ", row["name"], f'({row["id"]})')
        elif verb == "speaker":
            print(request("PlayOn", " ".join(rest))[0])
        elif verb == "vol" and len(rest) == 3 and rest[1] == "--speaker":
            print(request("VolumeFor", (rest[0], rest[2]))[0])
        elif verb == "vol" and len(rest) <= 1:
            print(request("Volume", rest[0] if rest else "")[0])
        elif verb in TRANSPORT and not rest:
            request(TRANSPORT[verb])
        else:
            print("Usage: omaamp speaker [NAME] | vol [SPEC] | play | pause | toggle | next | prev", file=sys.stderr)
            return 2
    except GLib.Error as exc:
        remote = Gio.DBusError.get_remote_error(exc) or ""
        Gio.DBusError.strip_remote_error(exc)
        message = exc.message.removeprefix(f"GDBus.Error:{remote}: ")
        print(message if remote.startswith(INTERFACE) else "Omaamp isn't running", file=sys.stderr)
        return 1
    return 0
