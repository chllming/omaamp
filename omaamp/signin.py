"""One-tab Spotify sign-in, driven entirely from Omaamp.

The flow, after the user pastes their Spotify app's client ID:

1. The client ID goes into the engine's config ([spotify] client_id), where Omaamp reads it too.
2. Omaamp's PKCE consent opens in the browser (redirect 127.0.0.1:19873).
3. Spotify sends the browser back, Omaamp trades the code for its token and asks who signed in.

That is all for playback through Spotify Connect. Only when the embedded engine is to play
("backend": "engine" in prefs.json) does its own sign-in follow, in the same tab:

3. While the consent is open, cliamp's TUI runs *hidden* in a pseudo-terminal. Omaamp answers its
   "Press Enter" prompt, and a stand-in ``xdg-open`` on its PATH hands Omaamp the
   sign-in URL instead of opening a second tab.
4. Omaamp's callback page in the same tab forwards to cliamp's URL, which
   finishes the playback sign-in (cliamp stores its own credentials).
5. Omaamp sees cliamp list the library over IPC, closes the hidden TUI, starts
   the headless engine and brings its own window back to the front.

Omaamp asks for cliamp's exact scope list so Spotify shows one consent screen:
cliamp's own step then finds the grant already given. Omaamp only reads.
"""

from __future__ import annotations

import fcntl
import html
import json
import os
import pty
import re
import secrets
import select
import shutil
import signal
import struct
import subprocess
import tempfile
import termios
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from gi.repository import GLib

from . import engine as eng
from . import host, paths
from . import spotify as sp

CLIAMP_SCOPES = [
    "playlist-read-collaborative", "playlist-read-private", "playlist-modify-public",
    "playlist-modify-private", "streaming", "user-library-read", "user-library-modify",
    "user-read-private", "user-read-playback-state", "user-modify-playback-state",
    "user-read-currently-playing", "user-read-recently-played", "user-top-read",
    "user-follow-read", "user-follow-modify",
]
ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]")
PROMPT = "Press Enter to continue"


class HiddenCliamp:
    """cliamp's TUI in a pseudo-terminal nobody sees."""

    def __init__(self):
        self.tmp = tempfile.mkdtemp(prefix="omaamp-signin-")
        self.url_file = os.path.join(self.tmp, "auth-url")
        self.proc: subprocess.Popen | None = None
        self.master = -1
        self.entered = False
        self.screen = ""
        self._stop = threading.Event()

    def start(self) -> None:
        shim = os.path.join(self.tmp, "xdg-open")
        with open(shim, "w") as fh:
            fh.write('#!/bin/sh\nprintf "%s\\n" "$1" >> "$OMAAMP_AUTH_URL_FILE"\n')
        os.chmod(shim, 0o700)
        paths.ensure_engine_dir()
        env = paths.engine_env()
        env["PATH"] = self.tmp + os.pathsep + env.get("PATH", "/usr/bin")
        env["OMAAMP_AUTH_URL_FILE"] = self.url_file
        env["TERM"] = "xterm-256color"
        env.pop("NO_COLOR", None)
        master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 120, 0, 0))
        self.master = master
        self.proc = subprocess.Popen(
            [paths.cliamp_binary(), "--provider", "spotify"],
            stdin=slave, stdout=slave, stderr=slave, env=env, start_new_session=True, close_fds=True,
        )
        os.close(slave)
        threading.Thread(target=self._read, name="omaamp-hidden-cliamp", daemon=True).start()

    def _write(self, data: bytes) -> None:
        try:
            os.write(self.master, data)
        except OSError:
            pass

    def _read(self) -> None:
        buf = ""
        while not self._stop.is_set():
            try:
                ready, _, _ = select.select([self.master], [], [], 0.25)
                if not ready:
                    if self.proc and self.proc.poll() is not None:
                        return
                    continue
                chunk = os.read(self.master, 65536)
            except OSError:
                return
            if not chunk:
                return
            raw = chunk.decode(errors="replace")
            # Answer terminal queries so the TUI never waits on them.
            if "\x1b[6n" in raw:
                self._write(b"\x1b[1;1R")
            if "\x1b]11;?" in raw:
                self._write(b"\x1b]11;rgb:0000/0000/0000\x1b\\")
            if "\x1b]10;?" in raw:
                self._write(b"\x1b]10;rgb:ffff/ffff/ffff\x1b\\")
            buf = (buf + ANSI_RE.sub(" ", raw))[-20000:]
            self.screen = buf
            if not self.entered and PROMPT in re.sub(r"\s+", " ", buf):
                self.entered = True
                time.sleep(0.2)
                self._write(b"\r")

    @property
    def url(self) -> str:
        try:
            with open(self.url_file) as fh:
                for line in fh:
                    line = line.strip()
                    if line.startswith("https://accounts.spotify.com/"):
                        return line
        except OSError:
            pass
        return ""

    def alive(self) -> bool:
        return bool(self.proc and self.proc.poll() is None)

    def stop(self) -> None:
        self._stop.set()
        if self.proc and self.proc.poll() is None:
            self._write(b"q")
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(self.proc.pid, signal.SIGTERM)
                    self.proc.wait(timeout=4)
                except (OSError, subprocess.TimeoutExpired):
                    try:
                        os.killpg(self.proc.pid, signal.SIGKILL)
                    except OSError:
                        pass
        try:
            os.close(self.master)
        except OSError:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)


