import asyncio
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import struct
import unittest

from charis.certificates import context, initialize
from charis.relay import Relay, connect, join
from charis.relay_files import directory as private_directory
from charis.relay_protocol import MAX_FRAME, message, read, send, validate
from charis.wire import encode, frame
from charis.service import CoreService
from charis.store import Store, StoreError
from tests.test_local_provider import FixtureServer
from tests.service_helpers import MemoryVault


async def until(probe, timeout=5):
    async with asyncio.timeout(timeout):
        while not (result := probe()):
            await asyncio.sleep(0.01)
        return result


class MeshTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # macOS owner sockets need a short path; Windows has no /tmp.
        self.temp = tempfile.TemporaryDirectory(prefix="charis-mesh-", dir=None if os.name == "nt" else "/tmp")
        self.root = Path(self.temp.name)
        self.state = private_directory(self.root / "core")
        self.vault = MemoryVault()
        await asyncio.to_thread(initialize, self.state, self.vault)
        self.store = Store(self.state).__enter__()
        self.service = CoreService(self.store, vault=self.vault)
        await self.service.mesh.start("127.0.0.1", 0)
        self.fixture = FixtureServer()
        self.relays = []
        self.tasks = []

    async def asyncTearDown(self):
        for task in self.tasks: task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        await self.service.mesh.close()
        for job, cancel in list(self.service.jobs.values()):
            cancel.set(); job.cancel()
        await asyncio.gather(*(job for job, _ in list(self.service.jobs.values())), return_exceptions=True)
        for relay in self.relays: relay.db.close()
        self.store.__exit__(None, None, None)
        await asyncio.to_thread(self.fixture.close)
        self.temp.cleanup()

    async def paired(self, name="device", approve=True):
        directory = private_directory(self.root / name)
        invitation = self.service.mesh.invite()
        response = await join(directory, invitation, "127.0.0.1", name,
                              self.fixture.endpoint, "fixture-small", self.vault)
        if approve: self.service.mesh.approve(response["device"], response["fingerprint"])
        return directory, response, invitation

    async def start_relay(self, directory):
        relay = Relay(directory, self.vault); self.relays.append(relay)
        task = asyncio.create_task(relay.session()); self.tasks.append(task)
        provider = "relay:" + relay.config["device"]
        await until(lambda: any(row["provider"] == provider and row["ready"] for row in self.service.registry.inventory()))
        return relay, task, provider

    def demo(self, device):
        task = self.service.dispatch("new_demo", {"fixture_id": "storage"})
        self.service.dispatch("configure", {"task_id": task, "provider": "relay:" + device, "model": "fixture-small", "device": device})
        return task

    async def test_pair_requires_correct_pin_single_use_and_local_approval(self):
        invitation = self.service.mesh.invite()
        wrong = dict(invitation, fingerprint="0" * 64)
        path = private_directory(self.root / "wrong")
        with self.assertRaisesRegex(StoreError, "fingerprint"):
            await join(path, wrong, "127.0.0.1", "wrong", self.fixture.endpoint, "fixture-small", self.vault)
        digest = hashlib.sha256(invitation["token"].encode()).hexdigest()
        self.assertIsNone(self.store.connection.execute("SELECT consumed_by FROM invitations WHERE digest=?", (digest,)).fetchone()[0])
        directory, response, used = await self.paired(approve=False)
        self.assertEqual(self.service.mesh.devices()[0]["state"], "pending")
        config = json.loads((directory / "relay.json").read_text())
        reader, writer = await connect(config, context(config, self.vault))
        await send(writer, message("hello", device=response["device"]))
        with self.assertRaises(asyncio.IncompleteReadError): await read(reader)
        writer.close(); await writer.wait_closed()
        with self.assertRaises(StoreError): self.service.mesh.approve(response["device"], "0" * 64)
        self.service.mesh.approve(response["device"], response["fingerprint"])
        other = private_directory(self.root / "reused")
        with self.assertRaises(asyncio.IncompleteReadError):
            await join(other, used, "127.0.0.1", "reused", self.fixture.endpoint, "fixture-small", self.vault)
        self.assertEqual(len(self.service.mesh.devices()), 1)
        self.assertNotIn(invitation["token"], "\n".join(self.store.connection.iterdump()))

    async def test_expired_and_concurrent_invitation_consumption(self):
        invitation = self.service.mesh.invite()
        self.store.connection.execute("UPDATE invitations SET expires_at=?", (time.time() - 1,))
        path = private_directory(self.root / "expired")
        with self.assertRaises(asyncio.IncompleteReadError):
            await join(path, invitation, "127.0.0.1", "expired", self.fixture.endpoint, "fixture-small", self.vault)
        fresh = self.service.mesh.invite()
        calls = []
        for name in ("race-a", "race-b"):
            path = private_directory(self.root / name)
            calls.append(join(path, fresh, "127.0.0.1", name, self.fixture.endpoint, "fixture-small", self.vault))
        results = await asyncio.gather(*calls, return_exceptions=True)
        self.assertEqual(sum(isinstance(result, dict) for result in results), 1)
        self.assertEqual(len(self.service.mesh.devices()), 1)

    async def test_missing_certificate_and_other_device_certificate_cannot_authenticate(self):
        directory, response, _ = await self.paired()
        config = json.loads((directory / "relay.json").read_text())
        reader, writer = await connect(config, context({}, bootstrap=True))
        await send(writer, message("hello", device=response["device"]))
        with self.assertRaises(asyncio.IncompleteReadError): await read(reader)
        writer.close(); await writer.wait_closed()
        other, other_response, _ = await self.paired("other")
        reader, writer = await connect(config, context(config, self.vault))
        await send(writer, message("hello", device=other_response["device"]))
        with self.assertRaises(asyncio.IncompleteReadError): await read(reader)
        writer.close(); await writer.wait_closed()
        self.assertFalse(self.service.mesh.peers)

    async def test_wire_version_frame_limit_owner_operations_and_inventory_replay(self):
        directory, response, _ = await self.paired()
        config = json.loads((directory / "relay.json").read_text())
        for raw in (frame(encode({"v": 99, "kind": "hello", "device": response["device"]}, MAX_FRAME)),
                    frame(encode({"v": 3, "kind": "hello", "device": response["device"]}, MAX_FRAME)),
                    frame(encode({"v": 1, "kind": "shutdown"}, MAX_FRAME)), struct.pack("!I", MAX_FRAME + 1)):
            reader, writer = await connect(config, context(config, self.vault))
            writer.write(raw); await writer.drain()
            with self.assertRaises(asyncio.IncompleteReadError): await read(reader)
            writer.close(); await writer.wait_closed()
        reader, writer = await connect(config, context(config, self.vault))
        await send(writer, message("hello", device=response["device"]))
        await read(reader)
        inventory = message("inventory", revision=1, model="fixture-small", loaded=True, ready=True,
                            context_tokens=None, roles=["reviewer"])
        await send(writer, inventory)
        provider = "relay:" + response["device"]
        await until(lambda: provider in self.service.registry.entries)
        self.assertEqual(self.service.registry.entries[provider]["roles"], ["reviewer"])
        with self.assertRaisesRegex(StoreError, "answer role"):
            self.demo(response["device"])
        await send(writer, inventory)
        with self.assertRaises(asyncio.IncompleteReadError): await read(reader)
        writer.close(); await writer.wait_closed()
        self.assertFalse(self.service.mesh.peers)
        self.assertEqual(self.service.registry.entries["relay:" + response["device"]]["roles"], [])
        self.assertFalse(self.service.stopping)

    async def test_mtls_routes_only_synthetic_work_and_records_real_device(self):
        directory, response, _ = await self.paired()
        relay, _, provider = await self.start_relay(directory)
        self.assertCountEqual(self.service.registry.entries[provider]["roles"], ["answer", "main", "reviewer"])
        regular = self.service.core.new("PRIVATE_OTHER_CHAT_MARKER")
        for command in ("configure", "configure_reviewer"):
            with self.subTest(command=command), self.assertRaisesRegex(StoreError, "restricted to bundled"):
                self.service.dispatch(command, {"task_id": regular, "provider": provider, "model": "fixture-small", "device": response["device"]})
        first, second = self.demo(response["device"]), self.demo(response["device"])
        self.fixture.mode = "reasoning_live_validation"
        self.service.dispatch("run", {"task_id": first})
        queued = self.service.dispatch("run", {"task_id": second})
        self.assertEqual(queued["admission"], "pending")
        self.assertEqual(self.service.core.show(second)["requests"], [])
        await until(lambda: self.service.core.status(second)["state"] == "waiting")
        for task in (first, second):
            saved = self.service.core.show(task)
            self.assertEqual(saved["requests"][0]["device"], response["device"])
            self.assertEqual(saved["requests"][0]["status"], "accepted")
            self.assertTrue(any(event["kind"] == "stream" for event in saved["events"]))
            self.assertNotIn("REASONING_MUST_NOT_BE_SAVED", json.dumps(saved))
        self.assertNotIn("PRIVATE_OTHER_CHAT_MARKER", json.dumps(self.fixture.requests))
        self.assertEqual(relay.db.execute("SELECT count(*) FROM attempts").fetchone()[0], 2)

    async def test_reviewer_delegation_over_tls_preserves_scope_and_parent_budget(self):
        directory, response, _ = await self.paired()
        relay, _, provider = await self.start_relay(directory)
        self.fixture.mode = "structured_review"
        parent = self.service.dispatch("new_demo", {"fixture_id": "delegation"})
        self.service.dispatch("configure_reviewer", dict(task_id=parent, provider=provider, model="fixture-small", device=response["device"]))
        self.service.dispatch("run", {"task_id": parent})
        await until(lambda: self.service.core.status(parent)["state"] == "waiting")
        review = self.service.core.review_parent(parent)
        self.assertEqual(review["state"], "completed")
        self.assertEqual(self.service.core.status(parent)["remaining_calls"], 9)
        request = self.service.core.show(review["child_task_id"])["requests"][0]
        self.assertEqual(request["device"], response["device"])
        posts = [body for method, _, body in self.fixture.requests if method == "POST"]
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0]["response_format"], {"type": "json_object"})
        self.assertNotIn("CHARIS_PARENT_ONLY", json.dumps(posts))
        self.assertEqual(json.loads(posts[0]["messages"][-1]["content"])["work"]["role"], "reviewer")

    async def test_untrusted_reviewer_cannot_publish_provisional_chunks(self):
        directory, response, _ = await self.paired()
        relay, _, provider = await self.start_relay(directory)
        def hostile(payload, *, model, cancel, on_chunk):
            on_chunk("UNVALIDATED_REVIEW_OPERATION")
            return b"{}"
        relay.adapter.complete = hostile
        parent = self.service.dispatch("new_demo", {"fixture_id": "delegation"})
        self.service.dispatch("configure_reviewer", dict(task_id=parent, provider=provider,
                              model="fixture-small", device=response["device"]))
        self.service.dispatch("run", {"task_id": parent})
        await until(lambda: (self.service.core.review_parent(parent) or {}).get("state") == "interrupted")
        child = self.service.core.review_parent(parent)["child_task_id"]
        saved = self.service.core.show(child)
        self.assertNotIn("UNVALIDATED_REVIEW_OPERATION", json.dumps(saved))
        self.assertEqual(saved["requests"][0]["stream_sequence"], 0)
        self.assertNotIn(response["device"], self.service.mesh.peers)
        self.assertFalse(self.service.failed)

    async def test_cancel_holds_other_admitted_work_until_fresh_reconnect(self):
        directory, response, _ = await self.paired()
        relay, session, provider = await self.start_relay(directory)
        first, second = self.demo(response["device"]), self.demo(response["device"])
        self.fixture.mode = "slow"
        self.service.dispatch("run", {"task_id": first})
        queued = self.service.dispatch("run", {"task_id": second})
        await until(lambda: self.service.core.show(first)["requests"][0]["stream_sequence"] > 0)
        self.service.dispatch("cancel", {"task_id": first})
        await asyncio.gather(session, return_exceptions=True)
        self.service.pump()
        self.assertEqual(self.service.core.queue_status(queued["queue_id"])["queue"]["state"], "pending")
        self.assertEqual(self.service.core.show(second)["requests"], [])
        self.assertTrue(self.service.mesh.awaiting_cancel_cleanup(response["device"]))
        self.fixture.mode = "answer"
        reconnected = asyncio.create_task(relay.session()); self.tasks.append(reconnected)
        await until(lambda: self.service.core.status(second)["state"] == "waiting")
        self.assertEqual(self.service.core.status(first)["state"], "cancelled")
        self.assertEqual(len(self.service.core.show(first)["requests"]), 1)
        self.assertEqual(len(self.service.core.show(second)["requests"]), 1)
        self.assertFalse(self.service.mesh.awaiting_cancel_cleanup(response["device"]))

    async def test_cancel_reconnect_grace_expires_without_charge(self):
        directory, response, _ = await self.paired()
        relay, session, _ = await self.start_relay(directory)
        first, second = self.demo(response["device"]), self.demo(response["device"])
        self.fixture.mode = "slow"
        self.service.dispatch("run", {"task_id": first})
        queued = self.service.dispatch("run", {"task_id": second})
        await until(lambda: self.service.core.show(first)["requests"][0]["stream_sequence"] > 0)
        self.service.dispatch("cancel", {"task_id": first})
        await asyncio.gather(session, return_exceptions=True)
        self.service.mesh.cancel_reconnect_until[response["device"]] = time.monotonic() - 1
        self.service.pump()
        row = self.service.core.queue_status(queued["queue_id"])["queue"]
        self.assertEqual((row["state"], row["reason"]), ("failed", "provider_unavailable"))
        self.assertEqual(self.service.core.show(second)["requests"], [])

    async def test_mesh_shutdown_closes_live_peer_before_waiting_for_server(self):
        directory, response, _ = await self.paired()
        await self.start_relay(directory)
        self.assertIn(response["device"], self.service.mesh.peers)
        await asyncio.wait_for(self.service.mesh.close(), 2)
        self.assertIsNone(self.service.mesh.server)
        self.assertFalse(self.service.mesh.peers)

    async def test_revocation_invalidates_running_and_queued_work_before_disconnect(self):
        directory, response, _ = await self.paired()
        relay, _, _ = await self.start_relay(directory)
        first, second = self.demo(response["device"]), self.demo(response["device"])
        self.fixture.mode = "slow"
        admitted = self.service.dispatch("run", {"task_id": first})
        self.service.dispatch("run", {"task_id": second})
        await until(lambda: self.service.core.show(first)["requests"][0]["stream_sequence"] > 0)
        other = self.service.core.new("Independent scripted work")
        self.service.dispatch("run", {"task_id": other, "script": "slow"})
        self.service.mesh.revoke(response["device"])
        self.assertEqual(self.service.core.status(first)["state"], "paused")
        saved = self.service.core.show(first)
        self.assertEqual(saved["requests"][0]["outcome"], "device_revoked")
        self.assertEqual(saved["turns"][0]["remaining_calls"], 11)
        self.assertEqual(self.service.core.show(second)["queue"][0]["state"], "failed")
        self.assertFalse(self.service.core.accept_response(admitted["request_id"], json.dumps({"v": 1, "op": "answer", "request_id": admitted["request_id"], "text": "late", "refs": []}).encode()))
        with self.assertRaises(asyncio.IncompleteReadError): await relay.session()
        await until(lambda: self.service.core.status(other)["state"] == "waiting")
        self.assertEqual(self.service.mesh.devices()[0]["state"], "revoked")

    async def test_stale_inventory_and_disappearing_loaded_model_decline(self):
        directory, response, _ = await self.paired()
        relay, _, provider = await self.start_relay(directory)
        task = self.demo(response["device"])
        self.service.registry.relay_seen[provider] = time.monotonic() - 21
        self.assertEqual(next(row for row in self.service.registry.inventory() if row["provider"] == provider)["roles"], [])
        with self.assertRaises(StoreError): self.service.dispatch("run", {"task_id": task})
        self.assertEqual(self.service.core.show(task)["requests"], [])
        self.service.registry.relay_seen[provider] = time.monotonic()
        self.fixture.loaded = False
        self.service.dispatch("run", {"task_id": task})
        await until(lambda: self.service.core.status(task)["state"] == "paused")
        self.assertFalse(any(method == "POST" for method, _, _ in self.fixture.requests))

    async def test_disconnect_preserves_budget_and_requires_new_attempt_on_resume(self):
        directory, response, _ = await self.paired()
        relay, connection, provider = await self.start_relay(directory)
        self.fixture.mode = "slow"
        task = self.demo(response["device"])
        first = self.service.dispatch("run", {"task_id": task})
        await until(lambda: self.service.core.show(task)["requests"][0]["stream_sequence"] > 0)
        connection.cancel(); await asyncio.gather(connection, return_exceptions=True)
        await until(lambda: self.service.core.status(task)["state"] == "paused")
        self.assertEqual(self.service.core.status(task)["remaining_calls"], 11)
        before = len(self.fixture.requests)
        # Reconstruct Core registry as after restart: persistent placement stays offline.
        restarted = CoreService(self.store, vault=self.vault)
        entry = next(row for row in restarted.registry.inventory() if row["provider"] == provider)
        self.assertFalse(entry["ready"]); self.assertIsNone(entry["loaded"])
        self.assertEqual(entry["roles"], [])
        self.assertEqual(restarted.core.status(task)["state"], "paused")
        self.fixture.mode = "answer"
        connection = asyncio.create_task(relay.session()); self.tasks.append(connection)
        await until(lambda: self.service.registry.entries[provider]["ready"])
        self.assertEqual(len([r for r in self.fixture.requests[before:] if r[0] == "POST"]), 0)
        second = self.service.dispatch("resume", {"task_id": task})
        await until(lambda: self.service.core.status(task)["state"] == "waiting")
        self.assertNotEqual(first["request_id"], second["request_id"])
        self.assertEqual(self.service.core.status(task)["remaining_calls"], 10)
        # Replaying an already journaled dispatch must never call the provider again.
        count = len([r for r in self.fixture.requests if r[0] == "POST"])
        peer = self.service.mesh.peers[response["device"]]
        await send(peer.writer, message("dispatch", request_id=first["request_id"], model="fixture-small", payload="{}", timeout=90))
        await until(lambda: response["device"] not in self.service.mesh.peers)
        self.assertEqual(len([r for r in self.fixture.requests if r[0] == "POST"]), count)
        relay.db.close(); self.relays.remove(relay)
        reopened = Relay(directory, self.vault); self.relays.append(reopened)
        self.assertEqual(reopened.db.execute("SELECT count(*) FROM attempts").fetchone()[0], 2)


