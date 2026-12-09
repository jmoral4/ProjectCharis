"""Core-owned authenticated Relay registry and routing; never an owner-command port."""
import asyncio
from collections import Counter, deque
import hashlib
import hmac
import math
import secrets
import sqlite3
import time
import uuid
from .fixtures import DEVELOPMENT_FIXTURE
from .certificates import context, fingerprint, issue
from .errors import StoreError
from .disclosure import Disclosures
from .windows_contained import MODEL
from .keyvault import KeyVault
from .provider import ProviderError, OutputLimitExceeded
from .relay_files import read_json
from .relay_protocol import (HEARTBEAT_SECONDS, MAX_HELLO_FRAME, MAX_JOIN_FRAME, STALE_SECONDS,
                             Sender, bind_address, envelope_role, message, peer_certificate, read, send)
from .wire import ProtocolError, decode


class PairingSlots:
    """Bounds only post-TLS, certificate-less bootstrap; never borrows a device slot."""
    def __init__(self):
        self.active = Counter()
        self.recent = deque()

    def acquire(self, source, now):
        while self.recent and now - self.recent[0][0] >= HEARTBEAT_SECONDS:
            self.recent.popleft()
        if (self.active.total() >= 8 or self.active[source] >= 2 or len(self.recent) >= 32
                or sum(host == source for _, host in self.recent) >= 8):
            return False
        self.active[source] += 1
        self.recent.append((now, source))
        return True

    def release(self, source):
        self.active[source] -= 1
        if not self.active[source]:
            del self.active[source]


class Peer:
    def __init__(self, device, reader, writer):
        self.device, self.reader, self.writer = device, reader, writer
        self._sender = Sender(writer)
        self.revision = 0
        self.pending = self.pending_role = None
        self.future = None
        self.acked = False
        self.allow_chunks = False
        self.last_inventory = None
        self.runtime = None
        self.host_decision = None
        self.development = {}
        self.expected = None
        self.wake = None
        self.sent = self.prepared = False

    async def send(self, value, *, guard=None):
        # Bind the guard to the very object serialized under the sender lock.
        # A caller's original payload may differ from the outgoing envelope.
        await self._sender(value, guard=None if guard is None else lambda: guard(value))


