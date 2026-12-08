import asyncio
import tempfile
import json
from pathlib import Path
from unittest.mock import patch
import unittest

from charis.service import CoreService
from charis.store import Store, StoreError
from charis.core import Core
from charis.provider import ScriptedProvider


class ConcurrentChatTests(unittest.IsolatedAsyncioTestCase):
    async def finish(self, service):
        while service.jobs:
            await asyncio.gather(*(job for job, _ in list(service.jobs.values())))

    async def test_two_providers_stream_and_same_provider_queues_without_charge(self):
        with tempfile.TemporaryDirectory() as directory, Store(Path(directory) / "state") as store:
            service = CoreService(store)
            first, second, third = [service.core.new(text) for text in ("FIRST_ONLY", "SECOND_ONLY", "THIRD_ONLY")]
            service.dispatch("configure", {"task_id": second, "provider": "scripted-b", "model": "scripted-v1", "device": "local"})
            service.dispatch("run", {"task_id": first, "script": "slow"})
            service.dispatch("run", {"task_id": second, "script": "slow"})
            queued = service.dispatch("run", {"task_id": third, "script": "slow"})
            try:
                self.assertEqual(queued["state"], "queued")
                self.assertEqual(service.core.show(third)["requests"], [])
                await asyncio.sleep(0.6)
                for task_id in (first, second):
                    self.assertTrue(any(e["kind"] == "stream" for e in service.core.events(task_id)["events"]))
                service.dispatch("cancel", {"task_id": first})
                self.assertEqual(service.core.status(second)["state"], "running")
                await self.finish(service)
                self.assertEqual(service.core.status(second)["state"], "waiting")
                self.assertEqual(service.core.status(third)["state"], "waiting")
            finally:
                for task_id in (first, second, third):
                    service.dispatch("cancel", {"task_id": task_id})
                await self.finish(service)

    async def test_followup_queue_serializes_turns(self):
        with tempfile.TemporaryDirectory() as directory, Store(Path(directory) / "state") as store:
            service = CoreService(store)
            task_id = service.core.new("First turn")
            service.dispatch("run", {"task_id": task_id, "script": "slow"})
            service.dispatch("ask", {"task_id": task_id, "question": "Second turn"})
            service.dispatch("ask", {"task_id": task_id, "question": "Third turn"})
            await self.finish(service)
            task = service.core.show(task_id)
            self.assertEqual([t["input"] for t in task["turns"]], ["First turn", "Second turn", "Third turn"])
            self.assertEqual([r["status"] for r in task["requests"]], ["accepted"] * 3)

    async def test_recovery_interrupts_unspent_queue_until_explicit_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            with Store(Path(directory) / "state") as store:
                core = Core(store)
                task_id = core.new("Queued restart fixture")
                queue_id = core.enqueue(task_id, "run")
            with Store(Path(directory) / "state") as store:
                service = CoreService(store)
                saved = service.core.show(task_id)
                self.assertEqual(saved["queue"][0]["state"], "interrupted")
                self.assertEqual(saved["turns"], [])
                self.assertEqual(saved["requests"], [])
                await service.refresh_inventory()
                self.assertFalse(service.jobs)
                service.dispatch("retry_queue", {"queue_id": queue_id})
                await self.finish(service)
                self.assertEqual(service.core.status(task_id)["state"], "waiting")
                self.assertEqual(service.core.show(task_id)["queue"][0]["reason"], "retried")
                from charis.store import StoreError
                with self.assertRaises(StoreError): service.dispatch("retry_queue", {"queue_id": queue_id})

    async def test_provider_inputs_are_isolated_and_checkpoint_is_chat_scoped(self):
        captures = []
        original = ScriptedProvider.complete
        def record(provider, payload, **kwargs):
            captures.append(json.loads(payload))
            return original(provider, payload, **kwargs)
        with tempfile.TemporaryDirectory() as directory, Store(Path(directory) / "state") as store:
            service = CoreService(store)
            first, second = service.core.new("FIRST_PRIVATE_MARKER"), service.core.new("SECOND_PRIVATE_MARKER")
            service.dispatch("configure", {"task_id": second, "provider": "scripted-b", "model": "scripted-v1", "device": "local"})
            with patch.object(ScriptedProvider, "complete", record):
                service.dispatch("run", {"task_id": first})
                service.dispatch("run", {"task_id": second})
                service.dispatch("ask", {"task_id": first, "question": "FIRST_FOLLOWUP"})
                await self.finish(service)
            self.assertEqual(len(captures), 3)
            for payload in captures:
                other = "SECOND_PRIVATE_MARKER" if payload["objective"] == "FIRST_PRIVATE_MARKER" else "FIRST_PRIVATE_MARKER"
                self.assertNotIn(other, json.dumps(payload))
            self.assertIsNotNone(next(p for p in captures if p["input"] == "FIRST_FOLLOWUP")["checkpoint"])

    async def test_cancel_drops_queued_followups_without_charges(self):
        with tempfile.TemporaryDirectory() as directory, Store(Path(directory) / "state") as store:
            service = CoreService(store)
            task_id = service.core.new("Cancel fixture")
            service.dispatch("run", {"task_id": task_id, "script": "slow"})
            service.dispatch("ask", {"task_id": task_id, "question": "Must never dispatch"})
            service.dispatch("cancel", {"task_id": task_id})
            await self.finish(service)
            task = service.core.show(task_id)
            self.assertEqual(len(task["requests"]), 1)
            self.assertEqual(task["queue"][-1]["state"], "cancelled")
            self.assertEqual(task["turns"][0]["remaining_calls"], 11)

    async def test_withdraw_pending_followup_unlocks_recovery_on_another_provider(self):
        with tempfile.TemporaryDirectory() as directory, Store(Path(directory) / "state") as store:
            service = CoreService(store)
            task_id = service.core.new("Recover this chat")
            service.dispatch("run", {"task_id": task_id, "script": "fail"})
            pending = service.dispatch("ask", {"task_id": task_id, "question": "Do not move this question"})
            other = service.dispatch("ask", {"task_id": task_id, "question": "Keep this until I withdraw it"})
            service.registry.entries["scripted"]["ready"] = False
            await self.finish(service)
            self.assertEqual(service.core.status(task_id)["state"], "paused")
            placement = {"task_id": task_id, "provider": "scripted-b", "model": "scripted-v1", "device": "local"}
            with self.assertRaises(StoreError):
                service.dispatch("configure", placement)
            queue = {"queue_id": pending["queue_id"]}
            result = service.dispatch("withdraw_queue", queue)
            self.assertEqual((result["queue"]["state"], result["queue"]["reason"]), ("cancelled", "owner_withdrew"))
            self.assertEqual(result["task"]["remaining_calls"], 11)
            self.assertEqual(service.core.queue_status(other["queue_id"])["queue"]["state"], "pending")
            with self.assertRaises(StoreError):
                service.dispatch("withdraw_queue", queue)
            service.dispatch("withdraw_queue", {"queue_id": other["queue_id"]})
            service.dispatch("configure", placement)
            service.dispatch("resume", {"task_id": task_id})
            await self.finish(service)
            saved = service.core.show(task_id)
            self.assertEqual(saved["state"], "waiting")
            self.assertEqual([r["provider"] for r in saved["requests"]], ["scripted", "scripted-b"])
            self.assertEqual(len(saved["turns"]), 1)

    async def test_queue_boundary_rejects_seventeenth_pending_question(self):
        with tempfile.TemporaryDirectory() as directory, Store(Path(directory) / "state") as store:
            service = CoreService(store)
            task_id = service.core.new("Queue limit fixture")
            service.dispatch("run", {"task_id": task_id, "script": "slow"})
            try:
                for number in range(16):
                    service.dispatch("ask", {"task_id": task_id, "question": f"Synthetic queued question {number}"})
                before = service.core.show(task_id)
                with self.assertRaises(StoreError):
                    service.dispatch("ask", {"task_id": task_id, "question": "One too many"})
                self.assertEqual(service.core.show(task_id), before)
                self.assertEqual(service.core.status(task_id)["queued_count"], 16)
                self.assertEqual(len(before["requests"]), 1)
            finally:
                service.dispatch("cancel", {"task_id": task_id}); await self.finish(service)

    async def test_full_followup_queue_allows_one_recovery_then_drains(self):
        with tempfile.TemporaryDirectory() as directory, Store(Path(directory) / "state") as store:
            service = CoreService(store)
            task_id = service.core.new("Full queue recovery")
            service.dispatch("run", {"task_id": task_id, "script": "fail"})
            for number in range(16):
                service.dispatch("ask", {"task_id": task_id, "question": f"Follow-up {number}"})
            await self.finish(service)
            self.assertEqual(service.core.status(task_id)["state"], "paused")
            blocker = service.core.new("Hold provider slot")
            service.dispatch("run", {"task_id": blocker})
            recovery = service.dispatch("resume", {"task_id": task_id})
            self.assertEqual(recovery["admission"], "pending")
            self.assertEqual(recovery["queued_count"], 17)
            with self.assertRaises(StoreError):
                service.dispatch("resume", {"task_id": task_id})
            await self.finish(service)
            saved = service.core.show(task_id)
            self.assertEqual(saved["state"], "waiting")
            self.assertEqual([t["input"] for t in saved["turns"]][1:],
                             [f"Follow-up {n}" for n in range(16)])
            self.assertEqual(service.core.status(task_id)["queued_count"], 0)

    async def test_stream_byte_and_sequence_limits_preserve_last_valid_chunk(self):
        with tempfile.TemporaryDirectory() as directory, Store(Path(directory) / "state") as store:
            core = Core(store)
            task_id = core.new("Stream bounds")
            request, _ = core.prepare(task_id, "run")
            self.assertTrue(core.stream(request, 1, "x" * 65536))
            before = core.show(task_id)
            for sequence, text in ((2, "x"), (1, ""), (3, "")):
                with self.assertRaises(StoreError): core.stream(request, sequence, text)
                self.assertEqual(core.show(task_id), before)
            core.cancel(task_id)
            self.assertFalse(core.stream(request, 2, "late"))


if __name__ == "__main__":
    unittest.main()
