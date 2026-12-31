"""Driver plumbing: an asyncio worker thread whose results land on the GLib main loop, and back-off."""

import asyncio
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gi.repository import GLib  # noqa: E402

from omaamp.devices.driver import AsyncWorker, Backoff, DspControl, Driver  # noqa: E402


def pump_until(cond, timeout=2.0):
    ctx = GLib.MainContext.default()
    end = time.monotonic() + timeout
    while time.monotonic() < end and not cond():
        while ctx.pending():
            ctx.iteration(False)
        time.sleep(0.005)
    return cond()


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.worker = AsyncWorker("test")

    def tearDown(self):
        self.worker.stop()

    def test_worker_delivers_on_main_loop(self):
        got = []

        async def work():
            await asyncio.sleep(0.01)
            return threading.current_thread().name

        self.worker.submit(work(), done=lambda v: got.append((v, threading.current_thread() is threading.main_thread())))
        self.assertTrue(pump_until(lambda: got))
        worker_thread, on_main = got[0]
        self.assertNotEqual(worker_thread, threading.main_thread().name)
        self.assertTrue(on_main, "callbacks run on the GLib main loop")

    def test_worker_failure_goes_to_fail(self):
        errors = []

        async def boom():
            raise ConnectionError("speaker gone")

        self.worker.submit(boom(), done=lambda v: self.fail("done must not run"), fail=errors.append)
        self.assertTrue(pump_until(lambda: errors))
        self.assertIsInstance(errors[0], ConnectionError)

    def test_failure_without_fail_callback_is_swallowed(self):
        async def boom():
            raise ConnectionError("speaker gone")

        self.worker.submit(boom())
        pump_until(lambda: False, 0.1)  # nothing raised into the main loop


class BackoffTests(unittest.TestCase):
    def test_backoff_steps_and_reset(self):
        b = Backoff()
        self.assertEqual([b.next() for _ in range(6)], [2, 5, 15, 60, 60, 60])
        b.reset()
        self.assertEqual(b.next(), 2)


class DriverBaseTests(unittest.TestCase):
    def test_unsupported_operations_raise(self):
        class Minimal(Driver):
            def start(self):
                pass

            def stop(self):
                pass

        d = Minimal(speaker=None, on_state=lambda s: None)
        for call in (lambda: d.set_volume(10), lambda: d.set_mute(True), lambda: d.set_source("tv"),
                     lambda: d.set_power(True), lambda: d.set_dsp("treble", 1)):
            with self.assertRaises(NotImplementedError):
                call()
        self.assertEqual(d.sources(), [])
        self.assertEqual(d.dsp_controls(), [])

    def test_dsp_control_defaults(self):
        c = DspControl("treble", "Treble", "steps", [-1, 0, 1], 0)
        self.assertEqual(c.unit, "")
        self.assertIsNone(c.default)


if __name__ == "__main__":
    unittest.main()
