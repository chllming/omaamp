#!/bin/bash
# Does the built app work, without opening a window: its libraries, its GPU, one drawn frame, a secure connection.
set -euo pipefail
res="$1/Contents/Resources"
export PYTHONHOME="$res/runtime" PYTHONPATH="$res/app" PYTHONDONTWRITEBYTECODE=1 OMAAMP_VENDOR="$res/vendor" \
  OMAAMP_SHARE="$res/share" OMAAMP_FONTS="$res/fonts" OMAAMP_PYTHON="$res/runtime/bin/python3.13" \
  GI_TYPELIB_PATH="$res/runtime/lib/girepository-1.0" GSETTINGS_SCHEMA_DIR="$res/runtime/share/glib-2.0/schemas" \
  XDG_DATA_DIRS="$res/runtime/share" SSL_CERT_FILE="$res/runtime/ssl/cacert.pem"
cd /
"$OMAAMP_PYTHON" -W ignore -P - <<'PY'
import socket, ssl, sys
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("PangoCairo", "1.0")
from omaamp import theme
mono = theme.bundled_mono()  # before GTK, as the app does
from omaamp.devices import libs
for name in ("pykefcontrol", "soco", "pygfx"):
    assert libs.load(name) is not None, libs.missing_reason(name)
import zeroconf, omaamp.app  # noqa: E401,F401 - everything the player imports
from gi.repository import PangoCairo
assert mono in [f.get_name() for f in PangoCairo.FontMap.get_default().list_families()], f"no {mono}"
from omaamp.images import GdkPixbuf
kinds = {f.get_name() for f in GdkPixbuf.Pixbuf.get_formats()}
assert {"png", "jpeg"} <= kinds, f"covers need png and jpeg: {kinds}"
with socket.create_connection(("api.spotify.com", 443), timeout=10) as s:
    ssl.create_default_context().wrap_socket(s, server_hostname="api.spotify.com").close()
import numpy as np
from omaamp import viz
from omaamp.scene.world import World, pick_adapter
gpu = pick_adapter()
world = World(320, 240, 1.0)
world.go(0, True)
world.frame_on(0, 0, 320, 240)
frame = world.draw(1.0, dict(levels=np.full(viz.N, 0.6, np.float32), history=viz.Feed().history, wave=np.zeros(512, np.float32), bass=0.5))
assert frame[..., :3].mean() > 3, "the scene is black"
print("ok", gpu, sys.version.split()[0])
PY
