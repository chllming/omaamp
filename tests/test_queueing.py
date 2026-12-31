import unittest
from unittest.mock import Mock, call

from omaamp import spotify
from omaamp.queueing import Queue


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.app = Mock(connect_mode=True, _demo=False)
        self.app.model.track = {"path": "spotify:track:current", "title": "Current"}
        self.app.model.snapshot = {"device_id": "id"}
        self.app.connect.soloist_active = False
        self.queue = Queue(self.app)

    def test_consumers_share_inflight_and_cache(self):
        a, b = Mock(), Mock()
        self.queue.request(a, self.fail)
        self.queue.request(b, self.fail)
        self.app.api.get.assert_called_once()
        data = {"queue": [{"name": "First"}]}
        self.app.api.get.call_args.args[2](data)
        a.assert_called_once_with(data)
        b.assert_called_once_with(data)
        self.queue.request(a, self.fail)
        self.assertEqual(a.call_count, 2)
        self.app.api.get.assert_called_once()

    def test_new_target_discards_old_response(self):
        got = Mock()
        self.queue.request(got, self.fail)
        self.app.model.snapshot["device_id"] = "other"
        self.queue.request(got, self.fail)
        old, new = self.app.api.get.call_args_list
        old.args[2]({"queue": [{"name": "old"}]})
        got.assert_not_called()
        new.args[2]({"queue": []})
        got.assert_called_once_with({"queue": []})

    def test_soloist_replaces_inflight(self):
        got = Mock()
        self.queue.request(got, self.fail)
        self.app.connect.soloist_active = True
        self.app.connect.upcoming = [{"path":"spotify:track:b", "title":"B", "duration_secs":120}]
        self.queue.request(got, self.fail)
        self.app.api.get.call_args.args[2]({"queue":[]})
        for result in got.call_args_list:
            self.assertEqual(spotify.track_info(result.args[0]["queue"][0])["title"], "B")
        self.assertTrue(got.called)
        self.app.api.get.assert_called_once()

    def test_ordered_posts_bound_to_device(self):
        self.app.api.run.side_effect = lambda work, done, fail: done(work())
        self.queue.enqueue([{"path": "spotify:track:"+x} for x in "bac"])
        self.assertEqual(self.app.api.request_sync.call_args_list, [
            call("POST", "/me/player/queue", {"uri":"spotify:track:"+x, "device_id":"id"}) for x in "bac"
        ])

    def test_soloist_enqueue_preserves_order(self):
        self.app.connect.soloist_active = True
        self.queue.enqueue([{"path":"spotify:track:"+x} for x in "bac"])
        self.assertEqual(self.app.connect.soloist.add_to_queue.call_args_list,
                         [call("spotify:track:"+x) for x in "bac"])
        self.app.api.run.assert_not_called()

    def test_next_up_uses_skip_without_replacing_context(self):
        self.app.api.run.side_effect = lambda work, done, fail: done(work())
        self.queue.skip(2, self.queue._key())
        self.assertEqual(self.app.api.request_sync.call_args_list, [
            call("POST", "/me/player/next", {"device_id":"id"})] * 2)
        self.app.connect.play_uris.assert_not_called()

    def test_preview_click_ignores_a_stale_row(self):
        key = self.queue._key()
        self.app.model.track = {"path":"spotify:track:changed"}
        self.queue.skip(1, key)
        self.app.api.run.assert_not_called()
        self.app.connect.next.assert_not_called()

    def test_manual_refresh_retries_failure_and_updates_cache(self):
        failed, done = Mock(), Mock()
        self.queue.request(done, failed)
        self.app.api.get.call_args.args[3](RuntimeError("busy"))
        self.queue.request(done, failed, force=True)
        self.app.api.get.call_args.args[2]({"queue":[]})
        self.queue.request(done, failed)
        self.assertEqual(done.call_count, 2)
        self.assertEqual(self.app.api.get.call_count, 2)
