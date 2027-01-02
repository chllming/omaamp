"""Player state shared by all panels: engine snapshot plus local animation."""

from __future__ import annotations

import copy
import json
import time

EQ_FREQS = ["70", "180", "320", "600", "1K", "3K", "6K", "12K", "14K", "16K"]
EQ_PRESETS = [
    "Flat", "Rock", "Pop", "Jazz", "Classical", "Bass Boost", "Treble Boost", "Vocal",
    "Electronic", "Acoustic", "Hip-Hop", "R&B", "Loudness", "Late Night", "Podcast",
    "Small Speakers",
]
VOL_MIN_DB = -30.0
VOL_MAX_DB = 0.0

from . import host  # noqa: E402
from .paths import STATE_DIR  # noqa: E402
PREFS_PATH = STATE_DIR / "prefs.json"

DEFAULT_PREFS = {
    "eq_visible": True,
    "auto_update": True,
    "pl_visible": True,
    "layout": "tiles",  # tiles | full | mini
    "layout_back": "tiles",  # where leaving the full scene goes
    "pl_dense": False,
    "shelf": "playlists",  # the library shows playlists | albums | artists
    "sort": "recent",  # recent | name | size
    "grid": True,  # the library as covers
    "pins": [],
    "used": {},  # what was opened or played, and when
    "theme": "auto",
    "text_size": "reading",
    "time_remaining": False,
    "viz_mode": "bars",  # one of viz.MODES, or off
    "party_mode": "bars",  # the scene last used of each kind: where z and b go back to
    "concert_mode": "club",
    "chill_mode": "lights",
    "loud": "party",  # the kind that z returns to from a chill scene: party or concert
    "viz_colors": "theme",
    "bling": 0.7,
    "scene_auto": False,  # scenes change by themselves, on a beat
    "scene_fps": 60,
    "room": "ask",  # ask | on | off: a microphone moves the scene when another device plays
    "room_mic": "",  # a PipeWire source; empty picks one
    "tab": "library",
    "provider": "spotify",
    "eq_on": True,
    "eq_bands": [0.0] * 10,
    "eq_preset": "Flat",
    "volume_db": None,
    "engine_pid": None,
    "eq_preamp": 0.0,
    "eq_auto_headroom": True,  # lower the preamp by the curve's largest boost
    "backend": "connect",  # connect: Spotify Connect; engine: embedded cliamp
    "local_player": "auto",
    "connect_device": "",
    "connect_volume": None,
    "local_sink": "",
    "speakers": {},
    "bt_preferred": "",  # a Bluetooth speaker's address: reconnected at start
    "bt_follow": False,  # when bt_preferred connects, move this computer's music to it  # speaker id -> {"volume_cap": int, "eq_preset": str, "control_volume": bool}
    "wake_on_play": True,
    "standby_after_min": 0,
    "standby_on_quit": False,
    "call_action": "pause",
    "call_lower_pct": 30,
    "call_autopause": True,
    "call_autoresume": True,
    "call_ignore": None,  # None: callguard.DEFAULT_IGNORE
}


class Prefs(dict):
    readonly = False  # set for --demo/--snapshot runs

    def __init__(self):
        super().__init__(copy.deepcopy(DEFAULT_PREFS))
        try:
            data = json.loads(PREFS_PATH.read_text())
            if isinstance(data, dict):
                if "call_action" not in data:
                    self["call_action"] = "pause" if data.get("call_autopause", True) else "off"
                if "layout" not in data:  # written before 1.0: start in the new look, keep everything else
                    data = {k: v for k, v in data.items() if k not in ("theme", "viz_colors", "eq_visible", "pl_visible")}
                self.update({k: v for k, v in data.items() if k in DEFAULT_PREFS})
        except (OSError, ValueError):
            pass

    def save(self) -> None:
        if self.readonly:
            return
        try:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            tmp = PREFS_PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps(self, indent=2))
            tmp.replace(PREFS_PATH)
        except OSError:
            pass


