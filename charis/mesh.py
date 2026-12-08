"""Core-owned authenticated Relay registry and routing; never an owner-command port."""
import asyncio
import hashlib
import hmac
import math
import secrets
import sqlite3
import time
import uuid
from .certificates import context, fingerprint, issue
from .errors import StoreError
from .keyvault import KeyVault
from .provider import ProviderError, OutputLimitExceeded
from .relay_files import read_json
from .relay_protocol import MAX_FRAME, STALE_SECONDS, message, read, send
from .wire import ProtocolError


class Peer:
    def __init__(self, device, reader, writer):
        self.device, self.reader, self.writer = device, reader, writer
        self.revision = 0
        self.pending = None
        self.future = None
        self.acked = False
        self.last_inventory = 0.0


class Mesh:
    def __init__(self, service, vault=None):
        self.service, self.core = service, service.core
        self.db = self.core.db
        self.vault = vault or KeyVault()
        path = self.core.store.path / "mesh.json"
        self.identity = read_json(path) if path.exists() else None
        self.server = None
        self.clients = set()
        self.peers = {}
        self.cancel_reconnect_until = {}
        self.signers = asyncio.Semaphore(2)
        for row in self.db.execute("SELECT * FROM devices WHERE model IS NOT NULL"):
            self.service.registry.entries["relay:" + row["id"]] = self.entry(row, None, None,
                "device_revoked" if row["state"] == "revoked" else "relay_offline")

    @staticmethod
    def entry(row, loaded, context_tokens, reason, ready=False):
        return {"provider": "relay:" + row["id"], "label": "Relay", "device": row["id"],
                "device_label": row["label"], "model": row["model"], "ready": ready,
                "loaded": loaded, "capacity": 1, "context_tokens": context_tokens,
                "streaming": True, "cancellation": "connection_only", "tools": False,
                "synthetic_only": True, "reason": reason}

    async def start(self, host, port):
        if self.identity is None:
            raise StoreError("Initialize the Mesh identity before enabling the Relay listener")
        tls = await asyncio.to_thread(context, self.identity, self.vault, server=True)
        self.server = await asyncio.start_server(self.handle, host, port, ssl=tls,
            ssl_handshake_timeout=3, ssl_shutdown_timeout=1, limit=MAX_FRAME + 4, backlog=32)

    async def close(self):
        if self.server:
            self.server.close()
        for peer in list(self.peers.values()):
            peer.writer.transport.abort()
        tasks = list(self.clients)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        # Modern asyncio waits for active transports too. Closing the listener
        # and awaiting it before aborting peers deadlocks graceful Core shutdown.
        if self.server:
            await self.server.wait_closed()
            self.server = None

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

    def revoke(self, device):
        self.cancel_reconnect_until.pop(device, None)
        with self.core.store._transaction():
            if self.db.execute("SELECT 1 FROM devices WHERE id=?", (device,)).fetchone() is None:
                raise StoreError("Unknown device")
            self.db.execute("UPDATE devices SET state='revoked' WHERE id=?", (device,))
            for request in self.db.execute("SELECT * FROM requests WHERE device=? AND status='in_flight'", (device,)).fetchall():
                if self.core._is_active(dict(request)):
                    self.core._pause(dict(request), "device_revoked", "invalidated")
            for row in self.db.execute("SELECT * FROM queue_items WHERE device=? AND state='pending'", (device,)).fetchall():
                self.db.execute("UPDATE queue_items SET state='failed',reason='device_revoked' WHERE id=?", (row["id"],))
                self.core.store.event(row["task_id"], "queue_failed", {"queue_id": row["id"], "reason": "device_revoked"}, outcome="denied", reason="device_revoked")
                self.core.review_failed(row["task_id"])
        peer = self.peers.get(device)
        entry = self.service.registry.entries.get("relay:" + device)
        if entry:
            entry.update(ready=False, loaded=None, reason="device_revoked")
        if peer:
            self.disconnect(peer, "device_revoked")
            peer.writer.transport.abort()
        return {"device": device, "state": "revoked"}

    def allowed(self, device):
        row = self.db.execute("SELECT * FROM devices WHERE id=? AND state='approved'", (device,)).fetchone()
        if row is None:
            raise ProtocolError("Device is not approved")
        return row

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
        entry = self.service.registry.entries.get("relay:" + peer.device)
        if entry:
            entry.update(ready=False, loaded=None, reason=reason)
        if peer.pending:
            self.core.fail_request(peer.pending, reason, "failed")
        if peer.future and not peer.future.done():
            peer.future.set_exception(ProviderError("Relay connection lost"))

    async def handle(self, reader, writer):
        task = asyncio.current_task()
        if len(self.clients) >= 32:
            writer.transport.abort(); return
        self.clients.add(task)
        peer = None
        try:
            first = await read(reader, 3)
            if first["kind"] == "join":
                await send(writer, await self.join(first))
                return
            if first["kind"] != "hello":
                raise ProtocolError("Expected Relay hello")
            row = self.allowed(first["device"])
            certificate = writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
            if not certificate or not hmac.compare_digest(hashlib.sha256(certificate).hexdigest(), row["fingerprint"]):
                raise ProtocolError("TLS client identity mismatch")
            if row["id"] in self.peers:
                raise ProtocolError("Device is already connected")
            peer = Peer(row["id"], reader, writer)
            self.peers[peer.device] = peer
            await send(writer, message("welcome", device=peer.device))
            while True:
                value = await read(reader)
                row = self.allowed(peer.device)  # Revocation applies to every message.
                kind = value["kind"]
                if kind == "inventory":
                    if value["revision"] <= peer.revision:
                        raise ProtocolError("Stale inventory revision")
                    peer.revision, peer.last_inventory = value["revision"], time.monotonic()
                    self.db.execute("UPDATE devices SET last_seen=?,model=?,inventory_revision=inventory_revision+1 WHERE id=?", (time.time(), value["model"], peer.device))
                    provider = "relay:" + peer.device
                    self.cancel_reconnect_until.pop(peer.device, None)
                    self.service.registry.relay_seen[provider] = peer.last_inventory
                    self.service.registry.entries[provider] = self.entry({**dict(row), "model": value["model"]},
                        value["loaded"], value["context_tokens"], None if value["ready"] else "model_unavailable", value["ready"])
                    self.service.pump()
                elif kind == "ping":
                    await send(writer, message("pong"))
                elif kind in ("ack", "chunk", "result", "error"):
                    if value["request_id"] != peer.pending or peer.future is None or peer.future.done():
                        raise ProtocolError("Unexpected or duplicate attempt")
                    if kind == "ack":
                        if peer.acked: raise ProtocolError("Duplicate acknowledgement")
                        peer.acked = True
                    elif kind == "chunk":
                        if not peer.acked: raise ProtocolError("Stream before acknowledgement")
                        if not self.core.stream(peer.pending, value["sequence"], value["text"]):
                            raise ProtocolError("Inactive stream")
                    elif kind == "result":
                        if not peer.acked: raise ProtocolError("Result before acknowledgement")
                        peer.future.set_result(value["payload"].encode())
                    else:
                        error = OutputLimitExceeded if value["reason"] == "output_limit" else ProviderError
                        peer.future.set_exception(error("Relay declined or failed work"))
                else:
                    raise ProtocolError("Unexpected Relay operation")
        except (StoreError, OSError, ValueError, TimeoutError, asyncio.IncompleteReadError):
            pass
        except sqlite3.Error:
            self.service.failed = True; self.service.stop.set()
        finally:
            if peer: self.disconnect(peer)
            writer.close()
            try: await asyncio.wait_for(writer.wait_closed(), 1)
            except (OSError, TimeoutError): writer.transport.abort()
            self.clients.discard(task)

    async def complete(self, request, payload):
        peer = self.peers.get(request["device"])
        self.allowed(request["device"])
        if peer is None or time.monotonic() - peer.last_inventory > STALE_SECONDS or peer.pending:
            raise ProviderError("Relay unavailable")
        peer.pending, peer.acked = request["id"], False
        future = peer.future = asyncio.get_running_loop().create_future()
        try:
            await send(peer.writer, message("dispatch", request_id=request["id"], model=request["model"],
                payload=payload.decode(), timeout=max(1, min(90, math.ceil(request["deadline"] - time.time())))))
            return await future
        finally:
            # Close on cancellation/timeout. Reconnect cannot resurrect this attempt.
            if not future.done() or future.cancelled():
                peer.writer.transport.abort()
            peer.pending, peer.future = None, None

    def cancel(self, device, request_id):
        peer = self.peers.get(device)
        if peer and peer.pending == request_id:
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