class SignInFlow:
    TIMEOUT = 600

    def __init__(self, app, client_id: str, on_status, on_finish, with_engine: bool = False):
        self.app = app
        self.with_engine = with_engine
        self.who = ""
        self.client_id = client_id
        self.on_status = on_status
        self.on_finish = on_finish
        self.state = secrets.token_urlsafe(24)
        self.verifier, self.challenge = sp.pkce_pair()
        self.hidden: HiddenCliamp | None = None
        self.server: ThreadingHTTPServer | None = None
        self.omaamp_ok = False
        self.omaamp_error = ""
        self.done = False
        self.error = ""
        self.cancelled = False
        self.palette = dict(app.pal.roles) if app.pal else {}

    # ------------------------------------------------------------- helpers
    def status(self, text: str, kind: str = "info") -> None:
        GLib.idle_add(lambda: (self.on_status(text, kind), GLib.SOURCE_REMOVE)[1])

    def start(self) -> None:
        threading.Thread(target=self._run, name="omaamp-signin", daemon=True).start()

    def cancel(self) -> None:
        self.cancelled = True

    # ---------------------------------------------------------------- flow
    def _run(self) -> None:
        ok = False
        try:
            ok = self._flow()
        except Exception as exc:  # noqa: BLE001
            self.error = str(exc)
        finally:
            if self.hidden:
                self.hidden.stop()
            # Give cliamp's callback page a moment before we tear down ours.
            time.sleep(1.5)
            if self.server:
                self.server.shutdown()
                self.server.server_close()
            message = "Connected" if ok else (self.error or "Sign-in did not finish")
            GLib.idle_add(lambda: (self.on_finish(ok, message), GLib.SOURCE_REMOVE)[1])

    def _flow(self) -> bool:
        if sp.read_client_id() != self.client_id:
            paths.ensure_engine_dir()
            sp.write_client_id(self.client_id)
        if self.with_engine and not self._stop_engine():
            self.error = "Omaamp's engine did not stop; try again in a moment."
            return False

        try:
            self.server = ThreadingHTTPServer(("127.0.0.1", 19873), _handler_for(self))
        except OSError as exc:
            self.error = f"Port 19873 is busy ({exc}); close whatever uses it and retry."
            return False
        threading.Thread(target=self.server.serve_forever, name="omaamp-oauth", daemon=True).start()

        if self.with_engine:
            self.hidden = HiddenCliamp()
            self.hidden.start()

        q = {
            "client_id": self.client_id,
            "response_type": "code",
            "redirect_uri": sp.OMAAMP_REDIRECT,
            "code_challenge_method": "S256",
            "code_challenge": self.challenge,
            "state": self.state,
            "scope": " ".join(CLIAMP_SCOPES if self.with_engine else sp.SCOPES),
        }
        url = "https://accounts.spotify.com/authorize?" + urllib.parse.urlencode(q)
        if not host.open_url(url):
            self.error = "No browser could be opened."
            return False
        self.status("Press Agree in your browser…")

        start = time.monotonic()
        hinted = False
        last_probe = 0.0
        while time.monotonic() - start < self.TIMEOUT:
            if self.cancelled:
                self.error = "Cancelled"
                return False
            if self.omaamp_error:
                self.error = self.omaamp_error
                return False
            if self.hidden and not self.hidden.alive():
                self.error = f"The engine exited during sign-in. Check {paths.ENGINE_DIR}/cliamp.log."
                return False
            elapsed = time.monotonic() - start
            if not self.omaamp_ok and elapsed > 40 and not hinted:
                hinted = True
                self.status(
                    "Still waiting for the browser. If Spotify shows INVALID_CLIENT or a redirect error, "
                    "add http://127.0.0.1:19873/callback to the app's Redirect URIs and retry.",
                    "warn",
                )
            if self.omaamp_ok and not self.hidden:
                self.done = True
                self.status(f"Signed in as {self.who}." if self.who else "Signed in.", "ok")
                return True
            if self.omaamp_ok and time.monotonic() - last_probe > 2.0:
                last_probe = time.monotonic()
                if self._library_ready():
                    self.done = True
                    self.status("Signed in. Starting the player engine…", "ok")
                    return True
                if self.hidden.url:
                    self.status("Finishing Spotify playback sign-in in your browser…")
            time.sleep(0.25)
        self.error = "Timed out waiting for the browser (10 min)."
        return False

    @staticmethod
    def _stop_engine() -> bool:
        eng.stop_engine()
        deadline = time.monotonic() + 8
        while eng.cliamp_running() and time.monotonic() < deadline:
            time.sleep(0.2)
        return not eng.cliamp_running()

    def accept(self, code: str) -> None:
        """The browser is back with Spotify's code: trade it for the token, and ask who signed in."""
        self.app.api.exchange_code(code, self.verifier, self.client_id)
        if not self.with_engine:
            try:
                self.who = str(self.app.api.get_sync("/me").get("display_name") or "")
            except sp.SpotifyError as exc:
                if exc.status == 403:  # signed in, but this account may not use that app
                    self.app.api.disconnect()
                    raise RuntimeError("this account may not use that Client ID. Add it to the app under User "
                                       "Management on Spotify's developer page, or use your own; the app's owner "
                                       "needs Premium") from None
                # anything else (a rate limit, a hiccup) does not undo the sign-in
        self.omaamp_ok = True

    def _library_ready(self) -> bool:
        try:
            engine = eng.Engine(lambda *_: None, lambda *_: None)
            result, _ = engine.call_sync("provider.playlists", {"provider": "spotify", "limit": 1}, timeout=12)
            engine.shutdown()
            return bool(result.get("ok", True))
        except Exception:  # noqa: BLE001 - not ready yet
            return False

    # --------------------------------------------------------------- pages
    def page(self, title: str, body: str, poll: bool) -> bytes:
        p = self.palette
        bg, fg, muted, accent, rule = (p.get(k, d) for k, d in (
            ("bg", "#15132e"), ("fg", "#f3f0ff"), ("muted", "#b6b3e0"), ("accent", "#ff62dc"), ("rule", "#3a3a5a")))
        script = """
<script>
async function poll(){
  try {
    const r = await fetch('/status', {cache: 'no-store'});
    const s = await r.json();
    if (s.next) { location.replace(s.next); return; }
    if (s.error) { document.getElementById('msg').textContent = s.error; document.getElementById('dot').style.background = '#ff6b96'; return; }
    if (s.done) { document.getElementById('msg').textContent = 'All set. Omaamp is ready; you can close this tab.'; return; }
    if (s.text) { document.getElementById('msg').textContent = s.text; }
  } catch (e) {}
  setTimeout(poll, 500);
}
poll();
</script>""" if poll else ""
        doc = f"""<!doctype html><html><head><meta charset="utf-8"><title>Omaamp · {html.escape(title)}</title>
<style>
body{{margin:0;min-height:100vh;display:grid;place-items:center;background:{bg};color:{fg};
font:15px/1.5 system-ui,sans-serif}}
.card{{border:1px solid {rule};border-radius:2px;padding:28px 32px;max-width:520px}}
.mark{{font:bold 15px ui-monospace,monospace;letter-spacing:.04em;
background:linear-gradient(90deg,{p.get('grad_a', accent)},{p.get('grad_b', accent)});-webkit-background-clip:text;color:transparent}}
h1{{font-size:20px;margin:10px 0 6px}} p{{color:{muted};margin:0}}
#dot{{display:inline-block;width:8px;height:8px;background:{accent};margin-right:8px;border-radius:1px}}
</style></head><body><div class="card"><div class="mark">OMAAMP</div>
<h1>{html.escape(title)}</h1><p><span id="dot"></span><span id="msg">{body}</span></p></div>{script}</body></html>"""
        return doc.encode()


