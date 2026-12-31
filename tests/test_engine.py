"""Offline tests for the cliamp IPC client against a fake NDJSON server.

Run: /usr/bin/python3 -m unittest discover -s tests -v   (from the repo root)
"""

import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gi.repository import GLib  # noqa: E402

from omaamp.engine import Engine, EngineError  # noqa: E402

SNAP = {"revision": 1, "playlist_revision": 1, "state": "stopped", "seekable": False}


class FakeCliamp:
    """Speaks the subset of cliamp IPC v2 that Omaamp uses."""

    def __init__(self, path: Path):
        self.path = path
        self.jobs = {}
        self.polls = 0
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(str(path))
        self.server.listen(8)
        self.running = True
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self):
        self.running = False
        self.server.close()

    def _accept(self):
        while self.running:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        f = conn.makefile("rwb")

        def send(obj):
            f.write((json.dumps(obj) + "\n").encode())
            f.flush()

        try:
            for line in f:
                req = json.loads(line)
                rid = req.get("id")
                method = req.get("method")
                if method == "operation.submit":
                    op = req["operation"]
                    job_id = f"job-{len(self.jobs) + 1}"
                    self.jobs[job_id] = {"op": op, "params": req.get("params"), "polls": 0}
                    send({"version": 2, "id": rid, "ok": True, "job": {"id": job_id, "operation": op, "state": "queued"}})
                elif method == "job.get":
                    job = self.jobs[req["job_id"]]
                    job["polls"] += 1
                    self.polls += 1
                    base = {"id": req["job_id"], "operation": job["op"]}
                    if job["polls"] < 3:
                        send({"version": 2, "id": rid, "ok": True, "job": dict(base, state="running")})
                    elif job["op"] == "provider.playlists":
                        send({"version": 2, "id": rid, "ok": True, "job": dict(base, state="failed", error={"code": "internal_error", "message": "operation failed", "detail": "sign-in required"})})
                    else:
                        snap = dict(SNAP, revision=2, state="playing")
                        send({"version": 2, "id": rid, "ok": True, "job": dict(base, state="succeeded", result={"ok": True, "echo": job["params"]}, snapshot=snap)})
                elif method == "subscribe":
                    send({"version": 2, "id": rid, "ok": True})
                    for topic in ("runtime.state", "runtime.playback", "runtime.playlist", "runtime.settings"):
                        send({"event": topic, "seq": 1, "time": 0, "retained": True, "data": SNAP})
                    time.sleep(0.05)
                    for topic in ("runtime.state", "runtime.playback"):
                        send({"event": topic, "seq": 2, "time": 0, "data": dict(SNAP, revision=2, state="playing")})
                    while self.running:
                        time.sleep(0.05)
                elif method == "spectrum.get":
                    send({"version": 2, "id": rid, "ok": True, "result": {"ok": True, "bands": [0.5] * 10}})
                else:
                    send({"version": 2, "id": rid, "ok": False, "error": {"code": "invalid_request", "message": "invalid request"}})
        except (OSError, ValueError):
            pass
        finally:
            conn.close()


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sock = Path(self.tmp.name) / "cliamp.sock"
        self.fake = FakeCliamp(self.sock)
        self.snaps = []
        self.conn_events = []
        self.engine = Engine(self.snaps.append, self.conn_events.append, path=self.sock)
        self.engine.autostart = False

    def tearDown(self):
        self.engine.shutdown()
        self.fake.close()
        self.tmp.cleanup()

    def pump(self, until, timeout=3.0):
        ctx = GLib.MainContext.default()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not until():
            ctx.iteration(False)
            time.sleep(0.01)
        return until()

    def test_call_polls_job_until_terminal(self):
        result, snap = self.engine.call_sync("seek.absolute", {"value": 12})
        self.assertEqual(result["echo"], {"value": 12})
        self.assertEqual(snap["state"], "playing")
        self.assertGreaterEqual(self.fake.polls, 3)

    def test_failed_job_maps_sign_in(self):
        with self.assertRaises(EngineError) as ctx:
            self.engine.call_sync("provider.playlists", {"provider": "spotify"})
        self.assertTrue(ctx.exception.needs_auth)
        self.assertEqual(ctx.exception.code, "internal_error")

    def test_async_call_delivers_on_main_loop(self):
        got = []
        self.engine.call("next", {}, got.append, got.append)
        self.assertTrue(self.pump(lambda: got))
        result, snap = got[0]
        self.assertTrue(result["ok"])
        self.assertEqual(snap["revision"], 2)

    def test_events_are_deduplicated_by_revision(self):
        self.engine.start()
        self.assertTrue(self.pump(lambda: len(self.snaps) >= 2))
        time.sleep(0.2)
        self.pump(lambda: False, timeout=0.2)
        self.assertEqual([s["revision"] for s in self.snaps], [1, 2])
        self.assertEqual(self.conn_events[0], True)

    def test_spectrum_polling_only_when_wanted(self):
        self.engine.start()
        time.sleep(0.3)
        self.assertEqual(self.engine.bands()[0], [])
        self.engine.set_spectrum_active(True)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and not self.engine.bands()[0]:
            time.sleep(0.02)
        self.assertEqual(self.engine.bands()[0], [0.5] * 10)


class ModelTests(unittest.TestCase):
    def test_position_interpolates_while_playing(self):
        from omaamp.model import Model, Prefs

        prefs = Prefs()
        prefs.readonly = True
        m = Model(prefs)
        m.apply({"state": "playing", "position": 10.0, "duration": 100, "track": {"title": "x", "path": "spotify:track:1"}})
        time.sleep(0.2)
        self.assertGreater(m.position(), 10.1)
        self.assertLess(m.position(), 11.0)
        self.assertTrue(m.is_spotify)
        m.apply({"state": "paused", "position": 10.0, "duration": 100, "track": {"title": "x"}})
        time.sleep(0.1)
        self.assertEqual(m.position(), 10.0)

    def test_omitted_zero_fields(self):
        # cliamp omits zero values (omitempty): index 0, volume 0 dB.
        from omaamp.model import Model, Prefs

        prefs = Prefs()
        prefs.readonly = True
        m = Model(prefs)
        m.apply({"state": "playing", "track": {"title": "x"}})
        self.assertEqual(m.index, 0)
        self.assertEqual(m.volume_db, 0.0)
        self.assertEqual(m.volume_frac, 1.0)


if __name__ == "__main__":
    unittest.main()
