"""Portable bounded JSON frames shared by local IPC and Relay TLS."""
import json
import struct
from .errors import StoreError

MAX_JSON_DEPTH = 16

class ProtocolError(StoreError):
    pass


def encode(value, limit):
    # Build incrementally so oversized snapshots are rejected before transmission.
    pieces, size = [], 0
    for piece in json.JSONEncoder(ensure_ascii=True, allow_nan=False, separators=(",", ":")).iterencode(value):
        raw = piece.encode("utf-8")
        size += len(raw)
        if size > limit:
            raise ProtocolError("Response or command exceeds its size limit; use paginated events for large histories.")
        pieces.append(raw)
    return b"".join(pieces)


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ProtocolError("Duplicate JSON fields are not allowed.")
        result[key] = value
    return result


def _constant(value):
    raise ProtocolError("Invalid JSON number.")


def decode(raw):
    # Bound nesting before allocation; parser recursion limits vary by Python.
    depth, quoted, escaped = 0, False, False
    for byte in raw:
        if quoted:
            if escaped:
                escaped = False
            elif byte == 92:
                escaped = True
            elif byte == 34:
                quoted = False
        elif byte == 34:
            quoted = True
        elif byte in (91, 123):
            depth += 1
            if depth > MAX_JSON_DEPTH:
                raise ProtocolError("JSON nesting exceeds the protocol limit.")
        elif byte in (93, 125):
            depth -= 1
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_object, parse_constant=_constant)
    except (ValueError, UnicodeError, RecursionError):
        raise ProtocolError("Invalid UTF-8 JSON message.") from None


def frame(raw):
    return struct.pack("!I", len(raw)) + raw


def receive(sock, limit):
    def exact(size):
        data = bytearray()
        while len(data) < size:
            chunk = sock.recv(size - len(data))
            if not chunk:
                raise ProtocolError("Core disconnected; inspect status before retrying a command.")
            data.extend(chunk)
        return bytes(data)
    size = struct.unpack("!I", exact(4))[0]
    if not 0 < size <= limit:
        raise ProtocolError("Invalid message size.")
    return decode(exact(size))
