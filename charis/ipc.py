"""Bounded local owner protocol and kernel-backed peer identity checks."""

import ctypes
import os
from pathlib import Path
import socket
import stat
import struct
import sys

from . import posix_state
from .wire import MAX_JSON_DEPTH, ProtocolError, encode, decode, frame, receive


PROTOCOL_VERSION = 2
MAX_COMMAND_BYTES = 512 * 1024
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
IO_TIMEOUT = 3
SOCKET_NAME = "core.sock"


def require_owner_transport():
    if os.name != "posix":
        raise ProtocolError("The owner CLI requires a POSIX socket. Use Windows Desktop's private Core channel on Windows.")


def socket_path(state_dir):
    supplied = Path(state_dir).expanduser().absolute()
    return supplied.parent.resolve() / supplied.name / SOCKET_NAME


def check_socket(path):
    posix_state.check_private(path.parent, directory=True)
    info = path.lstat()
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
        raise ProtocolError("Core socket must be an owner-owned socket with mode 0600; links are forbidden.")
    if sys.platform == "darwin":
        posix_state.check_acl(path)
        current = path.lstat()
        if (info.st_nlink != 1 or not os.path.samestat(info, current)
                or info.st_ctime_ns != current.st_ctime_ns):
            raise ProtocolError("Core socket is linked or changed during validation.")
    return info


def peer_uid(sock):
    """Linux SO_PEERCRED, or macOS/BSD getpeereid; no permissions-only fallback."""
    if hasattr(socket, "SO_PEERCRED"):
        credentials = struct.Struct("iII")  # pid_t, uid_t, gid_t
        raw = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, credentials.size)
        return credentials.unpack(raw)[1]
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
    if sock is None:
        raise ProtocolError("Cannot verify a local peer without a transport socket.")
    if peer_uid(sock) != os.getuid():
        raise ProtocolError("The local peer is not the Core owner.")
