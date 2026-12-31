"""Spotify Web API access for artwork, artist pages and suggestions.

Omaamp uses the user's own Spotify app (client ID in cliamp's config, shared
with cliamp) with its own PKCE token, stored 0600 under
~/.local/state/omaamp/spotify-token.json. Playback never goes through here; it
stays in cliamp. Calls are made off the main loop; a 429 is reported, never
slept through (the shared-client lockout was a 24 h Retry-After).

Since July 2026 Spotify also answers 429 with reason QUOTA_EXCEEDED once a
Development Mode developer account has used up its call budget. The budget is
unpublished, is shared by every Development Mode app on the account, and does
not depend on the listener's Premium plan. Every request is counted here and
the last hour is written to api-usage.json, so the budget can be measured.
"""

from __future__ import annotations

import base64
import collections
import hashlib
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from gi.repository import GLib

from . import paths

CLIAMP_CONFIG = paths.ENGINE_CONFIG  # the embedded engine's own cliamp config
TOKEN_PATH = paths.STATE_DIR / "spotify-token.json"
STATE_DIR = paths.STATE_DIR
USAGE_PATH = paths.STATE_DIR / "api-usage.json"

OMAAMP_REDIRECT = "http://127.0.0.1:19873/callback"
CLIAMP_REDIRECT = "http://127.0.0.1:19872/login"
DASHBOARD_URL = "https://developer.spotify.com/dashboard/create"
SCOPES = [
    "user-read-private",
    "user-top-read",
    "user-read-recently-played",
    "playlist-read-private",
    "playlist-read-collaborative",
    "user-library-read",
    "user-follow-read",
    # Spotify Connect: see what plays where, and control it
    "user-read-playback-state",
    "user-read-currently-playing",
    "user-modify-playback-state",
]
API = "https://api.spotify.com/v1"
CLIENT_ID_RE = re.compile(r"^[0-9a-f]{32}$")
QUOTA_EXCEEDED = "QUOTA_EXCEEDED"
MAX_BLOCK = 3600  # re-check at least hourly, even when Spotify asks for longer
_ID_RE = re.compile(r"/[0-9A-Za-z]{22}(?=/|$)")


class SpotifyError(Exception):
    def __init__(self, status: int, message: str, retry_after: int = 0, reason: str = ""):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after
        self.reason = reason

    @property
    def quota(self) -> bool:
        return self.reason == QUOTA_EXCEEDED


def endpoint_label(method: str, url: str) -> str:
    """'GET /me/player' style label with Spotify IDs folded, for usage counts."""
    path = urllib.parse.urlsplit(url).path
    if path.startswith("/v1"):
        path = path[3:]
    return f"{method} {_ID_RE.sub('/{id}', path)}"


def limit_message(reason: str, retry: int, until: float) -> str:
    if reason == QUOTA_EXCEEDED:
        back = time.strftime("%H:%M", time.localtime(until))
        return f"Spotify developer quota used up; Omaamp retries at {back}"
    return f"Spotify rate limit, retry in {retry}s"


# ---------------------------------------------------------- cliamp config
def read_client_id() -> str:
    """The [spotify] client_id from cliamp's config ('' when unset)."""
    try:
        section = ""
        for raw in CLIAMP_CONFIG.read_text().splitlines():
            line = raw.split("#", 1)[0].strip()
            if line.startswith("["):
                section = line.strip("[]").strip()
            elif section == "spotify" and line.startswith("client_id"):
                value = line.split("=", 1)[1].strip().strip('"').strip("'")
                return value
    except (OSError, IndexError):
        pass
    return ""


