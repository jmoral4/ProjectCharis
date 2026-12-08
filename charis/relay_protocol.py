"""Relay protocol 5: verify managed runtimes before disclosing material."""
import asyncio
import ipaddress
import re
import struct
from .wire import ProtocolError, encode, decode, frame

VERSION = 5
WORK_ROLES = ("answer", "main", "reviewer")  # main includes post-review synthesis
MAX_FRAME = 512 * 1024  # Escaped 64 KiB inference envelope plus transport metadata.
MAX_JOIN_FRAME = 16 * 1024  # PEM CSR, bounded label and invitation.
MAX_HELLO_FRAME = 256
HEARTBEAT_SECONDS = 5
STALE_SECONDS = 20


def message(kind, **fields):
    return {"v": VERSION, "kind": kind, **fields}


def bind_address(host):
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        raise ProtocolError("Enter a local IP address.") from None
    effective = getattr(address, "ipv4_mapped", None) or address
    if effective.is_unspecified or effective.is_multicast or str(effective) == "255.255.255.255":
        raise ProtocolError("Choose one local interface, not a wildcard, broadcast or multicast address.")
    return str(address)


def peer_certificate(writer):
    tls = writer.get_extra_info("ssl_object")
    if tls is None:
        raise ProtocolError("Missing Relay TLS transport")
    return tls.getpeercert(binary_form=True)


def envelope_role(payload):
    if "work" not in payload:
        return "answer"
    work = payload["work"]
    if type(work) is not dict or work.get("role") not in ("main", "reviewer"):
        raise ProtocolError("Invalid structured work role")
    return work["role"]


def validate(value):
    shapes = {
        "join": {"token", "label", "csr"}, "joined": {"device", "certificate", "ca", "fingerprint"},
        "hello": {"device"}, "welcome": {"device"},
        "inventory": {"revision", "model", "loaded", "ready", "context_tokens", "roles"},
        "dispatch": {"request_id", "model", "payload", "timeout"},
        "ack": {"request_id"}, "chunk": {"request_id", "sequence", "text"},
        "result": {"request_id", "payload"},
        "error": {"request_id", "reason"}, "ping": set(), "pong": set(),
    }
    shapes["managed_inventory"] = shapes["inventory"] | {"runtime"}
    shapes["prepare"] = {"request_id", "runtime", "role", "model"}
    shapes["bound"] = shapes["prepare"]
    shapes["bound_dispatch"] = shapes["dispatch"] | {"runtime", "role"}
    if (type(value) is not dict or type(value.get("v")) is not int or value["v"] != VERSION
            or type(value.get("kind")) is not str or value["kind"] not in shapes
            or set(value) != shapes[value["kind"]] | {"v", "kind"}):
        raise ProtocolError("Invalid Relay message or version")
    for field in ("device", "request_id"):
        if field in value and (type(value[field]) is not str or not re.fullmatch("[0-9a-f]{32}", value[field])):
            raise ProtocolError("Invalid Relay identifier")
    for field, limit in (("model", 256), ("label", 80), ("csr", 8192), ("certificate", 8192),
                         ("ca", 8192), ("payload", 65536), ("text", 65536)):
        if field in value and (type(value[field]) is not str or not value[field]
                               or len(value[field].encode("utf-8")) > limit):
            raise ProtocolError("Invalid Relay text")
    for field in ("model", "label"):
        if field in value and any(ord(c) < 32 or ord(c) == 127 for c in value[field]):
            raise ProtocolError("Invalid Relay label")
    for field in ("token", "fingerprint", "runtime"):
        if field in value and (type(value[field]) is not str or not re.fullmatch("[0-9a-f]{64}", value[field])):
            raise ProtocolError("Invalid pairing value")
    for field, maximum in (("revision", 2**63 - 1), ("sequence", 4096), ("timeout", 90)):
        if field in value and (type(value[field]) is not int or not 0 < value[field] <= maximum):
            raise ProtocolError("Invalid Relay counter")
    for field in ("loaded", "ready"):
        if field in value and type(value[field]) is not bool:
            raise ProtocolError("Invalid provider readiness")
    if "role" in value and value["role"] not in ("answer", "reviewer"):
        raise ProtocolError("Unsupported managed role")
    if "roles" in value:
        roles = value["roles"]
        if (type(roles) is not list or not 1 <= len(roles) <= len(WORK_ROLES)
                or any(type(role) is not str or role not in WORK_ROLES for role in roles)
                or len(set(roles)) != len(roles)):
            raise ProtocolError("Invalid Relay work roles")
    if "context_tokens" in value and value["context_tokens"] is not None:
        if type(value["context_tokens"]) is not int or not 0 < value["context_tokens"] <= 2**31:
            raise ProtocolError("Invalid context limit")
    if "reason" in value and value["reason"] not in ("busy", "model_unavailable", "unsupported_role", "provider_failed", "output_limit", "uncertain", "cancelled"):
        raise ProtocolError("Invalid Relay outcome")
    return value


async def read(reader, timeout=STALE_SECONDS, *, limit=MAX_FRAME):
    async def receive():
        size = struct.unpack("!I", await reader.readexactly(4))[0]
        if not 0 < size <= limit:
            raise ProtocolError("Relay frame exceeds limit")
        return validate(decode(await reader.readexactly(size)))
    return await asyncio.wait_for(receive(), timeout)


async def send(writer, value):
    writer.write(frame(encode(validate(value), MAX_FRAME)))
    await asyncio.wait_for(writer.drain(), 3)


class Sender:
    """Keep complete write/drain operations ordered on a shared TLS stream."""
    def __init__(self, writer):
        self.writer = writer
        self.lock = asyncio.Lock()

    async def __call__(self, value, *, cancel=None, guard=None):
        async with self.lock:
            if cancel is not None and cancel.is_set():
                raise ProtocolError("Relay attempt is no longer active")
            if guard is not None:
                guard()  # No suspension between authorization and writer.write.
            await send(self.writer, value)
