"""Exercise the real owner handlers, SQLite, mutually authenticated Mesh and Relay."""
import asyncio
from dataclasses import replace
import json
import threading
import unittest
from unittest.mock import Mock, call, patch

from charis import windows_contained as cpu
from charis.core import Core
from charis.errors import StoreError
from charis.provider import ProviderError
from charis.relay import Relay
from charis.relay_protocol import message, validate
from charis.service import validate_command
from tests import test_mesh
from tests.service_helpers import requires_owner_socket

DIGEST = "a" * 64


class Adapter(cpu.Contained):
    def __init__(self):
        self.received = []
        self.checked = threading.Event()
        self.release = threading.Event()
        self.release.set()
        self.reject = False

    def inventory(self):
        return True, 8192

    def runtime_digest(self):
        return DIGEST

    def verify_binding(self, expected, cancel, *, request_id):
        self.checked.set()
        if not self.release.wait(3) or self.reject or expected != DIGEST:
            raise ProviderError("Binding changed")

    def complete_bound(self, payload, *, expected, **kwargs):
        self.received.append((payload, expected))
        request = json.loads(payload)
        if request["input"].startswith("Synthetic exercise. Count"):
            kwargs["on_chunk"]("1")
            kwargs["cancel"].wait(5)
            raise ProviderError("Interrupted")
        raw = b"42"
        if "work" in request:
            raw = json.dumps({"op": "answer", "text": "Missing expiry check",
                              "refs": [request["work"]["excerpt"]["ref"]]}).encode()
        return cpu.answer(request, raw)

    def cancel(self, request_id):
        self.release.set()