def fmt_time(seconds: float | None) -> str:
    if seconds is None or seconds < 0:
        return "--:--"
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m:d}:{s:02d}"


class Model:
    def __init__(self, prefs: Prefs):
        self.prefs = prefs
        self.snapshot: dict = {}
        self.connected = False
        self.engine_note = "STARTING ENGINE"
        self._pos = 0.0
        self._pos_at = time.monotonic()
        self.flash_text = ""
        self.flash_until = 0.0
        self.drag: dict[str, float] = {}
        self.needs_auth = False

    # ------------------------------------------------------------- snapshot
    def apply(self, snap: dict) -> None:
        self.snapshot = snap
        self._pos = float(snap.get("position") or 0.0)
        self._pos_at = time.monotonic()

    @property
    def state(self) -> str:
        return self.snapshot.get("state") or "stopped"

    @property
    def playing(self) -> bool:
        return self.state == "playing"

    @property
    def paused(self) -> bool:
        return self.state == "paused"

    @property
    def track(self) -> dict:
        return self.snapshot.get("track") or {}

    @property
    def index(self) -> int:
        return int(self.snapshot.get("index") or 0)

    @property
    def total(self) -> int:
        return int(self.snapshot.get("total") or 0)

    @property
    def duration(self) -> float:
        d = self.snapshot.get("duration") or self.track.get("duration_secs") or 0
        return float(d)

    @property
    def speed(self) -> float:
        return float(self.snapshot.get("speed") or 1.0)

    def position(self) -> float:
        if not self.track:
            return 0.0
        pos = self._pos
        if self.playing:
            pos += (time.monotonic() - self._pos_at) * self.speed
        if self.duration > 0:
            pos = min(pos, self.duration)
        return max(0.0, pos)

    def set_position(self, pos: float) -> None:
        self._pos = pos
        self._pos_at = time.monotonic()

    @property
    def volume_db(self) -> float:
        return float(self.snapshot.get("volume") or 0.0)

    @property
    def is_connect(self) -> bool:
        return self.snapshot.get("mode") == "connect"

    @property
    def volume_frac(self) -> float:
        if "volume" in self.drag:
            return self.drag["volume"]
        if "volume_pct" in self.snapshot:
            return max(0.0, min(1.0, self.snapshot["volume_pct"] / 100.0))
        db = self.volume_db
        return max(0.0, min(1.0, (db - VOL_MIN_DB) / (VOL_MAX_DB - VOL_MIN_DB)))

    @property
    def shuffle(self) -> bool:
        return bool(self.snapshot.get("shuffle"))

    @property
    def repeat(self) -> str:
        return (self.snapshot.get("repeat") or "Off").lower()

    @property
    def mono(self) -> bool:
        return bool(self.snapshot.get("mono"))

    @property
    def eq_bands(self) -> list[float]:
        bands = list(self.snapshot.get("eq_bands") or [0.0] * 10)
        bands = (bands + [0.0] * 10)[:10]
        for key, value in self.drag.items():
            if key.startswith("eq"):
                bands[int(key[2:])] = value
        return bands

    @property
    def eq_preset(self) -> str:
        return self.snapshot.get("eq_preset") or "Custom"

    @property
    def is_spotify(self) -> bool:
        return str(self.track.get("path", "")).startswith("spotify:")

    # -------------------------------------------------------------- display
    def say(self, text: str, seconds: float = 1.6) -> None:
        self.flash_text = text
        self.flash_until = time.monotonic() + seconds

    def flash(self) -> str:
        if self.flash_text and time.monotonic() < self.flash_until:
            return self.flash_text
        return ""

    def source_line(self) -> str:
        track = self.track
        if not track:
            return ""
        album = track.get("album") or ""
        year = track.get("year")
        bits = [b for b in (album, str(year) if year else "") if b]
        return " · ".join(bits)
