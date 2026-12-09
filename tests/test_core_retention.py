"""R01–R04 synthetic owner history and Relay residue checks. No native worker."""
import asyncio
from contextlib import closing, redirect_stdout
import io
import json
import os
import secrets
import sqlite3
import stat
import unittest
from unittest.mock import patch

from charis import relay, release, windows_contained as cpu
from charis.errors import StoreError
from charis.service import CoreService
from charis.store import Store
from tests import test_disclosure, test_mesh, test_private_release
from tests.service_helpers import MemoryVault, requires_owner_socket


def inspect_files(directory, markers):
    """Scan a stopped, test-owned flat directory. Never follow links or skip files."""
    seen, hits = set(), set()
    for path in directory.iterdir():
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or len(seen) >= 16:
            raise ValueError("Unexpected test artifact")
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            if not os.path.samestat(info, os.fstat(stream.fileno())):
                raise ValueError("Test artifact changed")
            data = stream.read(2**20 + 1)
        if len(data) > 2**20 or len(data) != info.st_size:
            raise ValueError("Incomplete artifact inspection")
        seen.add(path.name)
        if any(marker.encode(encoding) in data for marker in markers
               for encoding in ("utf-8", "utf-16-le")):
            hits.add(path.name)
    return seen, hits


class MarkerAdapter(test_disclosure.Adapter):
    def __init__(self):
        super().__init__()
        self.output = secrets.token_hex(16)
        self.stall = False

    def complete_bound(self, payload, *, expected, cancel, on_chunk, **kwargs):
        self.received.append((payload, expected))
        on_chunk(self.output)
        if self.stall:
            # Return a valid late answer even after cancellation.
            cancel.wait(5)
        return cpu.answer(json.loads(payload), self.output.encode())