class Mesh:
    def __init__(self, service, vault=None):
        self.service, self.core = service, service.core
        self.db = self.core.db
        self.vault = KeyVault() if vault is None else vault
        path = self.core.store.path / "mesh.json"
        try:
            self.identity = read_json(path)
        except FileNotFoundError:
            self.identity = None
        self.server = None
        self.clients = set()
        self.pairing = PairingSlots()
        self.device_slots = set()
        self.reports = {}
        self.peers = {}
        self.disclosures = Disclosures(self)
        self.cancel_reconnect_until = {}
        self.signers = asyncio.Semaphore(2)
        for row in self.db.execute("SELECT * FROM devices WHERE model IS NOT NULL"):
            self.service.registry.entries["relay:" + row["id"]] = self.entry(row, None, None,
                "device_revoked" if row["state"] == "revoked" else "relay_offline")

    @staticmethod
    def entry(row, loaded, context_tokens, reason, ready=False, roles=()):
        return {"provider": "relay:" + row["id"], "label": "Relay", "device": row["id"],
                "device_label": row["label"], "model": row["model"], "ready": ready,
                "loaded": loaded, "capacity": 1, "context_tokens": context_tokens,
                "streaming": True, "cancellation": "connection_only", "tools": False,
                "roles": list(roles), "synthetic_only": True, "reason": reason}

    async def start(self, host, port):
        host = bind_address(host)
        if self.identity is None:
            raise StoreError("Initialize the Mesh identity before enabling the Relay listener")
        tls = await asyncio.to_thread(context, self.identity, self.vault, server=True)
        self.server = await asyncio.start_server(self.handle, host, port, ssl=tls,
            ssl_handshake_timeout=3, ssl_shutdown_timeout=1, limit=MAX_JOIN_FRAME + 4, backlog=32)

    async def close(self):
        # Some asyncio versions wait for accepted clients in wait_closed().
        server, self.server = self.server, None
        if server:
            server.close()
        for peer in list(self.peers.values()):
            peer.writer.transport.abort()
        tasks = list(self.clients)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if server:
            await server.wait_closed()

    def devices(self):
        rows = [dict(row) for row in self.db.execute("SELECT id,label,fingerprint,state,created_at,last_seen,model,inventory_revision FROM devices ORDER BY created_at")]
        for row in rows:
            row["connected"] = row["id"] in self.peers
        return rows

    def invite(self):
        if self.server is None:
            raise StoreError("Enable the Relay listener explicitly before creating an invitation")
        token = secrets.token_hex(32)
        expiry = time.time() + 300
        with self.core.store._transaction():
            self.core.store.check_capacity()
            self.db.execute("DELETE FROM invitations WHERE expires_at <= ?", (time.time(),))
            if self.db.execute("SELECT count(*) FROM invitations").fetchone()[0] >= 64:
                raise StoreError("Too many live invitations")
            self.db.execute("INSERT INTO invitations(digest,expires_at) VALUES (?,?)", (hashlib.sha256(token.encode()).hexdigest(), expiry))
        return {"v": 1, "token": token, "fingerprint": self.identity["fingerprint"],
                "expires_at": expiry, "port": self.server.sockets[0].getsockname()[1]}

    def approve(self, device, expected):
        with self.core.store._transaction():
            row = self.db.execute("SELECT * FROM devices WHERE id=?", (device,)).fetchone()
            if row is None or row["state"] != "pending" or not hmac.compare_digest(row["fingerprint"], expected):
                raise StoreError("Pending device fingerprint does not match")
            self.db.execute("UPDATE devices SET state='approved' WHERE id=?", (device,))
        return {"device": device, "state": "approved"}

    def _invalidate_device_work(self, device, reason, *, managed_only=False):
        for request in self.db.execute("SELECT * FROM requests WHERE device=? AND status='in_flight'", (device,)).fetchall():
            if (not managed_only or request["model"] == MODEL) and self.core._is_active(dict(request)):
                self.core._pause(dict(request), reason, "invalidated")
        for row in self.db.execute("SELECT * FROM queue_items WHERE device=? AND state='pending'", (device,)).fetchall():
            if managed_only and row["model"] != MODEL:
                continue
            self.db.execute("UPDATE queue_items SET state='failed',reason=? WHERE id=?", (reason, row["id"],))
            self.core.store.event(row["task_id"], "queue_failed", {"queue_id": row["id"], "reason": reason}, outcome="denied", reason=reason)
            self.core.review_failed(row["task_id"])

    def untrust_host(self, device):
        self.allowed(device)
        with self.core.store._transaction():
            self._invalidate_device_work(device, "host_trust_removed", managed_only=True)
        self.disclosures.forget_host(device)
        peer = self.peers.get(device)
        if peer:
            peer.development.clear()
        if peer and peer.pending and peer.runtime is not None:
            try:
                self.disconnect(peer, "host_trust_removed")
            finally:
                peer.writer.transport.abort()
        return {"device": device, "trusted": False}

    def revoke(self, device):
        self.cancel_reconnect_until.pop(device, None)
        with self.core.store._transaction():
            if self.db.execute("SELECT 1 FROM devices WHERE id=?", (device,)).fetchone() is None:
                raise StoreError("Unknown device")
            self.db.execute("UPDATE devices SET state='revoked' WHERE id=?", (device,))
            self._invalidate_device_work(device, "device_revoked")
        peer = self.peers.get(device)
        self.disclosures.forget_host(device)
        for kind in ("inventory", "ping"):
            self.reports.pop((device, kind), None)
        entry = self.service.registry.entries.get("relay:" + device)
        if entry:
            entry.update(ready=False, loaded=None, roles=[], reason="device_revoked")
        if peer:
            self.disconnect(peer, "device_revoked")
            peer.writer.transport.abort()
        return {"device": device, "state": "revoked"}

    def allowed(self, device):
        row = self.db.execute("SELECT * FROM devices WHERE id=? AND state='approved'", (device,)).fetchone()
        if row is None:
            raise ProtocolError("Device is not approved")
        return row

    def admit_report(self, device, kind, now):
        # A quick reconnect can send a fresh inventory and ping, but cannot
        # reset the device's rate limit by reconnecting again.
        recent = self.reports.setdefault((device, kind), deque())
        while recent and now - recent[0] >= HEARTBEAT_SECONDS:
            recent.popleft()
        if len(recent) >= 2:
            raise ProtocolError("Relay heartbeat rate exceeded")
        recent.append(now)

    async def join(self, value):
        digest = hashlib.sha256(value["token"].encode()).hexdigest()
        def check():
            row = self.db.execute("SELECT * FROM invitations WHERE digest=? AND consumed_by IS NULL AND expires_at>?", (digest, time.time())).fetchone()
            if row is None:
                raise ProtocolError("Invitation is invalid, expired or already used")
            if self.db.execute("SELECT count(*) FROM devices WHERE state != 'revoked'").fetchone()[0] >= 64:
                raise ProtocolError("Device registry is full")
        async with self.signers:
            check()
            cert = await asyncio.to_thread(lambda: issue(self.identity["ca"], self.vault.get(self.identity["ca_key"]), value["csr"]))
            device = uuid.uuid4().hex
            pin = fingerprint(cert)
            with self.core.store._transaction():
                check()  # Recheck after signing; only one concurrent join can consume.
                self.core.store.check_capacity()
                self.db.execute("INSERT INTO devices(id,label,fingerprint,certificate,state,created_at) VALUES (?,?,?,?,'pending',?)",
                                (device, value["label"], pin, cert, time.time()))
                self.db.execute("UPDATE invitations SET consumed_by=? WHERE digest=?", (device, digest))
        return message("joined", device=device, certificate=cert, ca=self.identity["ca"], fingerprint=pin)

    def disconnect(self, peer, reason="relay_disconnected"):
        if self.peers.get(peer.device) is not peer:
            return
        self.peers.pop(peer.device)
        peer.development.clear()
        self.disclosures.private.pop(peer.device, None)
        entry = self.service.registry.entries.get("relay:" + peer.device)
        if entry:
            entry.update(ready=False, loaded=None, roles=[], reason=reason)
        if peer.wake:
            peer.wake.set()
        if peer.pending:
            self.core.fail_request(peer.pending, reason, "failed")
        if peer.future and not peer.future.done():
            peer.future.set_exception(ProviderError("Relay connection lost"))

    async def handle(self, reader, writer):
        task = asyncio.current_task()
        self.clients.add(task)
        peer = None
        source = device = None
        try:
            certificate = peer_certificate(writer)
            if not certificate:
                address = writer.get_extra_info("peername")
                if not address or not self.pairing.acquire(address[0], time.monotonic()):
                    writer.transport.abort()
                    return
                source = address[0]
                first = await read(reader, 3, limit=MAX_JOIN_FRAME)
                if first["kind"] != "join":
                    raise ProtocolError("A client certificate is required for Relay hello")
                await send(writer, await self.join(first))
                return
            pin = hashlib.sha256(certificate).hexdigest()
            row = self.db.execute("SELECT id FROM devices WHERE fingerprint=? AND state='approved'", (pin,)).fetchone()
            if row is None or row["id"] in self.device_slots or len(self.device_slots) >= 32:
                raise ProtocolError("Device is not admitted")
            device = row["id"]
            self.device_slots.add(device)
            first = await read(reader, 3, limit=MAX_HELLO_FRAME)
            if first["kind"] != "hello" or first["device"] != device:
                raise ProtocolError("TLS client identity mismatch")
            self.allowed(device)  # Approval may have changed while awaiting hello.
            peer = Peer(device, reader, writer)
            self.peers[peer.device] = peer
            await peer.send(message("welcome", device=peer.device))
            while True:
                value = await read(reader)
                kind = value["kind"]
                if self.peers.get(device) is not peer:
                    raise ProtocolError("Relay session is closed")
                if kind == "managed_inventory":
                    if value["model"] != MODEL or set(value["roles"]) - {"answer", "reviewer"}:
                        raise ProtocolError("Invalid managed inventory")
                    kind = "inventory"
                elif kind == "inventory" and value["model"] == MODEL:
                    raise ProtocolError("Managed model requires runtime binding")
                if kind in ("inventory", "ping"):
                    self.admit_report(device, kind, time.monotonic())
                row = self.allowed(peer.device)  # Revocation applies to every message.
                if kind == "inventory":
                    if value["revision"] <= peer.revision:
                        raise ProtocolError("Stale inventory revision")
                    if peer.runtime != value.get("runtime") or "answer" not in value["roles"]:
                        peer.development.clear()
                    trust = self.disclosures.hosts.get(device)
                    if trust and trust.runtime != value.get("runtime"):
                        self.disclosures.forget_host(device)
                    if peer.pending and (peer.runtime != value.get("runtime") or not value["ready"]
                                         or value["model"] != row["model"]
                                         or peer.pending_role not in value["roles"]):
                        raise ProtocolError("Placement changed during operation")
                    peer.runtime = value.get("runtime")
                    peer.revision, peer.last_inventory = value["revision"], time.monotonic()
                    self.db.execute("UPDATE devices SET last_seen=?,model=?,inventory_revision=inventory_revision+1 WHERE id=?", (time.time(), value["model"], peer.device))
                    provider = "relay:" + peer.device
                    self.cancel_reconnect_until.pop(peer.device, None)
                    self.service.registry.relay_seen[provider] = peer.last_inventory
                    self.service.registry.entries[provider] = self.entry({**dict(row), "model": value["model"]},
                        value["loaded"], value["context_tokens"], None if value["ready"] else "model_unavailable",
                        value["ready"], value["roles"])
                    self.service.pump()
                elif kind == "ping":
                    await peer.send(message("pong"))
                elif kind == "bound":
                    if value != peer.expected:
                        raise ProtocolError("Unexpected runtime receipt")
                    peer.expected = None
                    peer.wake.set()
                elif kind in ("ack", "chunk", "result", "error"):
                    if not peer.sent and kind != "error":
                        raise ProtocolError("Response before disclosure")
                    if value["request_id"] != peer.pending or peer.future is None or peer.future.done():
                        raise ProtocolError("Unexpected or duplicate attempt")
                    if kind == "ack":
                        if peer.acked: raise ProtocolError("Duplicate acknowledgement")
                        peer.acked = True
                    elif kind == "chunk":
                        if not peer.acked: raise ProtocolError("Stream before acknowledgement")
                        if not peer.allow_chunks:
                            raise ProtocolError("Structured operations cannot stream provisional text")
                        if not self.core.stream(peer.pending, value["sequence"], value["text"]):
                            raise ProtocolError("Inactive stream")
                    elif kind == "result":
                        if not peer.acked: raise ProtocolError("Result before acknowledgement")
                        peer.future.set_result(value["payload"].encode())
                    else:
                        error = OutputLimitExceeded if value["reason"] == "output_limit" else ProviderError
                        peer.future.set_exception(error("Relay declined or failed work"))
                        if peer.wake:
                            peer.wake.set()
                else:
                    raise ProtocolError("Unexpected Relay operation")
        except (StoreError, OSError, ValueError, TimeoutError, asyncio.IncompleteReadError):
            pass
        except sqlite3.Error:
            self.service.failed = True; self.service.stop.set()
        finally:
            try:
                if peer: self.disconnect(peer)
            finally:
                writer.close()
                try: await asyncio.wait_for(writer.wait_closed(), 1)
                except (OSError, TimeoutError): writer.transport.abort()
                finally:
                    if source is not None: self.pairing.release(source)
                    if device is not None: self.device_slots.discard(device)
                    self.clients.discard(task)

    async def complete(self, request, payload):
        peer = self.peers.get(request["device"])
        self.allowed(request["device"])
        if (peer is None or peer.last_inventory is None
                or time.monotonic() - peer.last_inventory > STALE_SECONDS or peer.pending):
            raise ProviderError("Relay unavailable")
        role = envelope_role(decode(payload))
        managed = request["model"] == MODEL
        runtime = peer.runtime

        def current():
            self.allowed(peer.device)
            entry = self.service.registry.entries.get("relay:" + peer.device)
            live = self.core._request(request["id"])
            session = self.db.execute("""SELECT s.* FROM sessions s JOIN tasks t ON t.session_id=s.id
                                         WHERE t.id=?""", (request["task_id"],)).fetchone()
            if session and session["fixture_id"] == DEVELOPMENT_FIXTURE:
                self.disclosures.check_development(peer, request, role)
            if (self.peers.get(peer.device) is not peer or peer.runtime != runtime
                    or peer.pending != request["id"] or future.done()
                    or time.monotonic() - peer.last_inventory > STALE_SECONDS
                    or not entry or not entry["ready"] or entry["model"] != request["model"]
                    or role not in entry["roles"] or request["provider"] != "relay:" + peer.device
                    or not session or session["mode"] not in ("regular", "synthetic")
                    or (session["mode"] == "regular" and (not managed or role != "answer"))
                    or any(session[k] != request[k] for k in ("provider", "model", "device"))
                    or self.core.clock() >= request["deadline"] or not self.core._is_active(live)):
                raise ProviderError("Relay placement changed before send")

        def authorize(outgoing):
            current()
            if outgoing != message(kind, **fields, payload=payload.decode(), timeout=timeout):
                raise ProviderError("Relay delivery changed before send")
            if managed:
                self.disclosures.consume(peer, request, role, outgoing["payload"].encode())
                # Committing the one-use grant can block on storage. Never
                # restore a spent grant if its lifetime ended during commit.
                current()
                self.disclosures.verify_scope(peer, request, item)
            peer.sent = True

        peer.pending, peer.pending_role, peer.acked = request["id"], role, False
        peer.allow_chunks = role == "answer"
        future = peer.future = asyncio.get_running_loop().create_future()
        try:
            current()
            fields = dict(request_id=request["id"], model=request["model"])
            if managed:
                item, peer.wake = self.disclosures.begin(peer, request, role, payload)
                if item.get("development"):
                    self.disclosures.approve(request["id"], item["scope"], development=True)
                await peer.wake.wait()
                current()
                fields.update(role=role, runtime=runtime)
                peer.wake = asyncio.Event()
                def preparing(outgoing):
                    current()
                    if outgoing != message("prepare", **fields):
                        raise ProviderError("Relay preparation changed before send")
                    self.disclosures.check(peer, request, role)
                    peer.expected = message("bound", **fields)
                    peer.prepared = True
                await peer.send(message("prepare", **fields), guard=preparing)
                await peer.wake.wait()
                if peer.expected is not None:
                    raise ProviderError("Runtime verification failed")
            kind = "bound_dispatch" if managed else "dispatch"
            timeout = max(1, min(90, math.ceil(request["deadline"] - self.core.clock())))
            await peer.send(message(kind, **fields, payload=payload.decode(), timeout=timeout), guard=authorize)
            return await future
        finally:
            peer.expected = peer.wake = None
            started = peer.prepared or peer.sent
            peer.prepared = peer.sent = False
            # Close on cancellation/timeout. Reconnect cannot resurrect this attempt.
            if not future.done() or future.cancelled():
                future.cancel()
                if started:
                    peer.writer.transport.abort()
            else:
                future.exception()  # A disconnect can fail the future while dispatch is still draining.
            peer.pending = peer.pending_role = peer.future = None
            peer.allow_chunks = False
            self.disclosures.finish(request["id"])

    def cancel(self, device, request_id):
        peer = self.peers.get(device)
        if peer and peer.pending == request_id:
            if not peer.sent and not peer.prepared and peer.wake:
                # No frame left Core. Wake the owner wait without tearing
                # down a healthy connection. current() rejects the stale ID.
                peer.wake.set()
                return
            # Fail closed: closing this Relay connection cancels its one request;
            # other devices and the shared inference service stay running.
            self.cancel_reconnect_until[device] = time.monotonic() + STALE_SECONDS
            self.disconnect(peer, "relay_cancelled")
            peer.writer.transport.abort()

    def awaiting_cancel_cleanup(self, device):
        """Hold only already-admitted, undispatched work during owned teardown.

        A fresh inventory (even unavailable), revocation, or the bounded grace
        ends the hold. Dispatched attempts are never replayed. A restart forgets
        this grace and follows normal explicit queue-recovery rules.
        """
        until = self.cancel_reconnect_until.get(device)
        if until is None:
            return False
        entry = self.service.registry.entries.get("relay:" + device, {})
        if time.monotonic() >= until or entry.get("reason") != "relay_cancelled":
            self.cancel_reconnect_until.pop(device, None)
            return False
        return True