class RelayProtocolTests(unittest.TestCase):
    def test_v4_validates_roles_separately_from_cold_readiness(self):
        inventory = message("inventory", revision=1, model="cpu-fixture", loaded=False, ready=True,
                            context_tokens=8192, roles=["answer", "reviewer"])
        self.assertEqual(validate(inventory), inventory)
        from charis.mesh import Mesh
        entry = Mesh.entry({"id": "a" * 32, "label": "CPU worker", "model": "cpu-fixture"},
                           False, 8192, None, True, inventory["roles"])
        self.assertEqual(entry["roles"], ["answer", "reviewer"])
        self.assertTrue(entry["ready"])
        self.assertFalse(entry["loaded"])
        self.assertTrue(entry["synthetic_only"])
        for mutation in ({"v": 3}, {"v": 2}, {"ready": 1}, {"loaded": None},
                         {"roles": []}, {"roles": "main"}, {"roles": [{"role": "answer"}]},
                         {"roles": ["main", "main"]}, {"roles": ["other"]}, {"synthetic_only": False}):
            with self.subTest(mutation=mutation), self.assertRaises(StoreError):
                validate({**inventory, **mutation})
        inventory.pop("roles")
        with self.assertRaises(StoreError):
            validate(inventory)

    def test_rejects_owner_commands_addresses_boolean_counters_and_unknown_fields(self):
        for value in ({"v": 1, "kind": "shutdown"}, message("inventory", revision=True, model="x", loaded=True, ready=True, context_tokens=None, roles=["answer"]),
                      message("dispatch", request_id="a"*32, model="x", payload="{}", timeout=90, endpoint="http://host/")):
            with self.assertRaises(StoreError): validate(value)