class DisclosureTests(unittest.IsolatedAsyncioTestCase):
    asyncTearDown = test_mesh.MeshTests.asyncTearDown
    paired = test_mesh.MeshTests.paired

    async def asyncSetUp(self):
        await test_mesh.MeshTests.asyncSetUp(self)
        path, response, _ = await self.paired()
        self.device = response["device"]
        self.pin = dict(device=self.device, fingerprint=response["fingerprint"], runtime=DIGEST, role="answer")
        self.placement = dict(device=self.device, model=cpu.MODEL, provider="relay:" + self.device)
        relay = self.relay = Relay(path, self.vault)
        self.relays.append(relay)
        relay.adapter = self.adapter = Adapter()
        relay.config["model"] = cpu.MODEL
        self.frames = []
        from charis import relay
        original = relay.read

        async def observe(*args, **kwargs):
            value = await original(*args, **kwargs)
            if "payload" in value:
                self.frames.append(value)
            return value
        self.enterContext(patch.object(relay, "read", observe))
        self.tasks.append(asyncio.create_task(self.relay.session()))
        await test_mesh.until(lambda: self.placement["provider"] in self.service.registry.entries)
        self.dispatch = self.service.dispatch
        self.grants = self.service.mesh.disclosures
        self.host = {key: self.pin[key] for key in ("device", "fingerprint", "runtime")}

    async def test_pairing_and_runtime_pin_do_not_establish_host_trust(self):
        self.dispatch("pin_runtime", self.pin)
        task = self.dispatch("new_demo", {"fixture_id": "containment"})
        self.dispatch("configure", dict(task_id=task, **self.placement))
        for key in ("fingerprint", "runtime", "device"):
            with self.assertRaises(StoreError):
                self.dispatch("trust_host", {**self.host, key: "0" * 64})
        with self.assertRaisesRegex(StoreError, "host trust"):
            self.dispatch("run", {"task_id": task})
        saved = self.service.core.show(task)
        self.assertFalse(saved["queue"] or saved["requests"] or saved["turns"])
        self.assertFalse(self.frames or self.adapter.checked.is_set())

    async def test_withdraw_host_during_receipt_invalidates_queued_and_active(self):
        self.adapter.release.clear()
        task, rid, item = await self.start()
        self.assertEqual(item["host_decision"], self.grants.hosts[self.device].decision)
        with self.assertRaises(StoreError):
            self.dispatch("trust_host", self.host)
        self.grants.approve(rid, item["scope"])
        await test_mesh.until(self.adapter.checked.is_set)
        queued = self.dispatch("new_demo", {"fixture_id": "containment"})
        self.dispatch("configure", dict(task_id=queued, **self.placement))
        self.assertEqual(self.dispatch("run", {"task_id": queued})["admission"], "pending")
        self.dispatch("untrust_host", {"device": self.device})
        self.adapter.release.set()
        await test_mesh.until(lambda: rid not in self.service.jobs)
        self.assertEqual(self.service.core._request(rid)["status"], "invalidated")
        self.assertEqual(self.service.core.status(task)["state"], "paused")
        self.assertEqual(self.grants.preview(rid)["state"], "invalidated")
        saved = self.service.core.show(queued)
        self.assertEqual(saved["queue"][0]["reason"], "host_trust_removed")
        self.assertFalse(saved["requests"] or self.frames or self.adapter.received)
        self.assertFalse(self.grants.hosts or self.grants.pins)
        self.assertEqual(self.service.mesh.allowed(self.device)["state"], "approved")

    async def test_withdraw_after_delivery_rejects_late_answer_and_keeps_checkpoint(self):
        task, first, item = await self.start()
        self.grants.approve(first, item["scope"])
        await test_mesh.until(lambda: first not in self.service.jobs)
        core = self.service.core
        checkpoint = core.store.task(task)["checkpoint_event_id"]
        self.assertIsNotNone(checkpoint)
        rid = self.dispatch("demo_ask", {"task_id": task, "question_index": 0})["request_id"]
        await test_mesh.until(lambda: rid in self.grants.pending)
        preview = self.grants.preview(rid)
        self.grants.approve(rid, preview["scope"])
        await test_mesh.until(lambda: core._request(rid)["stream_sequence"] > 0)
        self.dispatch("untrust_host", {"device": self.device})
        await test_mesh.until(lambda: rid not in self.service.jobs)
        self.assertNotIn(self.device, self.service.mesh.peers)
        self.assertEqual(core._request(rid)["outcome"], "host_trust_removed")
        self.assertEqual(self.grants.preview(rid)["state"], "consumed")
        self.assertFalse(core.accept_response(rid, cpu.answer(json.loads(preview["payload"]), b"late")))
        self.assertEqual(core.store.task(task)["checkpoint_event_id"], checkpoint)
        self.assertEqual(core.status(task)["state"], "paused")
        self.assertEqual(len(self.frames), 2)

    async def test_expiry_after_grant_commit_still_blocks_bytes(self):
        task, rid, item = await self.start()
        consume = self.grants.consume
        def expire(*args):
            consume(*args)
            self.grants.hosts[self.device] = replace(self.grants.hosts[self.device], expires=0)
        self.enterContext(patch.object(self.grants, "consume", expire))
        self.grants.approve(rid, item["scope"])
        await test_mesh.until(lambda: rid not in self.service.jobs)
        self.assertEqual(self.grants.preview(rid)["state"], "consumed")
        self.assertFalse(self.frames or self.adapter.received)

    async def test_host_status_and_sleep_expiry_before_approval(self):
        task, rid, item = await self.start()
        lookup = {"device": self.device}
        status = self.dispatch("host_status", lookup)
        self.assertTrue(status["trusted"] and status["synthetic_only"])
        self.assertEqual(status["host_decision"], item["host_decision"])
        self.grants.hosts[self.device] = replace(self.grants.hosts[self.device], wall_expires=0)
        self.assertFalse(self.dispatch("host_status", lookup)["trusted"])
        with self.assertRaisesRegex(StoreError, "host trust"):
            self.grants.approve(rid, item["scope"])
        self.dispatch("cancel", {"task_id": task})
        await test_mesh.until(lambda: rid not in self.service.jobs)
        self.assertFalse(self.frames or self.adapter.checked.is_set() or self.audit(rid))

    async def test_changed_inventory_forgets_idle_host(self):
        self.dispatch("trust_host", self.host)
        self.dispatch("pin_runtime", self.pin)
        await self.relay.send(message("managed_inventory", revision=2, model=cpu.MODEL,
                                      ready=True, loaded=False, roles=["answer"],
                                      runtime="b" * 64, context_tokens=8192))
        await test_mesh.until(lambda: not self.grants.hosts)
        self.assertFalse(self.grants.pins or self.frames)

    async def test_renewal_clears_role_pins_and_restart_forgets_trust(self):
        first = self.dispatch("trust_host", self.host)
        for role in ("answer", "reviewer"):
            self.dispatch("pin_runtime", dict(self.pin, role=role))
        second = self.dispatch("trust_host", self.host)
        self.assertNotEqual(first["host_decision"], second["host_decision"])
        self.assertFalse(self.grants.pins)
        self.assertFalse(type(self.grants)(self.service.mesh).hosts)
        self.service.mesh.revoke(self.device)
        self.assertFalse(self.grants.hosts)

    async def start(self):
        self.dispatch("trust_host", self.host)
        self.dispatch("pin_runtime", self.pin)
        task = self.dispatch("new_demo", {"fixture_id": "containment"})
        self.dispatch("configure", dict(task_id=task, **self.placement))
        rid = self.dispatch("run", {"task_id": task})["request_id"]
        await test_mesh.until(lambda: rid in self.grants.pending)
        return task, rid, self.grants.preview(rid)

    def audit(self, rid):
        return [tuple(row) for row in self.service.core.db.execute(
            "SELECT outcome, reason_code FROM audit WHERE request_id=? AND operation='disclosure' ORDER BY id",
            (rid,))]

    @requires_owner_socket
    async def test_disposable_runner_over_owner_socket_and_tls(self):
        import runpy
        from pathlib import Path
        exercise = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                                      "scripts/validate-contained-remote.py"))["exercise"]

        async def reconnect():
            await asyncio.gather(self.tasks[0], return_exceptions=True)
            await test_mesh.until(lambda: self.device not in self.service.mesh.device_slots)
            await self.relay.session()

        self.tasks.append(asyncio.create_task(reconnect()))
        service = asyncio.create_task(self.service.run())
        report = {"checks": {}}
        try:
            await test_mesh.until(self.service.path.exists)
            await asyncio.to_thread(exercise, self.state, self.device, cpu.MODEL, report,
                                    fingerprint=self.pin["fingerprint"], runtime=DIGEST)
            self.assertEqual(len(self.frames), 6)
            self.assertEqual(report["checks"]["revoke_during_generation"], "pass")
            self.assertEqual(report["checks"]["real_reviewer_scripted_parent"], "pass")
            self.assertNotIn("CHARIS_PARENT_ONLY", json.dumps(self.frames))
        finally:
            self.service.stop.set()
            await service

    async def drop_answer_role(self):
        await self.relay.send(message("managed_inventory", revision=2, model=cpu.MODEL,
                                      ready=True, loaded=False, roles=["reviewer"],
                                      runtime=DIGEST, context_tokens=8192))
        await test_mesh.until(lambda: self.device not in self.service.mesh.peers)

    async def test_role_withdrawn_before_approval_never_records_grant(self):
        task, rid, item = await self.start()
        await self.drop_answer_role()
        with self.assertRaises(StoreError):
            self.grants.approve(rid, item["scope"])
        self.assertIsNone(self.service.core.db.execute(
            "SELECT 1 FROM disclosures WHERE request_id=?", (rid,)).fetchone())
        self.assertFalse(self.adapter.checked.is_set())
        self.assertFalse(self.frames)

    async def test_role_withdrawn_during_verification_invalidates_grant(self):
        self.adapter.release.clear()
        task, rid, item = await self.start()
        self.grants.approve(rid, item["scope"])
        await test_mesh.until(self.adapter.checked.is_set)
        await self.drop_answer_role()
        self.adapter.release.set()
        await test_mesh.until(lambda: rid not in self.service.jobs)
        self.assertEqual(self.grants.preview(rid)["state"], "invalidated")
        self.assertFalse(self.frames)
        self.assertFalse(self.adapter.received)

    async def test_exact_one_shot_delivery_and_replay(self):
        task, rid, preview = await self.start()
        self.assertFalse(self.frames)
        self.assertFalse(self.adapter.checked.is_set())
        with self.assertRaises(StoreError):
            self.grants.approve(rid, "0" * 64)
        self.assertFalse(self.frames)
        self.grants.approve(rid, preview["scope"])
        with self.assertRaisesRegex(StoreError, "already approved"):
            self.grants.approve(rid, preview["scope"])
        await test_mesh.until(lambda: rid not in self.service.jobs)
        self.assertEqual(self.adapter.received, [(preview["payload"].encode(), DIGEST)])
        self.assertEqual(len(self.frames), 1)
        self.assertEqual(self.grants.preview(rid)["state"], "consumed")
        self.assertEqual(self.audit(rid), [("accepted", "owner_approved"), ("accepted", "consumed_before_write")])
        self.assertEqual(self.service.core.status(task)["state"], "waiting")
        with self.assertRaises(StoreError):
            self.grants.approve(rid, preview["scope"])

    async def test_reviewer_needs_own_grant_and_receives_only_excerpt(self):
        self.dispatch("trust_host", self.host)
        self.dispatch("pin_runtime", dict(self.pin, role="reviewer"))
        task = self.dispatch("new_demo", {"fixture_id": "delegation"})
        self.dispatch("configure_reviewer", dict(task_id=task, **self.placement))
        self.dispatch("run", {"task_id": task})
        await test_mesh.until(lambda: self.grants.pending)
        rid, = self.grants.pending
        item = self.grants.preview(rid)
        self.assertEqual(item["role"], "reviewer")
        self.assertNotIn("CHARIS_PARENT_ONLY", item["payload"])
        self.assertFalse(self.frames)
        self.grants.approve(rid, item["scope"])
        await test_mesh.until(lambda: self.service.core.status(task)["state"] == "waiting")
        self.assertEqual(self.adapter.received, [(item["payload"].encode(), DIGEST)])

    async def test_drift_at_verification_sends_no_material(self):
        self.adapter.reject = True
        task, rid, item = await self.start()
        self.grants.approve(rid, item["scope"])
        await test_mesh.until(lambda: rid not in self.service.jobs)
        self.assertTrue(self.adapter.checked.is_set())
        self.assertEqual(self.grants.preview(rid)["state"], "invalidated")
        self.assertEqual(self.audit(rid), [("accepted", "owner_approved"), ("denied", "invalidated_unused")])
        self.assertEqual(self.service.core.status(task)["state"], "paused")
        self.assertFalse(self.frames)

    async def test_recovery_invalidates_approval_before_send(self):
        task, rid, item = await self.start()
        self.grants.approve(rid, item["scope"])
        Core(self.store)
        await test_mesh.until(lambda: rid not in self.service.jobs)
        self.assertEqual(self.grants.preview(rid)["state"], "invalidated")
        self.assertEqual(self.audit(rid), [("accepted", "owner_approved"), ("denied", "core_restarted")])
        self.assertFalse(self.frames)

    async def test_expiry_during_verification(self):
        self.adapter.release.clear()
        task, rid, item = await self.start()
        self.grants.approve(rid, item["scope"])
        await test_mesh.until(self.adapter.checked.is_set)
        self.grants.pins[self.device, "answer"] = (item["fingerprint"], DIGEST, 0)
        self.adapter.release.set()
        await test_mesh.until(lambda: rid not in self.service.jobs)
        self.assertFalse(self.frames)

    async def test_revoke_during_verification(self):
        self.adapter.release.clear()
        task, rid, item = await self.start()
        self.grants.approve(rid, item["scope"])
        await test_mesh.until(self.adapter.checked.is_set)
        self.service.mesh.revoke(self.device)
        self.adapter.release.set()
        await test_mesh.until(lambda: rid not in self.service.jobs)
        self.assertEqual(self.service.core._request(rid)["status"], "invalidated")
        self.assertFalse(self.frames)

    async def test_no_approval_for_regular_task_or_wrong_certificate(self):
        self.dispatch("trust_host", self.host)
        with self.assertRaises(StoreError):
            self.dispatch("pin_runtime", dict(self.pin, fingerprint="0"*64))
        self.dispatch("pin_runtime", self.pin)
        with self.assertRaises(StoreError):
            self.dispatch("configure", dict(task_id=self.service.core.new("private"), **self.placement))
        self.assertFalse(self.frames)

    def test_closed_schemas(self):
        for bad in ({"private": True}, {"runtime": None}, {"fingerprint": "a" * 63}):
            with self.assertRaises(StoreError):
                validate_command(dict(v=2, command="trust_host", args={**self.host, **bad}))
        for command in ("host_status", "untrust_host"):
            with self.assertRaises(StoreError):
                validate_command(dict(v=2, command=command, args=self.host))
        self.assertFalse(self.grants.hosts)
        for field in ("role", "runtime"):
            bad = dict(role="answer", runtime=DIGEST)
            bad[field] = "unknown"
            with self.assertRaises(StoreError):
                validate(message("prepare", request_id="a"*32, model=cpu.MODEL, **bad))
            with self.assertRaises(StoreError):
                validate_command(dict(v=2, command="pin_runtime", args={**self.pin, **bad}))

    async def test_changed_bound_dispatch_closes_tls_without_ack_or_inference(self):
        from charis.wire import ProtocolError
        task, rid, item = await self.start()
        # Model a faulty authenticated sender at the receiving boundary.
        # Core now rejects substitutions upstream of its own TLS write.
        from charis import relay
        read = relay.read

        async def substitute(*args, **options):
            value = await read(*args, **options)
            if value["kind"] == "bound_dispatch":
                return dict(value, runtime="b" * 64)
            return value

        self.enterContext(patch.object(relay, "read", substitute))
        with patch.object(self.relay, "send", wraps=self.relay.send) as outgoing:
            self.grants.approve(rid, item["scope"])
            await test_mesh.until(lambda: self.tasks[0].done() and rid not in self.service.jobs)
            self.assertIsInstance(self.tasks[0].exception(), ProtocolError)
            self.assertEqual([c.args[0]["kind"] for c in outgoing.call_args_list
                              if c.args[0].get("request_id") == rid], ["bound"])
        self.assertNotIn(self.device, self.service.mesh.peers)
        self.assertFalse(self.adapter.received)
        self.assertEqual(self.service.core.status(task)["state"], "paused")
        self.assertEqual(self.relay.db.execute("SELECT state FROM attempts WHERE id=?", (rid,)).fetchone()[0],
                         "finished_or_uncertain")

    async def test_disconnect_while_waiting_for_material_does_not_cancel_relay(self):
        task, rid, item = await self.start()
        peer = self.service.mesh.peers[self.device]
        send = self.relay.send

        async def drop(value, **options):
            if value["kind"] == "bound":
                peer.writer.transport.abort()
                return
            await send(value, **options)

        self.relay.send = drop
        self.grants.approve(rid, item["scope"])
        await test_mesh.until(lambda: self.tasks[0].done())
        self.assertFalse(self.tasks[0].cancelled())
        self.assertIsInstance(self.tasks[0].exception(), (OSError, asyncio.IncompleteReadError))
        self.assertFalse(self.frames)
        self.assertFalse(self.adapter.received)
        self.assertEqual(self.relay.db.execute("SELECT state FROM attempts WHERE id=?", (rid,)).fetchone()[0],
                         "finished_or_uncertain")

    async def test_cancel_before_owner_grant_preserves_connection(self):
        task, rid, item = await self.start()
        peer = self.service.mesh.peers[self.device]
        self.dispatch("cancel", {"task_id": task})
        with self.assertRaisesRegex(StoreError, "Inactive disclosure"):
            self.grants.approve(rid, item["scope"])
        await test_mesh.until(lambda: rid not in self.service.jobs)
        self.assertIs(peer, self.service.mesh.peers[self.device])
        self.assertFalse(self.frames)
        self.assertFalse(self.adapter.checked.is_set())
        self.assertEqual(self.audit(rid), [])

    async def test_missing_or_wrong_pin_preserves_peer_and_budget(self):
        self.dispatch("trust_host", self.host)
        task = self.dispatch("new_demo", {"fixture_id": "containment"})
        self.dispatch("configure", dict(task_id=task, **self.placement))
        peer = self.service.mesh.peers[self.device]
        for pin in (None, dict(self.pin, role="reviewer"), dict(self.pin, runtime="b"*64)):
            if pin:
                self.dispatch("pin_runtime", pin)
            with self.assertRaisesRegex(StoreError, "runtime pin"):
                self.dispatch("run", {"task_id": task})
            self.assertFalse(self.service.core.show(task)["requests"])
            self.assertIs(peer, self.service.mesh.peers[self.device])
            self.assertFalse(self.frames)

    async def test_pin_expires_at_commit_after_consumption(self):
        task, rid, item = await self.start()
        original = self.grants.consume

        def expire(*args):
            original(*args)
            self.grants.pins[self.device, "answer"] = (item["fingerprint"], DIGEST, 0)
            self.assertEqual(self.grants.preview(rid)["state"], "consumed")
        self.enterContext(patch.object(self.grants, "consume", expire))
        self.grants.approve(rid, item["scope"])
        await test_mesh.until(lambda: rid not in self.service.jobs)
        self.assertEqual(self.grants.preview(rid)["state"], "consumed")
        self.assertFalse(self.frames)

    async def test_storage_failure_cannot_strand_reservation(self):
        import sqlite3
        task, rid, item = await self.start()
        peer = self.service.mesh.peers[self.device]
        self.adapter.reject = True
        self.grants.approve(rid, item["scope"])

        def deny(action, table, *args):
            if action == sqlite3.SQLITE_UPDATE and table == "disclosures":
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK
        self.service.core.db.set_authorizer(deny)
        try:
            await test_mesh.until(lambda: rid not in self.service.jobs)
        finally:
            self.service.core.db.set_authorizer(None)
        self.assertTrue(self.service.failed)
        self.assertIsNone(peer.pending)
        self.assertFalse(self.frames)


