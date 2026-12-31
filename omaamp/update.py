"""Omaamp keeps itself up to date from npm.

``omaamp-linux-x64`` and ``omaamp-darwin-arm64`` on npm each hold one signed archive. Once a day the newest is looked
up; a newer one is fetched in the background, checked, tried and put in place. It is used the next time Omaamp opens.
What plays now is never touched.

Checked, in this order: npm's own checksum, Omaamp's signature on the release note, that the note is for this kind of
computer and a newer version, the archive's checksum in it, and that the new version starts here (``--self-check``).
Any no leaves everything as it was. A version that does not get as far as a window three times in a row is taken back.

On Omarchy the versions stand side by side in ~/.local/share/omaamp/app, and "current" points at one. On a Mac it is
Omaamp.app itself, exchanged as Omaamp quits. A pacman copy belongs to pacman: it only says that there is a new one.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from . import __version__, ed25519, paths

KEY = base64.b64decode("dtf1xMzsaSOgEUifsA+nNe548R4aueTC6q4XFXNokag=")
REGISTRY = "https://registry.npmjs.org"
RELEASES = "https://github.com/chllming/omaamp/releases"
DAY = 24 * 3600
MAX_BYTES = 400 << 20
VERSION = re.compile(r"^\d+\.\d+\.\d+$")
TRIES = 3  # starts without a window before the version before it comes back


class UpdateError(Exception):
    """Why there is no update, in words for the user."""


@dataclass
class Release:
    version: str
    tarball: str
    integrity: str


def number(version: str) -> tuple:
    return tuple(map(int, version.split("."))) if VERSION.match(version or "") else (0,)


def package() -> str:
    """The npm package for this computer, "" when there is none."""
    kind = sys.platform, platform.machine()
    return {("linux", "x86_64"): "omaamp-linux-x64", ("darwin", "arm64"): "omaamp-darwin-arm64"}.get(kind, "")


def registry() -> str:
    """npm, or a stand-in on this computer for tests."""
    other = os.environ.get("OMAAMP_REGISTRY", "")
    return other.rstrip("/") if re.match(r"^http://127\.0\.0\.1:\d+/?$", other) else REGISTRY


def _open(url: str):
    if not url.startswith(registry() + "/"):
        raise UpdateError("npm named a download from somewhere else")
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": f"omaamp/{__version__}"}), timeout=30)


def latest(name: str = "") -> Release:
    try:
        with _open(f"{registry()}/{urllib.parse.quote(name or package())}/latest") as f:
            d = json.loads(f.read(1 << 20))
        found = Release(d["version"], d["dist"]["tarball"], d["dist"]["integrity"])
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError) as exc:
        raise UpdateError(f"npm could not be asked: {exc}") from exc
    if not VERSION.match(found.version):
        raise UpdateError("npm answered with something that is no version")
    return found


def newer(than: str = "") -> Release | None:
    """The newest release, when it is newer than the one here and has not failed here before."""
    found = latest()
    return found if number(found.version) > number(than or __version__) and found.version not in State().get("bad", []) else None


class State(dict):
    """What the updater remembers: checked, bad, trial, ready."""

    def __init__(self):
        super().__init__()
        self.path = paths.STATE_DIR / "update.json"
        try:
            self.update(json.loads(self.path.read_text()))
        except (OSError, ValueError, TypeError):
            pass

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self))
        tmp.replace(self.path)


# ------------------------------------------------------------- fetching and checking
def download(release: Release, into: Path, progress=lambda done: None) -> Path:
    """The npm package in ``into``, against npm's checksum."""
    algorithm, _, want = release.integrity.partition("-")
    if algorithm != "sha512":
        raise UpdateError("npm gave no checksum that can be trusted")
    digest, got, out = hashlib.sha512(), 0, into / "package.tgz"
    try:
        with _open(release.tarball) as f, out.open("wb") as to:
            while chunk := f.read(1 << 18):
                got += len(chunk)
                if got > MAX_BYTES:
                    raise UpdateError("the download is larger than Omaamp could be")
                digest.update(chunk)
                to.write(chunk)
                progress(got)
    except (OSError, http.client.HTTPException) as exc:
        raise UpdateError(f"the download stopped: {exc}") from exc
    if base64.b64encode(digest.digest()).decode() != want:
        raise UpdateError("the download is damaged")
    return out


