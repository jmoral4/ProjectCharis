"""Only synthetic canaries. The production registry is never populated by IPC."""
import asyncio
from dataclasses import replace
import time
import unittest
from unittest.mock import Mock, patch

from charis import release
from charis.client import call
from charis.errors import StoreError
from charis.service import validate_command
from tests import test_disclosure as fixture, test_mesh
from tests.service_helpers import requires_owner_socket

REPORT = "b" * 64


class PrivateReleaseTests(unittest.IsolatedAsyncioTestCase):
    asyncTearDown = fixture.DisclosureTests.asyncTearDown
    paired = fixture.DisclosureTests.paired

    async def asyncSetUp(self):
        await fixture.DisclosureTests.asyncSetUp(self)
        now = int(time.time())
        self.record = release.Release(fixture.DIGEST, REPORT, now - 60, now + 3600)
        self.enterContext(patch.object(release, "sys", Mock(platform="darwin")))
        self.decision = self.dispatch("trust_host", self.host)["host_decision"]
        self.args = dict(self.host, report=REPORT, host_decision=self.decision)
        self.task = self.service.core.new("SYNTHETIC_RELEASE_CANARY")
        self.configure = dict(task_id=self.task, **self.placement)

    def qualify(self):
        self.enterContext(patch.object(release, "APPROVED", (self.record,)))
        self.dispatch("pin_private", self.args)
        self.dispatch("configure", self.configure)
        status = self.dispatch("host_status", {"device": self.device})
        self.assertFalse(status["synthetic_only"])
        self.assertEqual(status["report"], REPORT)

    async def pending(self):
        self.qualify()
        rid = self.dispatch("run", {"task_id": self.task})["request_id"]
        await test_mesh.until(lambda: rid in self.grants.pending)
        item = self.grants.preview(rid)
        self.assertIs(item["synthetic_only"], False)
        self.assertEqual(item["report"], REPORT)
        self.assertEqual(item["host_decision"], self.decision)
        self.assertIn("SYNTHETIC_RELEASE_CANARY", item["payload"])
        return dict(request_id=rid, scope=item["scope"])

    async def test_unknown_expired_ambiguous_or_self_asserted_evidence_never_charges(self):
        self.dispatch("pin_runtime", self.pin)
        self.service.registry.entries[self.placement["provider"]].update(
            synthetic_only=False, containment="verified", report=REPORT)
        now = int(time.time())
        for records in ((), (self.record, self.record), (replace(self.record, expires=now),),
                        (replace(self.record, qualified_at=now+100),),
                        (replace(self.record, expires=now+8*86400),),
                        (replace(self.record, runtime="c"*64),), (replace(self.record, report="d"*64),)):
            with patch.object(release, "APPROVED", records):
                with self.assertRaises(StoreError):
                    self.dispatch("pin_private", self.args)
                with self.assertRaises(StoreError):
                    self.dispatch("configure", self.configure)
        for extra in ({"approved": True}, {"report": "XYZ"}, {"host_decision": None}, {"role": "reviewer"}):
            with self.assertRaises(StoreError):
                validate_command(dict(v=2, command="pin_private", args={**self.args, **extra}))
        self.assertFalse(self.grants.private or self.frames or self.adapter.checked.is_set())
        self.assertFalse(self.service.core.show(self.task)["requests"])

    async def test_answer_only_matching_host_and_explicit_private_approval(self):
        with patch.object(release, "APPROVED", (self.record,)):
            for key in ("host_decision", "fingerprint", "device", "runtime", "report"):
                with self.assertRaises(StoreError):
                    self.dispatch("pin_private", {**self.args, key: "0" * len(self.args[key])})
        args = await self.pending()
        with self.assertRaises(StoreError):
            self.dispatch("approve_disclosure", args)
        with self.assertRaises(StoreError):
            self.dispatch("approve_private", dict(args, scope="0"*64))
        self.assertFalse(self.adapter.checked.is_set() or self.frames)
        self.dispatch("approve_private", args)
        with self.assertRaises(StoreError):
            self.dispatch("approve_private", args)
        await test_mesh.until(lambda: args["request_id"] not in self.service.jobs)
        self.assertEqual(len(self.frames), 1)
        self.assertEqual(len(self.adapter.received), 1)
        self.assertEqual(self.service.core.status(self.task)["state"], "waiting")

    async def test_synthetic_repin_and_review_roles_deny_before_charge(self):
        self.qualify()
        self.dispatch("pin_runtime", dict(self.pin, role="reviewer"))
        chat = self.service.core.chat(self.task)
        for role in ("reviewer", "main"):
            with self.assertRaises(StoreError):
                self.service.resolve_placement(chat, self.placement, role=role)
        self.dispatch("pin_runtime", self.pin)
        with self.assertRaises(StoreError):
            self.dispatch("run", {"task_id": self.task})
        self.assertFalse(self.service.core.show(self.task)["queue"] or self.frames)

    async def test_reconnect_loses_private_authority(self):
        self.qualify()
        old = self.service.mesh.peers[self.device]
        old.writer.transport.abort()
        await asyncio.gather(self.tasks[0], return_exceptions=True)
        await test_mesh.until(lambda: self.device not in self.service.mesh.device_slots)
        self.tasks.append(asyncio.create_task(self.relay.session()))
        await test_mesh.until(lambda: self.service.registry.entries[self.placement["provider"]]["ready"])
        self.assertFalse(self.grants.private)
        with self.assertRaises(StoreError):
            self.dispatch("pin_private", self.args)
        with self.assertRaises(StoreError):
            self.dispatch("run", {"task_id": self.task})
        self.assertFalse(self.frames or self.service.core.show(self.task)["requests"])

    async def test_runtime_release_removed_while_waiting_for_receipt(self):
        self.adapter.release.clear()
        args = await self.pending()
        self.dispatch("approve_private", args)
        await test_mesh.until(self.adapter.checked.is_set)
        with patch.object(release, "APPROVED", ()):
            self.adapter.release.set()
            await test_mesh.until(lambda: args["request_id"] not in self.service.jobs)
        self.assertFalse(self.frames or self.adapter.received)
        self.assertEqual(self.grants.preview(args["request_id"])["state"], "invalidated")

    async def test_release_expiry_during_commit_never_writes_material(self):
        args = await self.pending()
        original = self.grants.consume
        def expire(*values):
            original(*values)
            self.enterContext(patch.object(release, "time", Mock(time=lambda: self.record.expires)))
        self.enterContext(patch.object(self.grants, "consume", expire))
        self.dispatch("approve_private", args)
        await test_mesh.until(lambda: args["request_id"] not in self.service.jobs)
        self.assertFalse(self.frames or self.adapter.received)
        self.assertEqual(self.grants.preview(args["request_id"])["state"], "consumed")

    @requires_owner_socket
    async def test_owner_socket_regular_canary(self):
        self.enterContext(patch.object(release, "APPROVED", (self.record,)))
        service = asyncio.create_task(self.service.run())
        async def owner(command, **args):
            return await asyncio.to_thread(call, self.state, command, args)
        try:
            await test_mesh.until(self.service.path.exists)
            await owner("pin_private", **self.args)
            await owner("configure", **self.configure)
            rid = (await owner("run", task_id=self.task))["request_id"]
            await test_mesh.until(lambda: rid in self.grants.pending)
            item = await owner("disclosure", request_id=rid)
            self.assertFalse(item["synthetic_only"])
            self.assertEqual(item["report"], REPORT)
            await owner("approve_private", request_id=rid, scope=item["scope"])
            await test_mesh.until(lambda: rid not in self.service.jobs)
            self.assertEqual(len(self.adapter.received), 1)
            self.assertEqual((await owner("status", task_id=self.task))["state"], "waiting")
        finally:
            self.service.stop.set()
            await service
