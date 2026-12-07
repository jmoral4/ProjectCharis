"""Controlled async provider jobs, without sockets or live inference."""

import asyncio
import json
import tempfile
import threading
import unittest
from unittest.mock import patch

from charis.provider import ScriptedProvider
from charis.ipc import PROTOCOL_VERSION, frame
from charis.service import CoreService, MAX_ACTIVE_REQUESTS
from charis.store import Store, StoreError


class ServiceJobTests(unittest.IsolatedAsyncioTestCase):
    async def test_slow_response_reader_has_bounded_cleanup(self):
        class SlowWriter:
            def __init__(self):
                self.transport = self
                self.aborted = False
                self.written = threading.Event()
            def get_extra_info(self, key):
                return None
            def write(self, raw):
                self.written.set()
            async def drain(self):
                await asyncio.Event().wait()
            def close(self):
                pass
            async def wait_closed(self):
                await asyncio.Event().wait()
            def abort(self):
                self.aborted = True
        with tempfile.TemporaryDirectory() as directory, Store(directory) as store:
            service = CoreService(store)
            writer = SlowWriter()
            reader = asyncio.StreamReader()
            reader.feed_data(frame(json.dumps({"v": PROTOCOL_VERSION, "command": "ping", "args": {}}).encode()))
            with patch("charis.service.require_owner"), patch("charis.service.IO_TIMEOUT", 0.01):
                handler = asyncio.create_task(service.handle(reader, writer))
                self.assertTrue(await asyncio.to_thread(writer.written.wait, 1))
                task_id = service.dispatch("new", {"objective": "Still responsive"})
                self.assertEqual(service.dispatch("status", {"task_id": task_id})["state"], "ready")
                await asyncio.wait_for(handler, 1)
            self.assertTrue(writer.aborted)
            self.assertFalse(service.clients)

    async def test_deadline_scheduler_pauses_request_and_keeps_charge(self):
        with tempfile.TemporaryDirectory() as directory, Store(directory) as store:
            service = CoreService(store)
            task_id = service.core.new("Timer fixture")
            with patch("charis.core.CALL_SECONDS", 0.02):
                service.dispatch("run", {"task_id": task_id, "script": "slow"})
            await asyncio.wait_for(asyncio.gather(*(job for job, _ in service.jobs.values())), 3)
            task = service.core.show(task_id)
            self.assertEqual(task["state"], "paused")
            self.assertEqual(task["turns"][0]["remaining_calls"], 11)
            self.assertEqual(task["requests"][0]["status"], "timed_out")
            self.assertFalse(service.jobs)

    async def test_late_provider_result_after_cancel_is_discarded(self):
        release = threading.Event()
        entered = threading.Event()
        original = ScriptedProvider.complete
        def ignore_cancel(provider, payload, *, cancel=None, on_chunk=None):
            entered.set()
            release.wait(2)
            return original(provider, payload)
        with tempfile.TemporaryDirectory() as directory, Store(directory) as store:
            service = CoreService(store)
            task_id = service.core.new("Late answer fixture")
            with patch.object(ScriptedProvider, "complete", ignore_cancel):
                service.dispatch("run", {"task_id": task_id})
                jobs = [job for job, _ in service.jobs.values()]
                try:
                    self.assertTrue(await asyncio.to_thread(entered.wait, 1))
                    service.dispatch("cancel", {"task_id": task_id})
                finally:
                    release.set()
                    await asyncio.wait_for(asyncio.gather(*jobs), 3)
            task = service.core.show(task_id)
            self.assertEqual(task["state"], "cancelled")
            self.assertIsNone(task["checkpoint_event_id"])
            self.assertEqual(task["requests"][0]["status"], "invalidated")
            self.assertTrue(any(a["reason_code"] == "stale_result" for a in task["audit"]))

    async def test_capacity_queue_does_not_charge_or_start_extra_turn(self):
        with tempfile.TemporaryDirectory() as directory, Store(directory) as store:
            service = CoreService(store)
            for number in range(MAX_ACTIVE_REQUESTS):
                task_id = service.core.new(f"Capacity fixture {number}")
                service.dispatch("run", {"task_id": task_id, "script": "slow"})
            extra = service.core.new("Must remain ready")
            try:
                result = service.dispatch("run", {"task_id": extra})
                self.assertEqual(result["state"], "queued")
                self.assertEqual(service.core.show(extra)["requests"], [])
                self.assertEqual(service.core.show(extra)["turns"], [])
            finally:
                jobs = list(service.jobs.values())
                for task_id in range(1, MAX_ACTIVE_REQUESTS + 2):
                    service.dispatch("cancel", {"task_id": task_id})
                await asyncio.wait_for(asyncio.gather(*(job for job, _ in jobs)), 3)

    async def test_request_status_stays_bound_to_attempt_after_followup_starts(self):
        with tempfile.TemporaryDirectory() as directory, Store(directory) as store:
            service = CoreService(store)
            task_id = service.core.new("Attempt observation")
            first = service.dispatch("run", {"task_id": task_id})["active_request_id"]
            await asyncio.gather(*(job for job, _ in service.jobs.values()))
            second = service.dispatch("ask", {"task_id": task_id, "question": "Follow-up"})["active_request_id"]
            try:
                result = service.core.request_status(first)
                self.assertEqual(result["request"]["status"], "accepted")
                self.assertEqual(result["task"]["active_request_id"], second)
            finally:
                await asyncio.gather(*(job for job, _ in service.jobs.values()))
