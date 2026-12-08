"""Private POSIX state shared by Core, its clients and the standalone Relay."""
import ctypes
import errno
from functools import cache
import os
import sqlite3
import stat
import sys

from .errors import StoreError


@cache
def _acl_library():
    try:
        lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
        lib.acl_get_fd.argtypes = [ctypes.c_int]
        lib.acl_get_fd.restype = ctypes.c_void_p
        lib.acl_get_link_np.argtypes = [ctypes.c_char_p, ctypes.c_int]
        lib.acl_get_link_np.restype = ctypes.c_void_p
        lib.acl_free.argtypes = [ctypes.c_void_p]
        lib.acl_free.restype = ctypes.c_int
        return lib
    except (AttributeError, OSError):
        raise StoreError("Cannot verify macOS extended ACLs.") from None


def check_acl(target):
    """Reject any macOS extended ACL, without resolving principals or editing it."""
    if sys.platform != "darwin":
        return
    lib = _acl_library()
    ctypes.set_errno(0)
    if isinstance(target, int):
        acl = lib.acl_get_fd(target)
    else:
        # A filesystem socket cannot be opened as an ordinary file. The caller
        # checks its lstat identity around this no-follow metadata query.
        acl = lib.acl_get_link_np(os.fsencode(target), 0x100)  # ACL_TYPE_EXTENDED
    if acl:
        lib.acl_free(acl)
        raise StoreError("Private state must not have a macOS extended ACL.")
    # Darwin's filesec_get_property reports ENOENT for an absent FILESEC_ACL.
    # Permission errors, unsupported queries and ambiguous NULL are not success.
    if ctypes.get_errno() != errno.ENOENT:
        raise StoreError("Cannot verify macOS extended ACLs.")


def _check_mode(info, directory):
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if (not kind(info.st_mode) or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != (0o700 if directory else 0o600)
            or (not directory and info.st_nlink != 1)):
        raise StoreError("State must be owner-owned, with mode 0700 directories and 0600 regular files; links are forbidden.")


def open_private(path, flags=os.O_RDONLY, *, directory=False, dir_fd=None):
    """Return a checked descriptor. Never follow a final link or wait on a FIFO."""
    if not flags & os.O_EXCL:
        try:
            _check_mode(os.stat(path, dir_fd=dir_fd, follow_symlinks=False), directory)
        except FileNotFoundError:
            if not flags & os.O_CREAT:
                raise
    flags |= os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    fd = os.open(path, flags | (os.O_DIRECTORY if directory else 0), 0o600, dir_fd=dir_fd)
    try:
        _check_mode(os.fstat(fd), directory)
        check_acl(fd)
        return fd
    except BaseException:
        os.close(fd)
        raise


def check_private(path, *, directory=False, dir_fd=None):
    if sys.platform == "darwin":
        os.close(open_private(path, directory=directory, dir_fd=dir_fd))
    else:
        _check_mode(os.stat(path, dir_fd=dir_fd, follow_symlinks=False), directory)


def open_state_file(path, flags, *, dir_fd=None):
    if dir_fd is not None:
        if sys.platform == "darwin":
            _check_mode(os.fstat(dir_fd), directory=True)
            check_acl(dir_fd)
        return open_private(path.name, flags, dir_fd=dir_fd)
    if sys.platform != "darwin":
        return open_private(path, flags)
    # Includes lock-free readers (notably Relay status): the directory must
    # neither grant access itself nor pass an inheritable ACL to new children.
    parent = open_private(path.parent, directory=True)
    try:
        return open_private(path.name, flags, dir_fd=parent)
    finally:
        os.close(parent)


def open_database(path, directory_fd):
    """Check recovery files under the state lock before SQLite can touch them."""
    for suffix in ("-journal", "-wal", "-shm"):
        try:
            check_private(path.name + suffix, dir_fd=directory_fd)
        except FileNotFoundError:
            pass
    os.close(open_private(path.name, os.O_RDWR | os.O_CREAT, dir_fd=directory_fd))
    # SQLite reopens by name in the checked owner-only directory; its new
    # journals inherit no macOS ACL and take permissions from the database.
    return sqlite3.connect(path.absolute().as_uri() + "?mode=rw", uri=True, isolation_level=None)