def unwrap(tgz: Path, version: str, into: Path, key: bytes = b"") -> tuple[Path, dict]:
    """(the archive, the release note) from an npm package, if Omaamp signed them for this computer."""
    archive = into / "omaamp.tar.xz"
    try:
        with tarfile.open(tgz) as tar:
            def part(name, limit):
                info = tar.getmember(f"package/{name}")
                if not info.isfile() or info.size > limit:
                    raise UpdateError("the package is not one of Omaamp's")
                return tar.extractfile(info)

            raw = part("release.json", 1 << 16).read()
            signature = base64.b64decode(part("release.json.sig", 1 << 10).read())
            if not ed25519.verify(key or KEY, raw, signature):
                raise UpdateError("the update is not signed by Omaamp")
            note = json.loads(raw)
            if note["package"] != package() or note["version"] != version:
                raise UpdateError("the update is signed for something else")
            digest = hashlib.sha256()
            with part("omaamp.tar.xz", MAX_BYTES) as f, archive.open("wb") as to:
                while chunk := f.read(1 << 18):
                    digest.update(chunk)
                    to.write(chunk)
    except (tarfile.TarError, KeyError, ValueError, OSError) as exc:
        raise UpdateError(f"the package cannot be read: {exc}") from exc
    if digest.hexdigest() != note["sha256"]:
        raise UpdateError("the archive is not the one that was signed")
    return archive, note


def missing(note: dict) -> list[str]:
    """Omarchy packages the new version needs and this computer lacks."""
    wants = [w for w in note.get("requires") or [] if re.match(r"^[a-z0-9@._+-]+$", w)]
    if not wants or sys.platform != "linux" or not shutil.which("pacman"):
        return []
    out = subprocess.run(["pacman", "-T", *wants], capture_output=True, text=True, timeout=20)
    return out.stdout.split()


def extract(archive: Path, into: Path) -> None:
    into.mkdir(parents=True)
    done = subprocess.run(["tar", "-xJf", str(archive), "-C", str(into)], capture_output=True, text=True)
    if done.returncode:
        raise UpdateError(f"it could not be unpacked: {done.stderr.strip()[-200:]}")


def starts(program: Path, version: str) -> None:
    """Does it run on this computer? No window, no sound."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OMAAMP_", "PYTHON", "GI_", "GSETTINGS_", "FONTCONFIG_", "SSL_"))}
    try:
        done = subprocess.run([str(program), "--self-check"], capture_output=True, text=True, timeout=120, env=env)
    except (OSError, subprocess.SubprocessError) as exc:
        raise UpdateError(f"{version} does not start here: {exc}") from exc
    if done.returncode or f"omaamp {version} ok" not in done.stdout:
        raise UpdateError(f"{version} does not start here: {(done.stderr or done.stdout).strip()[-300:]}")


# ------------------------------------------------------------------------- places
class Tree:
    """Versions side by side in a folder of the user's; ``current`` points at one."""

    def __init__(self, root: Path):
        self.root = root

    @property
    def store(self) -> Path:
        return self.root

    def current(self) -> str:
        try:
            return Path(os.readlink(self.root / "current")).name
        except OSError:
            return ""

    def program(self, version: str) -> Path:
        return self.root / version / "bin/omaamp"

    def place(self, fresh: Path, version: str) -> None:
        there = self.root / version
        if there.exists():
            shutil.rmtree(there)
        os.rename(fresh, there)

    def point(self, version: str) -> None:
        tmp = self.root / f".current-{os.getpid()}"
        tmp.unlink(missing_ok=True)
        tmp.symlink_to(version)
        os.replace(tmp, self.root / "current")

    def put(self, fresh: Path, version: str) -> bool:
        """In place now; the running Omaamp keeps using its own folder."""
        self.place(fresh, version)
        self.point(version)
        return True

    def back(self) -> str:
        now = self.current()
        others = [d.name for d in self.root.iterdir() if VERSION.match(d.name) and number(d.name) < number(now)]
        if not others:
            return ""
        version = max(others, key=number)
        self.point(version)
        return version

    def tidy(self) -> None:
        """Keep the one in use, the one running now and the one before it."""
        now = self.current()
        rest = sorted((d.name for d in self.root.iterdir() if VERSION.match(d.name) and d.name not in (now, __version__)),
                      key=number)
        for name in rest[:-1] if __version__ == now else rest:
            shutil.rmtree(self.root / name, ignore_errors=True)


