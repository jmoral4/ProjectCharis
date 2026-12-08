"""Relay state contains public configuration and request IDs, never prompts/keys."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import stat
from .errors import StoreError
from .wire import decode


def check(path, directory=False):
    info = path.lstat()
    if (path.is_symlink() or getattr(info, "st_file_attributes", 0) & 0x400
            or not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))
            or (not directory and info.st_nlink != 1)):
        raise StoreError("Relay state must use ordinary files/directories, without links")
    if os.name != "nt" and (info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != (0o700 if directory else 0o600)):
        raise StoreError("Relay state requires owner-only permissions")
    if os.name == "nt":
        from .windows_security import verify
        verify(path)


def directory(path):
    path = Path(path).expanduser().absolute()
    # Reject linked ancestors too, except OS aliases resolved in the parent.
    path = path.parent.resolve() / path.name
    try:
        if os.name == "nt":
            from .windows_security import create_directory
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            create_directory(path)
        else:
            path.mkdir(mode=0o700, parents=True)
    except FileExistsError:
        pass
    check(path, True)
    return path


def write_new(path, data):
    if os.name == "nt":
        from .windows_security import create_file
        fd = create_file(path)
    else:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())


def ensure_private_database(path):
    """Pre-create a Windows SQLite database with TokenUser as the owner."""
    try:
        write_new(path, b"")
    except FileExistsError:
        pass
    check(path)


def read_json(path):
    check(path)
    with path.open("rb") as file:
        raw = file.read(65537)
    if len(raw) > 65536:
        raise StoreError("Relay configuration exceeds limit")
    return decode(raw)


def save_json(path, value):
    write_new(path, json.dumps(value, ensure_ascii=True).encode())


@contextmanager
def lock(path):
    path = directory(path)
    target = path / "relay.lock"
    try:
        write_new(target, b"0")
    except FileExistsError:
        pass
    check(target)
    with target.open("r+b") as file:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise StoreError("Another Relay command owns this state") from None
        yield path
