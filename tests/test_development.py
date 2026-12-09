"""Free-form disposable testing never gives a regular chat remote access."""
import asyncio
import json
import os
import subprocess
import unittest

from charis import release, windows_contained as cpu
from charis.errors import StoreError
from charis.relay_protocol import message
from charis.service import validate_command
from tests import test_disclosure, test_mesh


class DevelopmentTests(unittest.IsolatedAsyncioTestCase):
    paired = test_mesh.MeshTests.paired
    asyncTearDown = test_mesh.MeshTests.asyncTearDown

    async def asyncSetUp(self):
        await test_disclosure.DisclosureTests.asyncSetUp(self)
        self.args = dict(self.host, model=cpu.MODEL, objective="Invent a synthetic test planet.",
                         store_id=self.dispatch("ping", {})["store_id"])

    def create(self, **changes):
        command = dict(v=2, command="new_development", args={**self.args, **changes})
        return self.dispatch(*validate_command(command))

    async def finish(self, task, question=None):
        args = {} if question is None else {"question": question}
        result = self.dispatch("run" if question is None else "development_ask", dict(args, task_id=task))
        rid = result["request_id"]
        await test_mesh.until(lambda: rid not in self.service.jobs)
        self.assertEqual(self.service.core._request(rid)["status"], "accepted")
        self.assertEqual(self.grants.preview(rid)["state"], "consumed")
        self.assertEqual(self.service.core.db.execute(
            "SELECT count(*) FROM audit WHERE request_id=? AND reason_code='development_chat'",
            (rid,)).fetchone()[0], 1)

    async def test_chat_scoped_followups_and_unrelated_sessions(self):
        before = release.APPROVED
        first = self.create()
        self.assertTrue(self.dispatch("chat", {"task_id": first})["development_active"])
        await self.finish(first)
        with self.assertRaises(StoreError):
            self.dispatch("ask", {"task_id": first, "question": "ordinary input"})
        await self.finish(first, "Invent a different town. ☀")
        second = self.create(objective="Another unrelated test")
        await self.finish(second)
        self.assertEqual(len(self.adapter.received), 3)
        a, b, c = [json.loads(frame["payload"]) for frame in self.frames]
        self.assertEqual(a["objective"], self.args["objective"])
        self.assertEqual(b["input"], "Invent a different town. ☀")
        self.assertEqual(b["checkpoint"]["text"], "42")
        self.assertNotIn(a["objective"], json.dumps(c))
        self.assertIsNone(c["checkpoint"])
        self.assertFalse(self.grants.hosts or self.grants.private or self.grants.pins)
        self.assertIs(release.APPROVED, before)
        ordinary = self.dispatch("new", {"objective": "Regular chat stays local"})
        with self.assertRaises(StoreError):
            self.dispatch("configure", dict(task_id=ordinary, **self.placement))
        with self.assertRaises(StoreError):
            self.dispatch("development_ask", {"task_id": ordinary, "question": "cross-chat input"})
        demo = self.dispatch("new_demo", {"fixture_id": "containment"})
        with self.assertRaises(StoreError):
            self.dispatch("ask", {"task_id": demo, "question": "free form"})
        with self.assertRaises(StoreError):
            self.dispatch("new_demo", {"fixture_id": "development-v1"})
        self.assertEqual(len(self.frames), 3)

    async def test_stale_or_forged_target_cannot_create_or_convert(self):
        for bad in ({"store_id": "0"*32}, {"fingerprint": "0"*64}, {"device": "0"*32},
                    {"runtime": "b"*64}, {"model": "substitute"}, {"task_id": 1},
                    {"role": "reviewer"}, {"objective": " "}, {"runtime": None}):
            with self.subTest(bad=bad), self.assertRaises(StoreError):
                self.create(**bad)
        self.assertFalse(self.dispatch("status", {}))
        task = self.create()
        for command in ("configure", "configure_reviewer"):
            with self.assertRaises(StoreError):
                self.dispatch(command, dict(task_id=task, device="local", model="scripted-v1", provider="scripted"))
        self.assertFalse(self.frames or self.adapter.received)

    async def test_reconnect_does_not_inherit_chat(self):
        task = self.create()
        await self.finish(task)
        self.service.mesh.peers[self.device].writer.transport.abort()
        await asyncio.gather(self.tasks[0], return_exceptions=True)
        await test_mesh.until(lambda: self.device not in self.service.mesh.device_slots)
        self.tasks.append(asyncio.create_task(self.relay.session()))
        await test_mesh.until(lambda: self.service.registry.entries[self.placement["provider"]]["ready"])
        new = self.create()
        self.assertFalse(self.dispatch("chat", {"task_id": task})["development_active"])
        with self.assertRaises(StoreError):
            self.dispatch("development_ask", {"task_id": task, "question": "Must not cross"})
        await self.finish(new)
        self.assertEqual(len(self.frames), 2)
        self.assertIsNone(json.loads(self.frames[-1]["payload"])["checkpoint"])

    async def test_runtime_drift_and_return_do_not_restore_grant(self):
        task = self.create()
        # Age the initial inventory out of the two-reports-per-window limit.
        self.service.mesh.reports[self.device, "inventory"][0] -= 60
        for revision, runtime in enumerate(("b"*64, self.host["runtime"]), 2):
            await self.relay.send(message("managed_inventory", revision=revision, model=cpu.MODEL,
                                          ready=True, loaded=False, roles=["answer"], runtime=runtime,
                                          context_tokens=8192))
            await test_mesh.until(lambda: self.service.mesh.peers[self.device].runtime == runtime)
        with self.assertRaises(StoreError):
            self.dispatch("run", {"task_id": task})
        self.assertFalse(self.frames or self.service.core.show(task)["requests"])

    async def test_withdraw_during_runtime_check_stops_delivery_and_queue(self):
        task = self.create()
        self.adapter.release.clear()
        rid = self.dispatch("run", {"task_id": task})["request_id"]
        await test_mesh.until(self.adapter.checked.is_set)
        self.dispatch("development_ask", {"task_id": task, "question": "Queued canary"})
        self.dispatch("untrust_host", {"device": self.device})
        self.adapter.release.set()
        await test_mesh.until(lambda: rid not in self.service.jobs)
        self.assertEqual(self.grants.preview(rid)["state"], "invalidated")
        self.assertFalse(self.frames or self.adapter.received)
        self.assertFalse(self.service.core.accept_response(rid, cpu.answer({"request_id": rid}, b"late")))
        self.assertEqual(self.service.core.status(task)["queued_count"], 0)

    @unittest.skipUnless(os.environ.get("CHARIS_DESKTOP_CHECKS"), "opt-in compiled macOS Desktop checks")
    async def test_native_development_composer(self):
        service = asyncio.create_task(self.service.run())
        try:
            await test_mesh.until(self.service.path.exists)
            result = await asyncio.to_thread(subprocess.run,
                [os.environ["CHARIS_DESKTOP_CHECKS"], "--development-fixture"],
                input=f"{self.state}\n{self.host['fingerprint']}\n", text=True,
                capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr[:500])
            self.assertEqual(result.stdout.strip(), "Development fixture passed")
            self.assertEqual(len(self.frames), 2)
            self.assertNotIn("UNRELATED_DRAFT", json.dumps(self.frames))
            self.assertEqual(json.loads(self.frames[1]["payload"])["input"], "Now invent a lake.")
        finally:
            self.service.stop.set()
            await service
