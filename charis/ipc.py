"""Bounded local owner protocol and kernel-backed peer identity checks."""

import ctypes
import json
import os
from pathlib import Path
import socket
import stat
import struct

from .store import StoreError, _check_private


PROTOCOL_VERSION = 1
MAX_COMMAND_BYTES = 512 * 1024
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
IO_TIMEOUT = 3
SOCKET_NAME = "core.sock"
MAX_JSON_DEPTH = 16


class ProtocolError(StoreError):
    pass


def socket_path(state_dir):
    supplied = Path(state_dir).expanduser().absolute()
    return supplied.parent.resolve() / supplied.name / SOCKET_NAME


def check_socket(path):
    _check_private(path.parent.lstat(), directory=True)
    info = path.lstat()
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
        raise ProtocolError("Core socket must be an owner-owned socket with mode 0600; links are forbidden.")
    return info


def peer_uid(sock):
    """Linux SO_PEERCRED, or macOS/BSD getpeereid; no permissions-only fallback."""
    if hasattr(socket, "SO_PEERCRED"):
        raw = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        return struct.unpack("3i", raw)[1]
    libc = ctypes.CDLL(None, use_errno=True)
    try:
        getpeereid = libc.getpeereid
    except AttributeError:
        raise ProtocolError("This OS does not provide supported local peer credentials.") from None
    getpeereid.argtypes = (ctypes.c_int, ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint))
    getpeereid.restype = ctypes.c_int
    uid, gid = ctypes.c_uint(), ctypes.c_uint()
    if getpeereid(sock.fileno(), ctypes.byref(uid), ctypes.byref(gid)) != 0:
        raise ProtocolError("Cannot verify local peer credentials.")
    return uid.value


def require_owner(sock):
    if peer_uid(sock) != os.getuid():
        raise ProtocolError("The local peer is not the Core owner.")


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
