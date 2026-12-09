"""Deterministic checks of post-TLS admission and per-attempt wire ordering."""
import asyncio
from contextlib import redirect_stderr
import hashlib
import http.client
import io
import json
from pathlib import Path
import sqlite3
import struct
import threading
import unittest
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from charis.disclosure import Disclosures
from charis.errors import StoreError
from charis.local_provider import LocalProvider
from charis.mesh import Mesh, PairingSlots
from charis.provider import ProviderError
from charis.relay import JournalFull, Relay, connect, join
from charis.relay_protocol import HEARTBEAT_SECONDS, MAX_JOIN_FRAME, Sender, message
from charis.wire import ProtocolError, decode, encode, frame


RID = "1" * 32


def writer():
    result = Mock()
    result.wait_closed = AsyncMock()
    result.drain = AsyncMock()
    return result


class AdmissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_full_bootstrap_lane_still_admits_approved_device(self):
        mesh = object.__new__(Mesh)
        mesh.clients, mesh.peers, mesh.device_slots, mesh.reports = set(), {}, set(), {}
        mesh.pairing = PairingSlots()
        for n in range(8):
            self.assertTrue(mesh.pairing.acquire(f"source-{n}", 1))
        self.assertFalse(mesh.pairing.acquire("new-source", 1))
        mesh.db = sqlite3.connect(":memory:")
        self.addCleanup(mesh.db.close)
        mesh.db.row_factory = sqlite3.Row
        mesh.db.execute("CREATE TABLE devices(id, fingerprint, state)")
        mesh.db.execute("INSERT INTO devices VALUES(?,?,'approved')", (RID, hashlib.sha256(b"cert").hexdigest()))
        mesh.service = Mock()
        mesh.core = mesh.service.core
        mesh.disclosures = Disclosures(mesh)
        mesh.disclosures.private[RID] = object()
        stream = writer()
        stream.get_extra_info.return_value.getpeercert.return_value = b"cert"
        reader = asyncio.StreamReader()
        reader.feed_data(frame(encode(message("hello", device=RID), 256)))
        reader.feed_data(frame(encode(message("ping"), 256)))
        reader.feed_eof()
        await mesh.handle(reader, stream)
        frames = [decode(call.args[0][4:]) for call in stream.write.call_args_list]
        self.assertEqual(frames, [message("welcome", device=RID), message("pong")])
        self.assertFalse(mesh.device_slots)
        self.assertNotIn(RID, mesh.disclosures.private)

    def test_bootstrap_limits_outlive_socket_and_expire(self):
        slots = PairingSlots()
        self.assertTrue(slots.acquire("local", 1))
        self.assertTrue(slots.acquire("local", 1))
        self.assertFalse(slots.acquire("local", 1))
        slots.release("local")
        for _ in range(6):
            self.assertTrue(slots.acquire("local", 1))
            slots.release("local")
        self.assertFalse(slots.acquire("local", 1))
        self.assertTrue(slots.acquire("other", 1))
        self.assertTrue(slots.acquire("local", 1 + HEARTBEAT_SECONDS))

    def test_inventory_and_ping_have_independent_per_device_windows(self):
        mesh = object.__new__(Mesh)
        mesh.reports = {}
        for kind in ("inventory", "ping"):
            mesh.admit_report("first", kind, 2)
            mesh.admit_report("first", kind, 2)
            with self.assertRaisesRegex(ProtocolError, "heartbeat rate"):
                mesh.admit_report("first", kind, 3)
            mesh.admit_report("other", kind, 3)
            mesh.admit_report("first", kind, 2 + HEARTBEAT_SECONDS)

    async def test_bootstrap_frame_budget_checked_before_reading_body(self):
        mesh = object.__new__(Mesh)
        mesh.clients, mesh.pairing = set(), PairingSlots()
        stream = writer()
        stream.get_extra_info.side_effect = {"ssl_object": Mock(getpeercert=Mock(return_value=None)),
                                             "peername": ("127.0.0.1", 1)}.__getitem__
        reader = Mock(readexactly=AsyncMock(return_value=struct.pack("!I", MAX_JOIN_FRAME + 1)))
        await mesh.handle(reader, stream)
        reader.readexactly.assert_awaited_once_with(4)
        self.assertFalse(mesh.pairing.active)

    async def test_missing_tls_aborts_before_pairing_data(self):
        stream = writer()
        stream.get_extra_info.return_value = None
        with patch("charis.relay.asyncio.open_connection", return_value=(Mock(), stream)), \
                self.assertRaisesRegex(ProtocolError, "Missing Relay TLS"):
            await connect({"host": "127.0.0.1", "port": 7443}, Mock())
        stream.transport.abort.assert_called_once()
        stream.write.assert_not_called()

    async def test_falsey_vault_never_selects_native_store(self):
        service = MagicMock()
        service.core.store.path = Path(".")
        vault = {}
        with patch("charis.mesh.read_json", side_effect=FileNotFoundError), \
                patch("charis.mesh.KeyVault", side_effect=AssertionError):
            self.assertIs(Mesh(service, vault).vault, vault)
        with patch("charis.relay.KeyVault", side_effect=AssertionError), \
                patch.object(Path, "exists", return_value=True), \
                self.assertRaisesRegex(StoreError, "already paired"):
            await join(Path("."), {}, "127.0.0.1", "test", "", "", vault)

    def test_cli_validates_interface_before_opening_store(self):
        from charis.__main__ import main
        with patch("charis.service.serve") as serve, redirect_stderr(io.StringIO()):
            for host in ("0.0.0.0", "::", "ff02::1", "::ffff:0.0.0.0"):
                self.assertEqual(main(["serve", "--relay-bind", host]), 1)
            serve.assert_not_called()
            self.assertEqual(main(["serve", "--relay-bind", "::1", "--relay-port", "0"]), 0)
            self.assertEqual(serve.call_args.kwargs["relay_bind"], ("::1", 0))