def write_client_id(client_id: str) -> None:
    """Set [spotify] client_id in cliamp's config, preserving everything else."""
    CLIAMP_CONFIG.parent.mkdir(parents=True, exist_ok=True)
    try:
        lines = CLIAMP_CONFIG.read_text().splitlines()
    except OSError:
        lines = []
    out, section, in_spotify_seen, written = [], "", False, False
    for raw in lines:
        stripped = raw.split("#", 1)[0].strip()
        if stripped.startswith("["):
            if section == "spotify" and not written:
                out.append(f'client_id = "{client_id}"')
                written = True
            section = stripped.strip("[]").strip()
            in_spotify_seen = in_spotify_seen or section == "spotify"
        elif section == "spotify" and stripped.startswith("client_id"):
            if not written:
                out.append(f'client_id = "{client_id}"')
                written = True
            continue
        out.append(raw)
    if section == "spotify" and not written:
        out.append(f'client_id = "{client_id}"')
        written = True
    if not in_spotify_seen:
        out += ["", "# Enabled by Omaamp. Requires Spotify Premium.", "[spotify]", f'client_id = "{client_id}"', "bitrate = 320"]
    tmp = CLIAMP_CONFIG.with_suffix(".toml.tmp")
    tmp.write_text("\n".join(out).rstrip("\n") + "\n")
    tmp.replace(CLIAMP_CONFIG)


# ------------------------------------------------------------------ PKCE
def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return verifier, challenge


def authorize_url(client_id: str, challenge: str, state: str) -> str:
    q = {
        "client_id": client_id,
        "response_type": "code",
        "redirect_uri": OMAAMP_REDIRECT,
        "code_challenge_method": "S256",
        "code_challenge": challenge,
        "state": state,
        "scope": " ".join(SCOPES),
    }
    return "https://accounts.spotify.com/authorize?" + urllib.parse.urlencode(q)