class Bundle:
    """Omaamp.app: exchanged when nothing runs from it any more."""

    def __init__(self, app: Path, store: Path):
        self.app, self.store = app, store

    def current(self) -> str:
        return self._version(self.app)

    @staticmethod
    def _version(app: Path) -> str:
        import plistlib

        try:
            return plistlib.loads((app / "Contents/Info.plist").read_bytes())["CFBundleShortVersionString"]
        except (OSError, ValueError, KeyError):
            return ""

    @staticmethod
    def _signer(app: Path) -> str:
        out = subprocess.run(["/usr/bin/codesign", "-dv", str(app)], capture_output=True, text=True).stderr
        found = re.search(r"^TeamIdentifier=(\w+)$", out, re.M)
        return found[1] if found else ""

    def put(self, fresh: Path, version: str) -> bool:
        new = fresh / "Omaamp.app"
        if subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(new)], capture_output=True).returncode:
            raise UpdateError("the new app's signature is broken")
        team = self._signer(self.app)
        if team and self._signer(new) != team:
            raise UpdateError("the new app is signed by someone else")
        ready = self.store / "ready"
        if ready.exists():
            shutil.rmtree(ready)
        os.rename(fresh, ready)
        return False  # exchange() does it when Omaamp quits

    def exchange(self) -> str:
        new = self.store / "ready/Omaamp.app"
        version = self._version(new)
        if not version or number(version) <= number(self.current()):
            return ""
        self._swap(new)
        shutil.rmtree(self.store / "ready", ignore_errors=True)
        return version

    def _swap(self, new: Path) -> None:
        old = self.store / "previous"
        aside = self.app.with_name(".Omaamp-old.app")
        incoming = self.app.with_name(".Omaamp-new.app")
        for p in (aside, incoming):
            shutil.rmtree(p, ignore_errors=True)
        shutil.move(new, incoming)  # maybe from another disk; the exchange itself is two renames
        os.rename(self.app, aside)
        try:
            os.rename(incoming, self.app)
        except OSError:
            os.rename(aside, self.app)
            raise
        shutil.rmtree(old, ignore_errors=True)
        old.mkdir(parents=True)
        shutil.move(aside, old / "Omaamp.app")

    def back(self) -> str:
        old = self.store / "previous/Omaamp.app"
        version = self._version(old)
        if not version:
            return ""
        self._swap(old)
        return version

    def tidy(self) -> None:
        pass


def here():
    """Where this Omaamp may replace itself, or None: a pacman copy, a checkout, an app opened from its disk image."""
    if sys.platform == "darwin":
        app = next((p for p in Path(os.environ.get("OMAAMP_SHARE", "/")).parents if p.name.endswith(".app")), None)
        if app is None or "/AppTranslocation/" in str(app) or str(app).startswith("/Volumes/") or not os.access(app.parent, os.W_OK):
            return None
        return Bundle(app, paths.STATE_DIR / "updates")
    return Tree(paths.PREFIX.parent) if paths.OWN else None


# --------------------------------------------------------------------------- all of it
def install(release: Release, place, progress=lambda done: None) -> bool:
    """Fetch, check, try and put in place. True: used from the next start. Raises UpdateError and changes nothing."""
    try:
        place.store.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".new-", dir=place.store) as tmp:
            work = Path(tmp)
            archive, note = unwrap(download(release, work, progress), release.version, work)
            (work / "package.tgz").unlink()
            if lacks := missing(note):
                raise UpdateError(f"{release.version} also needs: omarchy pkg add {' '.join(lacks)}")
            fresh = work / "fresh"
            extract(archive, fresh)
            starts(fresh / ("Omaamp.app/Contents/MacOS/Omaamp" if sys.platform == "darwin" else "bin/omaamp"), release.version)
            state = State()
            place.put(fresh, release.version)
            state["ready"] = release.version
            state["trial"] = {"version": release.version, "starts": 0}
            state.save()
    except OSError as exc:
        raise UpdateError(f"it could not be put in place: {exc.strerror or exc}") from exc
    return True