class DispatchTests(unittest.IsolatedAsyncioTestCase):
    async def test_shared_writer_holds_next_frame_through_drain_and_checks_cancel(self):
        stream = writer()
        first_drain, release = asyncio.Event(), asyncio.Event()
        async def drain():
            first_drain.set()
            await release.wait()
        stream.drain.side_effect = drain
        channel = Sender(stream)
        first = asyncio.create_task(channel(message("ping")))
        await first_drain.wait()
        cancel = threading.Event()
        chunk = asyncio.create_task(channel(message("chunk", request_id=RID, sequence=1, text="ok"), cancel=cancel))
        second = asyncio.create_task(channel(message("pong")))
        await asyncio.sleep(0)
        self.assertEqual(stream.write.call_count, 1)
        cancel.set()
        release.set()
        with self.assertRaisesRegex(ProtocolError, "no longer active"):
            await chunk
        await asyncio.gather(first, second)
        self.assertEqual([decode(c.args[0][4:])["kind"] for c in stream.write.call_args_list], ["ping", "pong"])

    def attempt(self):
        relay = object.__new__(Relay)
        relay.config = {"model": "fixture"}
        relay.adapter = Mock()
        relay.cancel, relay.request_id = threading.Event(), RID
        relay.inventory = lambda: (True, None)
        relay.db = sqlite3.connect(":memory:")
        self.addCleanup(relay.db.close)
        relay.db.execute("CREATE TABLE attempts(id, state)")
        relay.db.execute("INSERT INTO attempts VALUES(?,'in_flight')", (RID,))
        return relay

    async def test_http_inventory_failure_reports_unavailable_then_pings(self):
        relay = object.__new__(Relay)
        relay.config = {"model": "fixture"}
        relay.adapter = Mock(spec=LocalProvider)
        relay.inventory = Mock(side_effect=http.client.IncompleteRead(b""))
        relay.send = AsyncMock(side_effect=[None, asyncio.CancelledError])
        with self.assertRaises(asyncio.CancelledError):
            await relay.heartbeat()
        inventory, ping = [call.args[0] for call in relay.send.await_args_list]
        self.assertFalse(inventory["ready"])
        self.assertIsNone(inventory["context_tokens"])
        self.assertEqual(ping, message("ping"))

    async def test_terminal_frame_follows_journal_and_capacity_release(self):
        for outcome in (b"{}", http.client.IncompleteRead(b"")):
            relay = self.attempt()
            if isinstance(outcome, bytes):
                relay.adapter.complete.return_value = outcome
            else:
                relay.adapter.complete.side_effect = outcome
            states = []
            async def observe(value):
                states.append((value["kind"], value.get("reason"), relay.request_id,
                               relay.db.execute("SELECT state FROM attempts").fetchone()[0]))
            relay.send = observe
            await relay.execute({"kind": "dispatch", "request_id": RID, "payload": "{}", "timeout": 10})
            terminal = ("result", None) if isinstance(outcome, bytes) else ("error", "provider_failed")
            self.assertEqual(states, [("ack", None, RID, "in_flight"), (*terminal, None, "finished_or_uncertain")])

    async def test_timeout_stops_worker_before_reporting_error(self):
        relay = self.attempt()
        started, stopped = asyncio.Event(), threading.Event()
        loop = asyncio.get_running_loop()
        def complete(payload, *, model, cancel, on_chunk):
            loop.call_soon_threadsafe(started.set)
            if not cancel.wait(3):
                raise RuntimeError("test worker was not cancelled")
            with self.assertRaises(ProviderError):
                on_chunk("final")
            stopped.set()
            raise ProviderError("worker stopped")
        async def deadline(workers, *, timeout):
            await started.wait()
            return set(), set(workers)
        relay.adapter.complete = complete
        emissions = []
        async def observe(value):
            emissions.append((value["kind"], stopped.is_set()))
        relay.send = observe
        with patch("charis.relay.asyncio.wait", deadline):
            await relay.execute({"kind": "dispatch", "request_id": RID, "payload": "{}", "timeout": 10})
        self.assertEqual(emissions, [("ack", False), ("error", True)])

    async def test_full_journal_stops_without_connecting(self):
        relay = object.__new__(Relay)
        relay.db = sqlite3.connect(":memory:")
        relay.db.execute("CREATE TABLE attempts(id INTEGER PRIMARY KEY)")
        relay.db.executemany("INSERT INTO attempts VALUES(?)", ((n,) for n in range(10000)))
        with patch("charis.relay.connect") as conn, patch("charis.relay.asyncio.sleep") as retry, \
                self.assertRaisesRegex(JournalFull, "re-pair"):
            await relay.serve()
        conn.assert_not_awaited()
        retry.assert_not_awaited()

    def session_fixture(self):
        relay = self.attempt()
        relay.request_id, relay.cancel = None, None
        relay.config["device"], relay.tls = RID, Mock()
        relay.adapter = Mock(spec=LocalProvider)
        relay.heartbeat = asyncio.Event().wait
        request = "2" * 32
        payload = json.dumps(dict(v=1, request_id=request, objective="fixture", input="", checkpoint=None))
        reader, stream = asyncio.StreamReader(), writer()
        stream.close.side_effect = reader.feed_eof
        for value in (message("welcome", device=RID), message("dispatch", request_id=request,
                      model="fixture", payload=payload, timeout=10)):
            reader.feed_data(frame(encode(value, MAX_JOIN_FRAME)))
        return relay, reader, stream, request

    async def test_last_journal_slot_finishes_then_retires_device(self):
        relay, reader, stream, request = self.session_fixture()
        relay.adapter.complete.return_value = b"{}"
        relay.db.executemany("INSERT INTO attempts VALUES(?,'finished')", ((n,) for n in range(9998)))
        with patch("charis.relay.connect", return_value=(reader, stream)), self.assertRaises(JournalFull):
            await asyncio.wait_for(relay.session(), 5)
        self.assertEqual([decode(c.args[0][4:])["kind"] for c in stream.write.call_args_list],
                         ["hello", "ack", "result"])
        self.assertEqual(relay.db.execute("SELECT state FROM attempts WHERE id=?", (request,)).fetchone(),
                         ("finished_or_uncertain",))

    async def test_stop_during_work_does_not_turn_closed_writer_into_reconnect(self):
        relay, reader, stream, _ = self.session_fixture()
        started = asyncio.Event()
        loop = asyncio.get_running_loop()
        def complete(payload, *, model, cancel, on_chunk):
            loop.call_soon_threadsafe(started.set)
            if not cancel.wait(3):
                raise RuntimeError("test worker was not cancelled")
            return b"{}"
        relay.adapter.complete = complete
        def close():
            stream.write.side_effect = ConnectionError("closed")
            reader.feed_eof()
        stream.close.side_effect = close
        with patch("charis.relay.connect", return_value=(reader, stream)) as conn, \
                patch("charis.relay.asyncio.sleep", side_effect=AssertionError("unexpected retry")):
            serving = asyncio.create_task(relay.serve())
            await asyncio.wait_for(started.wait(), 3)
            serving.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(serving, 5)
        conn.assert_awaited_once()
