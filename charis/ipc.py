"""Bounded local owner protocol and kernel-backed peer identity checks."""

import ctypes
import os
from pathlib import Path
import socket
import stat
import struct

from .store import _check_private


PROTOCOL_VERSION = 2
MAX_COMMAND_BYTES = 512 * 1024
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
IO_TIMEOUT = 3
SOCKET_NAME = "core.sock"
MAX_JSON_DEPTH = 16


from .wire import ProtocolError, encode, decode, frame, receive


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