class RunnerTests(unittest.TestCase):
    def test_preview_wait_retries_only_the_original_active_attempt(self):
        from tests.test_validation_safeguards import load
        runner = load("validate-contained-remote")
        active = {"active_request_id": "first"}
        missing = StoreError("No managed disclosure for that attempt")
        item = {"state": "pending"}
        with patch.object(runner.time, "sleep"):
            command = Mock(side_effect=[active, missing, active, item])
            self.assertEqual(runner.wait_for_disclosure(command, 7), ("first", item))
            self.assertEqual(command.call_args_list, [
                call("status", task_id=7), call("disclosure", request_id="first")] * 2)
            for replacement in ("second", None):
                command = Mock(side_effect=[active, missing, {"active_request_id": replacement}])
                with self.assertRaisesRegex(RuntimeError, "ended or changed"):
                    runner.wait_for_disclosure(command, 7)
                self.assertEqual(command.call_count, 3)
            command = Mock(side_effect=[active, StoreError("Core stopped")])
            with self.assertRaisesRegex(StoreError, "Core stopped"):
                runner.wait_for_disclosure(command, 7)
            self.assertEqual(command.call_count, 2)

    def test_runner_refuses_extra_material_before_approval(self):
        import runpy
        from pathlib import Path
        from charis.fixtures import SYNTHETIC_FIXTURES
        check = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                                       "scripts/validate-contained-remote.py"))["check_material"]
        body = dict(v=1, request_id="1"*32, objective=SYNTHETIC_FIXTURES["containment"]["objective"],
                    input="", checkpoint=None)
        check({"payload": json.dumps(body)}, "answer", body["request_id"])
        for change in ({"input": "unauthorized"}, {"extra": "unauthorized"}, {"checkpoint": {"text": "other"}}):
            with self.assertRaises(RuntimeError):
                check({"payload": json.dumps({**body, **change})}, "answer", body["request_id"])