def _handler_for(flow: SignInFlow):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def _send(self, code: int, body: bytes, ctype: str = "text/html; charset=utf-8"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802
            parsed = urllib.parse.urlsplit(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            if parsed.path == "/callback":
                if qs.get("state", [""])[0] != flow.state:
                    self._send(400, flow.page("Sign-in mismatch", "This link is stale. Start again from Omaamp.", False))
                    return
                if "error" in qs:
                    flow.omaamp_error = f"Spotify said: {qs['error'][0]}"
                    self._send(200, flow.page("Not connected", html.escape(flow.omaamp_error), False))
                    return
                try:
                    flow.accept(qs.get("code", [""])[0])
                except Exception as exc:  # noqa: BLE001
                    flow.omaamp_error = f"Not connected: {exc}"
                    self._send(200, flow.page("Not connected", html.escape(str(exc)), False))
                    return
                if not flow.with_engine:
                    hello = f"Hello {flow.who}. " if flow.who else ""
                    self._send(200, flow.page("Connected", html.escape(f"{hello}Omaamp is ready; you can close this tab."),
                                              False))
                    return
                flow.status("Omaamp connected. Now the playback sign-in…")
                self._send(200, flow.page("Connecting playback", "Handing over to cliamp for the playback sign-in…", True))
            elif parsed.path == "/status":
                state = {}
                if flow.error or flow.omaamp_error:
                    state["error"] = flow.error or flow.omaamp_error
                elif flow.done:
                    state["done"] = True
                elif flow.hidden and flow.hidden.url:
                    state["next"] = flow.hidden.url
                else:
                    state["text"] = "Starting cliamp…"
                self._send(200, json.dumps(state).encode(), "application/json")
            else:
                self._send(404, b"not found", "text/plain")

    return Handler


def focus_window(app_class: str = "christianlanng.Omaamp") -> None:
    """Bring Omaamp's window to the front (Hyprland), by exact address."""
    if host.MAC:
        host.spawn("/usr/bin/open", "-a", "Omaamp")  # it is running: this only brings it forward
        return
    try:
        out = subprocess.run(["hyprctl", "-j", "clients"], capture_output=True, text=True, timeout=3).stdout
        pid = os.getpid()
        for client in json.loads(out or "[]"):
            if client.get("class") == app_class and client.get("pid") == pid:
                addr = client.get("address")
                subprocess.run(
                    ["hyprctl", "eval", f'hl.dispatch(hl.dsp.focus({{ window = "address:{addr}" }}))'],
                    capture_output=True, timeout=3,
                )
                return
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