def starting() -> None:
    """As a window is about to open: exchange a Mac app that waits, and take back a version that never got this far."""
    place, state = here(), State()
    if place is None:
        return
    try:
        if isinstance(place, Bundle) and place.exchange():
            _again(place)
    except OSError as exc:
        print(f"omaamp: the update waits: {exc}", file=sys.stderr)
    trial = state.get("trial") or {}
    if trial.get("version") != __version__:
        return
    if trial.get("starts", 0) >= TRIES:
        state["bad"] = [*state.get("bad", []), __version__][-5:]
        state.pop("trial", None)
        state.pop("ready", None)
        state.save()
        if back := place.back():
            print(f"omaamp: {__version__} did not start; back to {back}", file=sys.stderr)
            _again(place)


def trying() -> None:
    """The player itself starts, and is not only asking one that runs to show its window: count it, until started()."""
    state = State()
    trial = state.get("trial") or {}
    if trial.get("version") == __version__ and here() is not None:
        state["trial"] = dict(trial, starts=trial.get("starts", 0) + 1)
        state.save()


def leaving() -> None:
    """Omaamp has quit: the moment to exchange a Mac app. Nothing may be imported after it."""
    try:
        place = here()
        if isinstance(place, Bundle):
            place.exchange()
    except OSError as exc:
        print(f"omaamp: the update waits for next time: {exc}", file=sys.stderr)


def _again(place) -> None:
    program = place.app / "Contents/MacOS/Omaamp" if isinstance(place, Bundle) else place.root / "current/bin/omaamp"
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    os.execve(program, [str(program), *sys.argv[1:]], env)


def started() -> None:
    """The window is there and stayed: this version is good."""
    place, state = here(), State()
    if (state.get("trial") or {}).get("version") == __version__:
        state.pop("trial")
        state.pop("ready", None)
        state.save()
        if place is not None:
            place.tidy()


def due(state: State | None = None, now: float | None = None) -> bool:
    at = (state if state is not None else State()).get("checked", 0)
    now = time.time() if now is None else now
    return not 0 <= now - at < DAY


# ------------------------------------------------------------------------ `omaamp update`
def main(argv: list[str]) -> int:
    what, place = argv[0], here()
    if what == "update":
        try:
            release = newer()
            if release is None:
                print(f"omaamp {__version__} is the newest")
                return 0
            if place is None:
                print(f"omaamp {release.version} is out; this copy is not one Omaamp may replace.\n{RELEASES}")
                return 0
            print(f"omaamp {__version__} -> {release.version}")
            last = -1

            def progress(done):
                nonlocal last
                if done >> 20 != last and sys.stdout.isatty():
                    last = done >> 20
                    print(f"\r  {last} MB ", end="", flush=True)

            install(release, place, progress)
            print("\r  used the next time Omaamp opens")
            return 0
        except UpdateError as exc:
            print(f"\nomaamp: {exc}. Nothing changed.", file=sys.stderr)
            return 1
    if place is None:
        print("omaamp: this copy was not installed by Omaamp itself", file=sys.stderr)
        return 1
    if what == "rollback":
        now, back = place.current(), place.back()
        if not back:
            print("omaamp: there is no version before this one here", file=sys.stderr)
            return 1
        state = State()
        state["bad"] = [*state.get("bad", []), now][-5:]
        state.pop("trial", None)
        state.save()
        print(f"omaamp {now} -> {back}, from the next start. {now} will not come back by itself.")
        return 0
    if what == "uninstall":
        if isinstance(place, Tree):
            subprocess.run([str(place.root / "current/bin/omaamp"), "setup", "--remove"], check=False)
            shutil.rmtree(place.root)
        else:
            shutil.rmtree(place.store, ignore_errors=True)
            shutil.rmtree(place.app)
        print("Omaamp is gone. Settings and sign-in are still there. If npm brought it: npm uninstall -g omaamp")
        return 0
    return 2