@requires_owner_socket
class CoreRetentionTests(unittest.IsolatedAsyncioTestCase):
    paired = test_mesh.MeshTests.paired
    asyncTearDown = test_mesh.MeshTests.asyncTearDown

    async def asyncSetUp(self):
        await test_private_release.PrivateReleaseTests.asyncSetUp(self)
        self.enterContext(patch.object(release, "APPROVED", (self.record,)))
        self.dispatch("pin_private", self.args)
        self.relay.adapter = self.adapter = MarkerAdapter()

    def test_planted_marker_and_incomplete_scan(self):
        control = self.root / "scan"
        control.mkdir()
        marker = secrets.token_hex(16)
        with closing(sqlite3.connect(control / "journal")) as db:
            db.execute("CREATE TABLE retained(value TEXT)")
            db.execute("INSERT INTO retained VALUES (?)", (marker,))
            db.commit()
        (control / "temp").write_bytes(b"prefix" + marker.encode("utf-16-le") + b"suffix")
        self.assertEqual(inspect_files(control, [marker])[1], {"journal", "temp"})
        (control / "link").symlink_to(control / "temp")
        with self.assertRaises(ValueError):
            inspect_files(control, [marker])
        (control / "link").unlink()
        (control / "oversized").write_bytes(bytes(2**20 + 1))
        with self.assertRaises(ValueError):
            inspect_files(control, [marker])

    def new(self, prompt):
        task = self.dispatch("new", {"objective": prompt})
        self.dispatch("configure", dict(self.placement, task_id=task))
        return task

    async def approval(self, task, question=None):
        command = "run" if question is None else "ask"
        args = {} if question is None else {"question": question}
        rid = self.dispatch(command, dict(args, task_id=task))["request_id"]
        await test_mesh.until(lambda: rid in self.grants.pending)
        return dict(request_id=rid, scope=self.grants.preview(rid)["scope"])

    async def finish(self, grant):
        self.dispatch("approve_private", grant)
        await test_mesh.until(lambda: grant["request_id"] not in self.service.jobs)
        self.assertEqual(self.grants.preview(grant["request_id"])["state"], "consumed")

    async def reconnect(self):
        await asyncio.wait_for(asyncio.gather(self.tasks[-1], return_exceptions=True), 5)
        await test_mesh.until(lambda: self.device not in self.service.mesh.device_slots)
        self.assertFalse(self.grants.private)
        self.tasks.append(asyncio.create_task(self.relay.session()))
        await test_mesh.until(lambda: self.service.registry.entries[self.placement["provider"]]["ready"])
        with self.assertRaises(StoreError):
            self.dispatch("pin_private", self.args)
        decision = self.dispatch("trust_host", self.host)["host_decision"]
        self.dispatch("pin_private", dict(self.args, host_decision=decision))

    async def exercise(self, outcome):
        prompt = secrets.token_hex(16)
        first = self.new(prompt)
        output = self.adapter.output
        grant = await self.approval(first)
        await self.finish(grant)
        core = self.service.core
        checkpoint = core.status(first)["checkpoint_event_id"]
        self.assertIsNotNone(checkpoint)
        markers = [prompt, output]
        if outcome != "success":
            self.adapter.stall = True
            self.adapter.output = secrets.token_hex(16)
            question = secrets.token_hex(16)
            markers.extend((question, self.adapter.output))
            grant = await self.approval(first, question)
            rid = grant["request_id"]
            self.dispatch("approve_private", grant)
            await test_mesh.until(lambda: core._request(rid)["stream_sequence"] > 0)
            if outcome == "cancel":
                self.dispatch("cancel", {"task_id": first})
            else:
                self.service.mesh.peers[self.device].writer.transport.abort()
            await test_mesh.until(lambda: rid not in self.service.jobs)
            await self.reconnect()
            self.assertEqual(core.status(first)["state"], "cancelled" if outcome == "cancel" else "paused")
            self.assertFalse(core.accept_response(rid, cpu.answer({"request_id": rid}, b"late")))
            self.assertEqual(self.grants.preview(rid)["state"], "consumed")

        # Inspect logical rows before reuse without opening a second descriptor
        # on SQLite's live database. Scan raw files after the session closes.
        journal = self.relay.db.execute("SELECT * FROM attempts").fetchall()
        self.assertEqual(len(journal), len(self.frames))
        for marker in markers:
            self.assertNotIn(marker, json.dumps([tuple(row) for row in journal]))
        history = core.show(first)
        self.assertEqual(history["checkpoint_event_id"], checkpoint)
        self.assertTrue(all(marker in json.dumps(history) for marker in markers))
        self.assertNotIn(grant["request_id"], self.grants.pending)
        previous = len(self.frames)
        self.adapter.stall = False
        self.adapter.output = secrets.token_hex(16)
        second = self.new(secrets.token_hex(16))
        fresh = await self.approval(second)
        with self.assertRaises(StoreError):
            self.dispatch("approve_private", dict(fresh, scope=grant["scope"]))
        self.assertEqual(len(self.frames), previous)
        await self.finish(fresh)
        self.assertEqual(len(self.frames), previous + 1)
        self.assertEqual(self.frames[-1]["request_id"], fresh["request_id"])
        self.assertIsNone(json.loads(self.frames[-1]["payload"])["checkpoint"])
        saved = core.show(second)
        for kind in ("stream", "answered"):
            self.assertEqual([json.loads(e["content"])["text"] for e in saved["events"]
                              if e["kind"] == kind], [self.adapter.output])
        for marker in markers:
            self.assertNotIn(marker, json.dumps([self.frames[-1], saved]))
            self.assertNotIn(marker.encode(), self.adapter.received[-1][0])
        self.assertEqual(core.show(first), history)

        self.service.mesh.revoke(self.device)
        await asyncio.wait_for(asyncio.gather(self.tasks[-1], return_exceptions=True), 5)
        journal = self.relay.db.execute("SELECT id,state FROM attempts").fetchall()
        self.assertCountEqual([tuple(row) for row in journal],
                              [(frame["request_id"], "finished_or_uncertain") for frame in self.frames])
        self.relay.db.close()
        seen, hits = inspect_files(self.relay.state, [*markers, saved["objective"], self.adapter.output])
        self.assertTrue({"relay.json", f"attempts-{self.device}.sqlite3"} <= seen)
        self.assertFalse(hits)
        self.assertNotIn(self.device, self.grants.hosts)
        key = self.relay.config["key"]
        self.assertIn(key, self.vault.keys)
        with patch.object(relay, "KeyVault", return_value=self.vault), redirect_stdout(io.StringIO()):
            self.assertEqual(relay.main(["--state-dir", str(self.relay.state), "disconnect"]), 0)
        self.assertNotIn(key, self.vault.keys)
        self.assertFalse((self.relay.state / "relay.json").exists())

    async def test_unrelated_after_success(self):
        await self.exercise("success")

    async def test_unrelated_after_cancellation(self):
        await self.exercise("cancel")

    async def test_unrelated_after_transport_loss(self):
        await self.exercise("disconnect")

    async def test_reopen_committed_approval_before_sender_resumes(self):
        task = self.new(secrets.token_hex(16))
        await self.finish(await self.approval(task))
        checkpoint = self.service.core.status(task)["checkpoint_event_id"]
        self.assertIsNotNone(checkpoint)
        grant = await self.approval(task, secrets.token_hex(16))
        rid = grant["request_id"]
        # Snapshot synchronously after approval commits, before the sender runs.
        clone = self.root / "restart"
        with Store(clone) as snapshot:
            self.dispatch("approve_private", grant)
            self.assertEqual(self.grants.preview(rid)["state"], "approved")
            self.store.connection.backup(snapshot.connection)
        self.dispatch("cancel", {"task_id": task})
        await test_mesh.until(lambda: rid not in self.service.jobs)
        for _ in range(2):
            with Store(clone) as store:
                restarted = CoreService(store, vault=MemoryVault())
                grants = restarted.mesh.disclosures
                self.assertFalse(grants.private or grants.pending or grants.hosts or grants.pins)
                self.assertEqual(grants.preview(rid)["state"], "invalidated")
                self.assertEqual(restarted.core.status(task)["state"], "paused")
                self.assertEqual(restarted.core.status(task)["checkpoint_event_id"], checkpoint)
                with self.assertRaises(StoreError):
                    restarted.dispatch("approve_private", grant)
                self.assertFalse(restarted.core.accept_response(rid, cpu.answer({"request_id": rid}, b"late")))
                self.assertEqual(restarted.core.status(task)["checkpoint_event_id"], checkpoint)
                self.assertFalse(restarted.jobs)
        self.assertEqual(len(self.frames), 1)
