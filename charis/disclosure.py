"""Core-only synthetic qualification. No Relay assertion enables private use."""
import asyncio
import hashlib
import hmac
import time

from .errors import StoreError
from .wire import encode
from .windows_contained import MODEL


NO_DISCLOSURE = "No managed disclosure for that attempt"


class Disclosures:
    def __init__(self, mesh):
        self.mesh = mesh
        self.core = mesh.core
        self.db = mesh.db
        self.pins = {}
        self.pending = {}

    def pin(self, device, fingerprint, runtime, role):
        # A short-lived, independently compared test pin, never release evidence.
        if (role not in ("answer", "reviewer")
                or not hmac.compare_digest(self.mesh.allowed(device)["fingerprint"], fingerprint)):
            raise StoreError("Invalid runtime destination or role")
        if any(item["device"] == device and item["role"] == role
               for item, _ in self.pending.values()):
            raise StoreError("Cancel the current attempt before changing its pin")
        self.pins[device, role] = (fingerprint, runtime, time.monotonic() + 900)
        return {"synthetic_only": True, "valid_seconds": 900}

    def check(self, peer, request, role):
        device = request["device"]
        pin = self.pins.get((device, role))
        if (not pin or request["model"] != MODEL
                or not hmac.compare_digest(self.mesh.allowed(device)["fingerprint"], pin[0])
                or peer.runtime != pin[1] or time.monotonic() >= pin[2]):
            raise StoreError("Missing, expired or changed synthetic runtime pin")
        return pin

    def begin(self, peer, request, role, payload):
        fingerprint, runtime, _ = self.check(peer, request, role)
        item = {key: request[key] for key in ("task_id", "turn_id", "revision", "device", "model", "deadline")}
        item.update(request_id=request["id"], fingerprint=fingerprint, runtime=runtime,
                    role=role, synthetic_only=True, payload=payload.decode())
        item["scope"] = hashlib.sha256(encode(item, 512 * 1024)).hexdigest()
        event = asyncio.Event()
        self.pending[request["id"]] = item, event
        return item, event

    def preview(self, request_id):
        row = self.db.execute("SELECT * FROM disclosures WHERE request_id=?", (request_id,)).fetchone()
        if row:
            return dict(row)
        pending = self.pending.get(request_id)
        if not pending:
            raise StoreError(NO_DISCLOSURE)
        return dict(pending[0], state="pending")

    def approve(self, request_id, scope):
        item, event = self.pending.get(request_id, (None, None))
        if not item or not hmac.compare_digest(scope, item["scope"]):
            raise StoreError("Unknown or changed disclosure")
        if event.is_set():
            # Cancellation, disconnect and Relay errors also set the event.
            approved = self.db.execute("SELECT 1 FROM disclosures WHERE request_id=?", (request_id,)).fetchone()
            raise StoreError("Disclosure already approved" if approved else "Inactive disclosure")
        peer = self.mesh.peers.get(item["device"])
        request = self.core._request(request_id)
        if not peer or peer.pending != request_id or self.core.clock() >= item["deadline"] or not self.core._is_active(request):
            raise StoreError("Inactive disclosure")
        self.check(peer, request, item["role"])
        with self.core.store._transaction():
            self.core.store.check_capacity()
            self.db.execute("INSERT INTO disclosures VALUES (?,?,?,?,?,?,'approved')",
                            (request_id, item["fingerprint"], item["runtime"], item["role"], scope, item["deadline"]))
            self.core.store.audit(item["task_id"], "disclosure", "accepted", "owner_approved", request_id=request_id)
        event.set()
        return {"request_id": request_id, "state": "approved"}

    def consume(self, peer, request, role, payload):
        item, event = self.pending[request["id"]]
        self.check(peer, request, role)
        if not event.is_set() or payload != item["payload"].encode():
            raise StoreError("Disclosure changed")
        with self.core.store._transaction():
            changed = self.db.execute("""UPDATE disclosures SET state='consumed'
                WHERE request_id=? AND state='approved' AND scope=? AND role=?
                AND fingerprint=? AND runtime=? AND expires>?""",
                (request["id"], item["scope"], role, item["fingerprint"], peer.runtime, self.core.clock()))
            if changed.rowcount != 1:
                raise StoreError("Missing or stale disclosure approval")
            self.core.store.audit(request["task_id"], "disclosure", "accepted", "consumed_before_write",
                                  request_id=request["id"])

    def finish(self, request_id):
        pending = self.pending.pop(request_id, None)
        if pending and pending[1].is_set() and self.db.execute(
                "SELECT 1 FROM disclosures WHERE request_id=? AND state='approved'", (request_id,)).fetchone():
            with self.core.store._transaction():
                self.db.execute("UPDATE disclosures SET state='invalidated' WHERE request_id=? AND state='approved'",
                                (request_id,))
                self.core.store.audit(pending[0]["task_id"], "disclosure", "denied", "invalidated_unused",
                                      request_id=request_id)