def _token_request(fields: dict) -> dict:
    data = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(
        "https://accounts.spotify.com/api/token",
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")[:300]
        raise SpotifyError(exc.code, f"token request failed: {body}") from None
    except (urllib.error.URLError, OSError) as exc:
        raise SpotifyError(0, f"token request failed: {exc}") from None


class SpotifyAPI:
    def __init__(self):
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="omaamp-api")
        self._lock = threading.Lock()
        self._token: dict = {}
        self.blocked_until = 0.0
        self.block_reason = ""
        self.profile: dict = {}
        self._calls: collections.deque[tuple[float, str, int]] = collections.deque()
        self._usage_written = 0.0
        self._load()

    # ------------------------------------------------------------ token
    def _load(self) -> None:
        try:
            self._token = json.loads(TOKEN_PATH.read_text())
        except (OSError, ValueError):
            self._token = {}

    def _save(self) -> None:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = TOKEN_PATH.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            json.dump(self._token, fh)
        os.replace(tmp, TOKEN_PATH)

    @property
    def client_id(self) -> str:
        return read_client_id()

    @property
    def connected(self) -> bool:
        cid = self.client_id
        return bool(cid and self._token.get("refresh_token") and self._token.get("client_id") == cid)

    def disconnect(self) -> None:
        with self._lock:
            self._token = {}
            try:
                TOKEN_PATH.unlink()
            except OSError:
                pass

    def exchange_code(self, code: str, verifier: str, client_id: str) -> None:
        tok = _token_request(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": OMAAMP_REDIRECT,
                "client_id": client_id,
                "code_verifier": verifier,
            }
        )
        with self._lock:
            self._token = {
                "client_id": client_id,
                "access_token": tok["access_token"],
                "refresh_token": tok.get("refresh_token", ""),
                "expires_at": time.time() + int(tok.get("expires_in", 3600)) - 60,
                "scope": tok.get("scope", ""),
                "authorized_at": time.time(),
            }
            self._save()

    def _access_token(self) -> str:
        with self._lock:
            tok = self._token
            if not self.connected:
                raise SpotifyError(401, "not connected")
            if tok.get("access_token") and tok.get("expires_at", 0) > time.time():
                return tok["access_token"]
            # Another Omaamp process (window, call guard, a test run) may have
            # refreshed already; use its token rather than refreshing twice.
            try:
                disk = json.loads(TOKEN_PATH.read_text())
                if disk.get("client_id") == tok.get("client_id") and disk.get("expires_at", 0) > time.time():
                    self._token = tok = disk
                    return tok["access_token"]
                if disk.get("refresh_token") and disk.get("client_id") == tok.get("client_id"):
                    tok = self._token = disk
            except (OSError, ValueError):
                pass
            fresh = _token_request(
                {"grant_type": "refresh_token", "refresh_token": tok["refresh_token"], "client_id": tok["client_id"]}
            )
            tok["access_token"] = fresh["access_token"]
            tok["expires_at"] = time.time() + int(fresh.get("expires_in", 3600)) - 60
            if fresh.get("refresh_token"):
                tok["refresh_token"] = fresh["refresh_token"]
            self._save()
            return tok["access_token"]

    # -------------------------------------------------------- rate limits
    def blocked_for(self) -> float:
        """Seconds until Omaamp may call the Web API again (0 when free)."""
        return max(0.0, self.blocked_until - time.time())

    def _check_blocked(self) -> None:
        left = self.blocked_for()
        if left > 0:
            raise SpotifyError(429, limit_message(self.block_reason, int(left), self.blocked_until),
                               int(left), self.block_reason)

    def _limited(self, exc: urllib.error.HTTPError) -> SpotifyError:
        """Turn a 429 into a SpotifyError and stop all calls until it clears."""
        reason = ""
        try:
            reason = (json.loads(exc.read() or b"{}").get("error") or {}).get("reason") or ""
        except (ValueError, AttributeError, OSError):
            pass
        try:
            retry = int(exc.headers.get("Retry-After") or 0)
        except (AttributeError, TypeError, ValueError):
            retry = 0
        if retry <= 0:
            retry = 300 if reason == QUOTA_EXCEEDED else 30
        self.blocked_until = time.time() + min(retry, MAX_BLOCK)
        self.block_reason = reason
        self._write_usage(force=True)
        return SpotifyError(429, limit_message(reason, retry, self.blocked_until), retry, reason)

    # ------------------------------------------------------------- usage
    def _record(self, req: urllib.request.Request, status: int) -> None:
        now = time.time()
        with self._lock:
            self._calls.append((now, endpoint_label(req.get_method(), req.full_url), status))
            while self._calls and self._calls[0][0] < now - 3600:
                self._calls.popleft()
        self._write_usage()

    def usage(self, window: float = 3600.0) -> collections.Counter:
        since = time.time() - window
        with self._lock:
            return collections.Counter(label for at, label, _ in self._calls if at >= since)

    def _write_usage(self, force: bool = False) -> None:
        now = time.time()
        if not force and now - self._usage_written < 60:
            return
        self._usage_written = now
        with self._lock:
            calls = list(self._calls)
        hour = collections.Counter(label for _, label, _ in calls)
        report = {
            "pid": os.getpid(),
            "written": now,
            "calls_last_hour": len(calls),
            "calls_last_5min": sum(1 for at, _, _ in calls if at >= now - 300),
            "limited_last_hour": sum(1 for _, _, status in calls if status == 429),
            "by_endpoint": dict(hour.most_common()),
            "blocked_until": self.blocked_until if self.blocked_until > now else 0,
            "block_reason": self.block_reason if self.blocked_until > now else "",
        }
        try:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            tmp = USAGE_PATH.with_name(f".{USAGE_PATH.name}.{threading.get_ident()}.tmp")
            tmp.write_text(json.dumps(report, indent=1) + "\n")
            tmp.replace(USAGE_PATH)
        except OSError:
            pass

    # -------------------------------------------------------------- HTTP
    def get_sync(self, path: str, params: dict | None = None) -> dict:
        self._check_blocked()
        url = path if path.startswith("https://") else API + path
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
        for attempt in (1, 2):
            req = urllib.request.Request(url, headers={"Authorization": f"Bearer {self._access_token()}"})
            try:
                with urllib.request.urlopen(req, timeout=15) as resp:
                    self._record(req, resp.status)
                    body = resp.read()
                    return json.loads(body) if body else {}
            except urllib.error.HTTPError as exc:
                if exc.code == 401 and attempt == 1:
                    self._record(req, exc.code)
                    with self._lock:
                        self._token["expires_at"] = 0
                    continue
                self._record(req, exc.code)
                if exc.code == 429:
                    raise self._limited(exc) from None
                body = exc.read().decode(errors="replace")[:200]
                raise SpotifyError(exc.code, f"{exc.code} {path}: {body}") from None
            except (urllib.error.URLError, OSError) as exc:
                raise SpotifyError(0, f"{path}: {exc}") from None
        raise SpotifyError(401, "unauthorized")

    def request_sync(self, method: str, path: str, params: dict | None = None, body=None) -> dict:
        """PUT/POST/DELETE for the player endpoints (204 -> {})."""
        self._check_blocked()
        url = path if path.startswith("https://") else API + path
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
        data = json.dumps(body).encode() if body is not None else (b"" if method in ("PUT", "POST") else None)
        for attempt in (1, 2):
            req = urllib.request.Request(url, data=data, method=method, headers={
                "Authorization": f"Bearer {self._access_token()}",
                "Content-Type": "application/json",
            })
            try:
                with urllib.request.urlopen(req, timeout=15) as resp:
                    self._record(req, resp.status)
                    raw = resp.read()
                    try:
                        return json.loads(raw) if raw else {}
                    except ValueError:
                        return {}
            except urllib.error.HTTPError as exc:
                if exc.code == 401 and attempt == 1:
                    self._record(req, exc.code)
                    with self._lock:
                        self._token["expires_at"] = 0
                    continue
                self._record(req, exc.code)
                if exc.code == 429:
                    raise self._limited(exc) from None
                body_text = exc.read().decode(errors="replace")[:300]
                reason = ""
                try:
                    err = json.loads(body_text).get("error", {})
                    reason = err.get("reason") or err.get("message") or ""
                except ValueError:
                    pass
                raise SpotifyError(exc.code, reason or f"{exc.code} {path}") from None
            except (urllib.error.URLError, OSError) as exc:
                raise SpotifyError(0, f"{path}: {exc}") from None
        raise SpotifyError(401, "unauthorized")

    def get(self, path: str, params: dict | None, done, fail=None) -> None:
        def deliver(future):
            try:
                value = future.result()
            except Exception as exc:  # noqa: BLE001
                if fail:
                    GLib.idle_add(lambda e=exc: (fail(e), GLib.SOURCE_REMOVE)[1])
                return
            GLib.idle_add(lambda: (done(value), GLib.SOURCE_REMOVE)[1])

        try:
            self._pool.submit(self.get_sync, path, params).add_done_callback(deliver)
        except RuntimeError:
            pass

    def run(self, work, done, fail=None) -> None:
        """Run ``work()`` (which may call get_sync) off the main loop."""

        def deliver(future):
            try:
                value = future.result()
            except Exception as exc:  # noqa: BLE001
                if fail:
                    GLib.idle_add(lambda e=exc: (fail(e), GLib.SOURCE_REMOVE)[1])
                return
            GLib.idle_add(lambda: (done(value), GLib.SOURCE_REMOVE)[1])

        try:
            self._pool.submit(work).add_done_callback(deliver)
        except RuntimeError:
            pass

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)


