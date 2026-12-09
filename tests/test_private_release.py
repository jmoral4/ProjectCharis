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

    def assert_no_delivery(self):
        self.assertFalse(self.frames)
        self.assertFalse(self.adapter.received)
        self.assertFalse(self.service.core.db.execute(
            "SELECT 1 FROM requests WHERE task_id=? AND status='accepted'", (self.task,)).fetchone())

    def assert_late_denied(self, rid):
        core = self.service.core
        checkpoint = core.store.task(self.task)["checkpoint_event_id"]
        reply = fixture.cpu.answer({"request_id": rid}, b"late")
        self.assertFalse(core.accept_response(rid, reply))
        self.assertEqual(core.store.task(self.task)["checkpoint_event_id"], checkpoint)
        self.assertFalse(any(e["kind"] == "answered" for e in core.show(self.task)["events"]))
        self.assert_no_delivery()

    async def test_malformed_release_records_deny_without_breaking_core(self):
        for records in (None, (None,), (self.record, {}), (replace(self.record, expires=True),),
                        (replace(self.record, qualified_at=1.5),), (replace(self.record, report=None),)):
            with self.subTest(records=records), patch.object(release, "APPROVED", records):
                with self.assertRaises(StoreError):
                    self.dispatch("pin_private", self.args)
                self.assertFalse(self.grants.private)
                self.assertEqual(self.dispatch("ping", {})["service"], "charis-core")
                self.assert_no_delivery()

    async def test_changed_outbound_payload_after_receipt_never_reaches_tls_peer(self):
        args = await self.pending()
        rid = args["request_id"]
        peer = self.service.mesh.peers[self.device]
        send = peer.send
        substituted = []

        async def substitute(value, **options):
            if value["kind"] == "bound_dispatch":
                changed = value["payload"].replace("SYNTHETIC_RELEASE_CANARY", "OTHER_SYNTHETIC_CANARY")
                self.assertNotEqual(changed, value["payload"])
                substituted.append(True)
                value = dict(value, payload=changed)
            await send(value, **options)

        peer.send = substitute
        self.dispatch("approve_private", args)
        await test_mesh.until(lambda: rid not in self.service.jobs)
        self.assertEqual(substituted, [True])
        self.assertTrue(self.adapter.checked.is_set())
        self.assert_no_delivery()
        self.assertEqual(self.grants.preview(rid)["state"], "invalidated")
        self.assert_late_denied(rid)

    async def test_expiry_at_owner_approval_leaves_no_grant(self):
        args = await self.pending()
        rid = args["request_id"]
        with patch.object(release, "time", Mock(time=lambda: self.record.expires)):
            with self.assertRaisesRegex(StoreError, "No current reviewed"):
                self.dispatch("approve_private", args)
        self.assertFalse(self.service.core.db.execute(
            "SELECT 1 FROM disclosures WHERE request_id=?", (rid,)).fetchone())
        self.dispatch("cancel", {"task_id": self.task})
        await test_mesh.until(lambda: rid not in self.service.jobs)
        self.assertFalse(self.adapter.checked.is_set())
        self.assert_late_denied(rid)

    async def test_matching_runtime_on_second_authenticated_host_cannot_borrow_authority(self):
        self.qualify()
        path, joined, _ = await self.paired("second")
        other = fixture.Relay(path, self.vault)
        self.relays.append(other)
        other.adapter = fixture.Adapter()
        other.config["model"] = fixture.cpu.MODEL
        self.tasks.append(asyncio.create_task(other.session()))
        device = joined["device"]
        provider = "relay:" + device
        await test_mesh.until(lambda: self.service.registry.entries.get(provider, {}).get("ready"))
        host = dict(device=device, fingerprint=joined["fingerprint"], runtime=fixture.DIGEST)
        decision = self.dispatch("trust_host", host)["host_decision"]
        self.dispatch("pin_runtime", dict(host, role="answer"))
        for args in (dict(self.args, device=device),
                     dict(self.args, **host),
                     dict(self.args, device=device, host_decision=decision)):
            with self.assertRaises(StoreError):
                self.dispatch("pin_private", args)
        with self.assertRaises(StoreError):
            self.dispatch("configure", dict(self.configure, device=device, provider=provider))
        self.assertEqual(self.service.core.chat(self.task)["session"]["device"], self.device)
        self.assertFalse(other.adapter.checked.is_set() or other.adapter.received)
        self.assert_no_delivery()

    async def test_expiry_inside_approval_transaction_cannot_start_verification(self):
        args = await self.pending()
        rid = args["request_id"]
        audit = self.service.core.store.audit
        def expire(*values, **kwargs):
            audit(*values, **kwargs)
            if values[3] == "private_answer_approved":
                self.enterContext(patch.object(release, "time", Mock(time=lambda: self.record.expires)))
        self.enterContext(patch.object(self.service.core.store, "audit", expire))
        self.dispatch("approve_private", args)
        await test_mesh.until(lambda: rid not in self.service.jobs)
        self.assertEqual(self.grants.preview(rid)["state"], "invalidated")
        self.assertFalse(self.adapter.checked.is_set())
        self.assert_late_denied(rid)

    async def test_release_time_bounds_are_exact(self):
        now = int(time.time())
        maximum = replace(self.record, qualified_at=now, expires=now + 7 * 86400)
        with patch.object(release, "time", Mock(time=lambda: now)):
            with patch.object(release, "APPROVED", (maximum,)):
                self.assertEqual(release.require_release(fixture.DIGEST, REPORT), maximum)
            for record in (replace(maximum, expires=maximum.expires + 1),
                           replace(maximum, qualified_at=now + 1),
                           replace(maximum, qualified_at=now - 1, expires=now)):
                with patch.object(release, "APPROVED", (record,)), self.assertRaises(StoreError):
                    self.dispatch("pin_private", self.args)
        self.assert_no_delivery()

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
        self.assertFalse(self.grants.private or self.adapter.checked.is_set())
        self.assert_no_delivery()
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
        self.assertFalse(self.service.core.show(self.task)["queue"])
        self.assert_no_delivery()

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
        self.assertFalse(self.service.core.show(self.task)["requests"])
        self.assert_no_delivery()

    async def test_runtime_release_removed_while_waiting_for_receipt(self):
        self.adapter.release.clear()
        args = await self.pending()
        self.dispatch("approve_private", args)
        await test_mesh.until(self.adapter.checked.is_set)
        with patch.object(release, "APPROVED", ()):
            self.adapter.release.set()
            await test_mesh.until(lambda: args["request_id"] not in self.service.jobs)
        self.assert_late_denied(args["request_id"])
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
        self.assert_late_denied(args["request_id"])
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
