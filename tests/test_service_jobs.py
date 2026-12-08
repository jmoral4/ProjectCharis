"""Controlled async provider jobs, without sockets or live inference."""

import asyncio
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import AsyncMock, Mock, patch

from charis.provider import ScriptedProvider
from charis.ipc import PROTOCOL_VERSION, frame
from charis.service import CoreService, MAX_ACTIVE_REQUESTS
from charis.store import Store, StoreError


class ServiceJobTests(unittest.IsolatedAsyncioTestCase):
    async def test_quota_pauses_stream_and_refuses_placement_event(self):
        with tempfile.TemporaryDirectory() as root, Store(Path(root) / "state") as store:
            service = CoreService(store)
            task_id, idle = service.core.new("Stream fixture"), service.core.new("Idle fixture")
            request_id, _ = service.core.prepare(task_id, "run")
            self.assertTrue(service.core.stream(request_id, 1, "First"))
            before = service.core.show(idle)
            with patch("charis.store.MAX_DATABASE_BYTES", 1):
                self.assertFalse(service.core.stream(request_id, 2, "Second"))
                with self.assertRaisesRegex(StoreError, "capacity"):
                    service.dispatch("configure", dict(task_id=idle, provider="scripted-b", model="scripted-v1", device="local"))
            self.assertEqual(before, service.core.show(idle))
            saved = service.core.show(task_id)
            self.assertEqual((saved["state"], saved["requests"][0]["outcome"]), ("paused", "store_capacity"))
            self.assertEqual(saved["requests"][0]["stream_sequence"], 1)
            self.assertEqual(sum(event["kind"] == "stream" for event in saved["events"]), 1)

    async def test_timeout_keeps_capacity_until_worker_exits(self):
        with tempfile.TemporaryDirectory() as root, Store(Path(root) / "state") as store:
            service = CoreService(store)
            first, next_chat = service.core.new("First"), service.core.new("Next")
            draining, release = threading.Event(), threading.Event()
            def finish(provider, model, script, payload, cancel, on_chunk):
                if json.loads(payload)["objective"] == "First":
                    if cancel.wait(3):
                        draining.set()
                    release.wait(5)
                return ScriptedProvider().complete(payload)
            with patch.object(service.registry, "complete", finish):
                with patch("charis.core.CALL_SECONDS", 0.15):
                    service.dispatch("run", {"task_id": first})
                try:
                    self.assertTrue(await asyncio.to_thread(draining.wait, 2))
                    self.assertEqual(service.core.show(first)["requests"][0]["status"], "timed_out")
                    second = service.dispatch("run", {"task_id": next_chat})
                    self.assertEqual(second["admission"], "pending")
                    self.assertFalse(service.core.show(next_chat)["turns"])
                finally:
                    release.set()
                    async with asyncio.timeout(3):
                        while service.jobs:
                            await asyncio.gather(*(job for job, _ in list(service.jobs.values())))
                self.assertEqual(service.core.status(next_chat)["state"], "waiting")

    async def test_shutdown_drains_clients_before_waiting_for_server(self):
        with tempfile.TemporaryDirectory() as root, Store(Path(root) / "state") as store:
            service = CoreService(store)
            closed = asyncio.Event()
            async def client():
                try:
                    await asyncio.Event().wait()
                finally:
                    closed.set()
            client_task = asyncio.create_task(client())
            service.clients.add(client_task)
            await asyncio.sleep(0)
            server = Mock()
            server.wait_closed = AsyncMock(side_effect=closed.wait)
            loop = asyncio.get_running_loop()
            service.stop.set()
            with (patch("charis.service.prepare_socket", return_value=(Mock(), Mock())),
                  patch.object(asyncio, "start_unix_server", create=True, new=AsyncMock(return_value=server)),
                  patch.object(loop, "add_signal_handler"), patch.object(loop, "remove_signal_handler"),
                  patch("builtins.print")):
                await asyncio.wait_for(service.run(), 1)
            self.assertTrue(client_task.cancelled())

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
        with tempfile.TemporaryDirectory() as directory, Store(Path(directory) / "state") as store:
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
        loop = asyncio.get_running_loop()
        diagnostics = []
        self.addCleanup(loop.set_exception_handler, loop.get_exception_handler())
        loop.set_exception_handler(lambda _, context: diagnostics.append(context))
        with tempfile.TemporaryDirectory() as directory, Store(Path(directory) / "state") as store:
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
            self.assertEqual(diagnostics, [])

    async def test_late_provider_result_after_cancel_is_discarded(self):
        release = threading.Event()
        entered = threading.Event()
        original = ScriptedProvider.complete
        def ignore_cancel(provider, payload, *, cancel=None, on_chunk=None):
            entered.set()
            release.wait(2)
            return original(provider, payload)
        with tempfile.TemporaryDirectory() as directory, Store(Path(directory) / "state") as store:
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
        with tempfile.TemporaryDirectory() as directory, Store(Path(directory) / "state") as store:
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
        with tempfile.TemporaryDirectory() as directory, Store(Path(directory) / "state") as store:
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