# ------------------------------------------------------------- helpers
def spotify_id(uri_or_path: str, kind: str = "track") -> str | None:
    m = re.match(rf"^spotify:{kind}:([A-Za-z0-9]{{22}})$", uri_or_path or "")  # base62, 22 chars
    return m.group(1) if m else None


def track_info(t: dict, album: dict | None = None) -> dict | None:
    """Web API track object -> cliamp TrackInfo (as cliamp's own provider builds it)."""
    if not t or not t.get("id") and not t.get("uri"):
        return None
    album = album or t.get("album") or {}
    from .images import best_image

    year = 0
    date = album.get("release_date") or ""
    if len(date) >= 4 and date[:4].isdigit():
        year = int(date[:4])
    info = {
        "path": t.get("uri") or f"spotify:track:{t['id']}",
        "title": t.get("name") or "",
        "artist": ", ".join(a.get("name", "") for a in t.get("artists") or []),
        "album": album.get("name") or "",
        "duration_secs": int((t.get("duration_ms") or 0) / 1000),
    }
    if year:
        info["year"] = year
    if t.get("track_number"):
        info["track_number"] = t["track_number"]
    art = best_image(album.get("images"), 300)
    if art:
        info["album_art_url"] = art
    if t.get("is_playable") is False:
        info["unplayable"] = True
    return info
