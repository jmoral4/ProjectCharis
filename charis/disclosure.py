"""Core-owned host trust, release admission and one-use disclosure."""
import asyncio
import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass

from .fixtures import DEVELOPMENT_FIXTURE
from .errors import StoreError
from .release import require_release
from .wire import encode
from .windows_contained import MODEL


NO_DISCLOSURE = "No managed disclosure for that attempt"


@dataclass(frozen=True)
class HostTrust:
    fingerprint: str
    runtime: str
    expires: float
    wall_expires: float
    decision: str


class Disclosures:
    def __init__(self, mesh):
        self.mesh = mesh
        self.core = mesh.core
        self.db = mesh.db
        self.hosts = {}
        self.pins = {}
        self.private = {}
        self.pending = {}

    def trust_host(self, device, fingerprint, runtime):
        peer = self.mesh.peers.get(device)
        if (not peer or peer.pending or peer.runtime != runtime
                or not hmac.compare_digest(self.mesh.allowed(device)["fingerprint"], fingerprint)):
            raise StoreError("Expected an idle connected Relay with matching certificate and runtime")
        self.forget_host(device)
        trust = HostTrust(fingerprint, runtime, time.monotonic() + 900, time.time() + 900, secrets.token_hex(16))
        self.hosts[device] = trust
        peer.host_decision = trust.decision
        return {"synthetic_only": True, "valid_seconds": 900, "host_decision": trust.decision}

    def forget_host(self, device):
        self.private.pop(device, None)
        self.hosts.pop(device, None)
        for role in ("answer", "reviewer"):
            self.pins.pop((device, role), None)

    def trusted(self, device, fingerprint, runtime):
        trust = self.hosts.get(device)
        if (trust and trust.fingerprint == fingerprint and trust.runtime == runtime
                and time.monotonic() < trust.expires and time.time() < trust.wall_expires):
            return trust
        return None

    def host_status(self, device):
        row = self.mesh.allowed(device)
        trust = self.hosts.get(device)
        if trust and self.trusted(device, row["fingerprint"], trust.runtime):
            status = {"device": device, "synthetic_only": True, "trusted": True,
                      "fingerprint": trust.fingerprint, "runtime": trust.runtime,
                      "host_decision": trust.decision, "expires": trust.wall_expires}
            if device in self.private:
                try:
                    release = self.check_private(self.mesh.peers.get(device), device, "answer")
                except StoreError:
                    self.private.pop(device, None)
                else:
                    status.update(synthetic_only=False, private_role="answer", report=release.report,
                                  private_expires=min(release.expires, trust.wall_expires))
            return status
        return {"device": device, "synthetic_only": True, "trusted": False}

    def pin(self, device, fingerprint, runtime, role):
        # A short-lived, independently compared test pin, never release evidence.
        if (role not in ("answer", "reviewer")
                or not hmac.compare_digest(self.mesh.allowed(device)["fingerprint"], fingerprint)):
            raise StoreError("Invalid runtime destination or role")
        if any(item["device"] == device and item["role"] == role
               for item, _ in self.pending.values()):
            raise StoreError("Cancel the current attempt before changing its pin")
        if role == "answer":
            self.private.pop(device, None)
        self.pins[device, role] = (fingerprint, runtime, time.monotonic() + 900)
        return {"synthetic_only": True, "valid_seconds": 900}

    def pin_private(self, device, fingerprint, runtime, host_decision, report):
        release = require_release(runtime, report)
        peer = self.mesh.peers.get(device)
        trust = self.trusted(device, fingerprint, runtime)
        if (not trust or trust.decision != host_decision or not peer
                or peer.host_decision != host_decision or peer.pending or peer.runtime != runtime):
            raise StoreError("Private pin requires the current idle trusted Relay")
        self.pin(device, fingerprint, runtime, "answer")
        self.private[device] = (peer, trust, release)
        return {"device": device, "role": "answer", "report": report,
                "host_decision": host_decision, "expires": min(trust.wall_expires, release.expires)}

    def check_private(self, peer, device, role):
        binding = self.private.get(device)
        if role != "answer" or not binding or not peer or binding[0] is not peer:
            raise StoreError("Missing private answer pin for this connection")
        _, trust, release = binding
        if (self.hosts.get(device) is not trust or peer.host_decision != trust.decision
                or peer.runtime != release.runtime
                or require_release(peer.runtime, release.report) != release):
            raise StoreError("Private release or trust changed")
        return release

    def start_development(self, device, fingerprint, runtime, objective):
        peer = self.mesh.peers.get(device)
        if (not peer or peer.runtime != runtime or len(peer.development) >= 64
                or not hmac.compare_digest(self.mesh.allowed(device)["fingerprint"], fingerprint)):
            raise StoreError("Check the connected Relay certificate, runtime and development chat limit")
        task = self.core.new(objective, development_device=device)
        peer.development[task] = (fingerprint, runtime, secrets.token_hex(16))
        return task

    def check_development(self, peer, request, role):
        device = request["device"]
        grant = peer.development.get(request["task_id"]) if peer else None
        if (not grant or self.mesh.peers.get(device) is not peer or role != "answer"
                or request["model"] != MODEL or request["provider"] != "relay:" + device
                or self.mesh.allowed(device)["fingerprint"] != grant[0] or peer.runtime != grant[1]):
            raise StoreError("Development authorization ended. Start a new development chat.")
        return grant

    def mode(self, request):
        row = self.db.execute("""SELECT s.mode,s.fixture_id FROM sessions s JOIN tasks t ON t.session_id=s.id
                                 WHERE t.id=?""", (request["task_id"],)).fetchone()
        if not row or row["mode"] not in ("regular", "synthetic"):
            raise StoreError("Missing or unknown disclosure mode")
        if row["mode"] == "synthetic" and row["fixture_id"] == DEVELOPMENT_FIXTURE:
            return "development"
        return row["mode"]

    def check(self, peer, request, role, *, mode=None):
        if mode is None:
            mode = self.mode(request)
        if mode == "development":
            return self.check_development(peer, request, role)
        device = request["device"]
        pin = self.pins.get((device, role))
        if (not pin or request["model"] != MODEL
                or not hmac.compare_digest(self.mesh.allowed(device)["fingerprint"], pin[0])
                or peer.runtime != pin[1] or time.monotonic() >= pin[2]):
            raise StoreError("Missing, expired or changed runtime pin")
        trust = self.trusted(device, pin[0], pin[1])
        if self.mesh.peers.get(device) is not peer or not trust:
            raise StoreError("Missing, expired or changed Relay host trust")
        if mode == "regular":
            self.check_private(peer, device, role)
        elif mode != "synthetic":
            raise StoreError("Unknown disclosure mode")
        return pin[0], pin[1], trust.decision

    def begin(self, peer, request, role, payload):
        mode = self.mode(request)
        fingerprint, runtime, binding = self.check(peer, request, role, mode=mode)
        item = {key: request[key] for key in ("task_id", "turn_id", "revision", "device", "model", "deadline")}
        item.update(request_id=request["id"], fingerprint=fingerprint, runtime=runtime,
                    host_decision=binding,
                    role=role, synthetic_only=True, payload=payload.decode())
        if mode == "development":
            item["development"] = True
        if mode == "regular":
            release = self.check_private(peer, request["device"], role)
            item.update(synthetic_only=False, report=release.report, release_expires=release.expires)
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

    def approve(self, request_id, scope, *, private=False, development=False):
        item, event = self.pending.get(request_id, (None, None))
        if not item or not hmac.compare_digest(scope, item["scope"]):
            raise StoreError("Unknown or changed disclosure")
        if private == item["synthetic_only"] or development != item.get("development", False):
            raise StoreError("Wrong disclosure approval type")
        if event.is_set():
            # Cancellation, disconnect and Relay errors also set the event.
            approved = self.db.execute("SELECT 1 FROM disclosures WHERE request_id=?", (request_id,)).fetchone()
            raise StoreError("Disclosure already approved" if approved else "Inactive disclosure")
        peer = self.mesh.peers.get(item["device"])
        request = self.core._request(request_id)
        if not peer or peer.pending != request_id or self.core.clock() >= item["deadline"] or not self.core._is_active(request):
            raise StoreError("Inactive disclosure")
        self.verify_scope(peer, request, item)
        with self.core.store._transaction():
            self.core.store.check_capacity()
            self.db.execute("INSERT INTO disclosures VALUES (?,?,?,?,?,?,'approved')",
                            (request_id, item["fingerprint"], item["runtime"], item["role"], scope, item["deadline"]))
            self.core.store.audit(item["task_id"], "disclosure", "accepted",
                                  "development_chat" if development else
                                  "private_answer_approved" if private else "owner_approved", request_id=request_id)
        event.set()
        return {"request_id": request_id, "state": "approved"}

    def verify_scope(self, peer, request, item):
        mode = self.mode(request)
        _, _, binding = self.check(peer, request, item["role"], mode=mode)
        if (mode == "development") != item.get("development", False):
            raise StoreError("Disclosure mode changed")
        if item["host_decision"] != binding or (mode != "regular") != item["synthetic_only"]:
            raise StoreError("Disclosure mode changed")
        if not item["synthetic_only"]:
            release = self.check_private(peer, request["device"], item["role"])
            if release.report != item["report"] or release.expires != item["release_expires"]:
                raise StoreError("Disclosure evidence changed")

    def consume(self, peer, request, role, payload):
        item, event = self.pending[request["id"]]
        self.verify_scope(peer, request, item)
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
