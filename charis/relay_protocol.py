"""Relay protocol 3: readiness is distinct from resident model weights."""
import asyncio
import re
import struct
from .wire import ProtocolError, encode, decode, frame

VERSION = 3
MAX_FRAME = 512 * 1024  # Escaped 64 KiB inference envelope plus transport metadata.
HEARTBEAT_SECONDS = 5
STALE_SECONDS = 20


def message(kind, **fields):
    return {"v": VERSION, "kind": kind, **fields}


def validate(value):
    shapes = {
        "join": {"token", "label", "csr"}, "joined": {"device", "certificate", "ca", "fingerprint"},
        "hello": {"device"}, "welcome": {"device"},
        "inventory": {"revision", "model", "loaded", "ready", "context_tokens"},
        "dispatch": {"request_id", "model", "payload", "timeout"},
        "ack": {"request_id"}, "chunk": {"request_id", "sequence", "text"},
        "result": {"request_id", "payload"}, "cancel": {"request_id"},
        "error": {"request_id", "reason"}, "ping": set(), "pong": set(),
    }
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
    for field in ("token", "fingerprint"):
        if field in value and (type(value[field]) is not str or not re.fullmatch("[0-9a-f]{64}", value[field])):
            raise ProtocolError("Invalid pairing value")
    for field, maximum in (("revision", 2**63 - 1), ("sequence", 4096), ("timeout", 90)):
        if field in value and (type(value[field]) is not int or not 0 < value[field] <= maximum):
            raise ProtocolError("Invalid Relay counter")
    for field in ("loaded", "ready"):
        if field in value and type(value[field]) is not bool:
            raise ProtocolError("Invalid provider readiness")
    if "context_tokens" in value and value["context_tokens"] is not None:
        if type(value["context_tokens"]) is not int or not 0 < value["context_tokens"] <= 2**31:
            raise ProtocolError("Invalid context limit")
    if "reason" in value and value["reason"] not in ("busy", "model_unavailable", "provider_failed", "output_limit", "uncertain", "cancelled"):
        raise ProtocolError("Invalid Relay outcome")
    return value


async def read(reader, timeout=STALE_SECONDS):
    async def receive():
        size = struct.unpack("!I", await reader.readexactly(4))[0]
        if not 0 < size <= MAX_FRAME:
            raise ProtocolError("Relay frame exceeds limit")
        return validate(decode(await reader.readexactly(size)))
    return await asyncio.wait_for(receive(), timeout)


async def send(writer, value):
    writer.write(frame(encode(validate(value), MAX_FRAME)))
    await asyncio.wait_for(writer.drain(), 3)
