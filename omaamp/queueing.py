"""One queue request shared by visible consumers. All callbacks run on GTK."""


def spotify_track(track):
    """Adapt a local TrackInfo for the same readers as Spotify's queue."""
    if not track or not track.get("path"):
        return None
    cover = track.get("album_art_url")
    return {"uri": track["path"], "name": track.get("title"),
            "duration_ms": int(track.get("duration_secs") or 0) * 1000,
            "artists": [{"name": track.get("artist") or ""}],
            "album": {"name": track.get("album"), "images": [{"url": cover, "width": 300}] if cover else []}}


class Queue:
    def __init__(self, app):
        self.app = app
        self.reset()

    def reset(self):
        self.key = None
        self.data = self.error = None
        self.waiting = []

    def _key(self):
        model = self.app.model
        device = model.snapshot.get("device_id") or model.snapshot.get("device")
        return device, model.track.get("path")

    def request(self, done, fail, force=False):
        a = self.app
        key = self._key()
        if self.key != key:
            self.reset()
            self.key = key
        if not a.connect_mode or not a.connect or a._demo:
            return done({})
        if a.connect.soloist_active and a.connect.upcoming is not None:
            data = {"currently_playing": spotify_track(a.model.track),
                    "queue": [spotify_track(t) for t in a.connect.upcoming]}
            pending, self.waiting = self.waiting, []
            for callback, _ in pending:
                callback(data)
            return done(data)
        if self.waiting:
            self.waiting.append((done, fail))
            return
        if not force:
            if self.data is not None:
                return done(self.data)
            if self.error is not None:
                return fail(self.error)
        if not a.api.connected:
            return done({})
        waiting = self.waiting = [(done, fail)]

        def complete(data, error=None):
            if self.waiting is not waiting:
                return
            if key != self._key():
                self.reset()
                # Consumers check their own generation. Clear any UI still
                # waiting for this request without publishing stale tracks.
                for success, _ in waiting:
                    success({})
                return
            self.waiting = []
            self.data, self.error = data, error
            if force and error is None and a.window:
                a.window.song.queue_changed(refresh=True)
            for success, failure in waiting:
                if error is None:
                    success(data)
                else:
                    failure(error)

        a.api.get("/me/player/queue", None, complete, lambda e: complete(None, e))

    def skip(self, count, key):
        """Advance through Spotify's current context without replacing its queue."""
        a = self.app
        client = a.connect
        if a._demo or not client or not a.connect_mode or self._key() != key or not 1 <= count <= 3:
            return
        paused = not a.model.playing
        if client.soloist_active:
            for _ in range(count):
                client.soloist.next()
            if paused:
                client.soloist.play()
            return
        device = a.model.snapshot.get("device_id")
        if not device:
            a.model.say("Waiting for the active Spotify device", 3)
            return
        selection = client._selection

        def send():
            for step in range(count + int(paused)):
                if (client is not a.connect or client._selection != selection or
                        device != a.model.snapshot.get("device_id") or client.soloist_active):
                    return
                if step == count:
                    a.api.request_sync("PUT", "/me/player/play", {"device_id": device})
                else:
                    a.api.request_sync("POST", "/me/player/next", {"device_id": device})

        a.api.run(send, lambda _: client.kick(), a.connect_error)

    def enqueue(self, tracks):
        a = self.app
        tracks = [t for t in tracks if t and t.get("path")]
        if not tracks or a._demo:
            return
        if not a.connect_mode:
            self._engine(tracks)
            return
        client = a.connect
        if not client:
            return
        if client.soloist_active:
            for track in tracks:
                client.soloist.add_to_queue(track["path"])
            return
        device, selection = self._key()[0], client._selection
        device_id = a.model.snapshot.get("device_id")

        def send():
            for track in tracks:
                if (client is not a.connect or client._selection != selection or
                        device != self._key()[0] or client.soloist_active):
                    raise RuntimeError("The output changed. Stopped adding tracks.")
                params = {"uri": track["path"]}
                if device_id:
                    params["device_id"] = device_id
                a.api.request_sync("POST", "/me/player/queue", params)

        def finish(_):
            if client is a.connect and self._key()[0] == device:
                self.reset()
                a.queue_changed()
                a.model.say("Added to queue", 2)

        a.api.run(send, finish, lambda exc: a.model.say(f"Queue: {exc}", 4))

    def _engine(self, tracks):
        a = self.app
        ordered = iter(tracks)

        def step(value=None):
            if value is not None:
                a.after_op(value)
            track = next(ordered, None)
            if track is None:
                a.window.pl.queue_changed()
                return
            a.engine.call("track.queue", {"track": track}, step, a.op_failed)

        step()
