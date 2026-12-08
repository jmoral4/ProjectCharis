"""Relay state contains public configuration and request IDs, never prompts/keys."""
from contextlib import contextmanager
import errno
import json
import os
from pathlib import Path
import sqlite3
import sys
from . import posix_state
from .errors import StoreError
from .wire import decode


def state_path(path):
    path = Path(path).expanduser()
    if ".." in path.parts:
        raise StoreError("Private state paths must not contain '..'")
    path = path.absolute()
    if not path.name:
        raise StoreError("Choose a private state location below the filesystem root")
    # These two root-owned Darwin aliases occur in the system temp path. Never
    # resolve arbitrary components, including the user-selected final component.
    if sys.platform == "darwin" and len(path.parts) > 2 and path.parts[1] in ("tmp", "var"):
        alias = Path("/") / path.parts[1]
        if alias.is_symlink() and os.readlink(alias) in ("private" + str(alias), "/private" + str(alias)):
            path = Path("/private", *path.parts[1:])
    return path


@contextmanager
def checked_parents(path, *, create=False):
    if os.name == "nt":
        from .windows_security import parent_handles
        with parent_handles(path, create=create):
            yield None
        return
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open(path.anchor, flags)
    try:
        for component in path.parts[1:-1]:
            try:
                child = os.open(component, flags, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(component, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                child = os.open(component, flags, dir_fd=fd)
            except OSError as error:
                if error.errno in (errno.ENOTDIR, errno.ELOOP):
                    raise StoreError("Private state requires ordinary, unlinked parent directories") from None
                raise
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def check(path, directory=False):
    path = state_path(path)
    with checked_parents(path) as parent:
        if os.name == "nt":
            from .windows_security import verify
            verify(path, directory=directory)
        else:
            posix_state.check_private(path.name, directory=directory, dir_fd=parent)


def posix_directory_fd(path, *, create=False):
    with checked_parents(path, create=create) as parent:
        if create:
            try:
                os.mkdir(path.name, 0o700, dir_fd=parent)
            except FileExistsError:
                pass
        return posix_state.open_private(path.name, directory=True, dir_fd=parent)


def directory(path):
    path = state_path(path)
    if os.name == "nt":
        from .windows_security import create_directory, verify
        with checked_parents(path, create=True):
            try:
                create_directory(path)
            except FileExistsError:
                pass
            verify(path, directory=True)
    else:
        os.close(posix_directory_fd(path, create=True))
    return path


def write_new(path, data):
    path = state_path(path)
    with checked_parents(path) as parent:
        if os.name == "nt":
            from .windows_security import create_file
            fd = create_file(path)
        else:
            fd = posix_state.open_state_file(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, dir_fd=parent)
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


def _memory_temp_store(db):
    db.execute("PRAGMA temp_store=MEMORY")
    if (db.execute("PRAGMA temp_store").fetchone()[0] != 2
            or db.execute("SELECT sqlite_compileoption_used('TEMP_STORE=0')").fetchone()[0]):
        raise StoreError("SQLite must keep temporary tables and indexes in memory")


def open_database(path, directory_fd=None):
    """SQLite ultimately opens by name; callers hold the private state's writer lock."""
    path = state_path(path)
    if os.name == "nt":
        return open_windows_database(path)
    if directory_fd is not None:
        db = posix_state.open_database(path, directory_fd)
    else:
        parent = posix_directory_fd(path.parent)
        try:
            db = posix_state.open_database(path, parent)
        finally:
            os.close(parent)
    try:
        _memory_temp_store(db)
        return db
    except BaseException:
        db.close()
        raise


def open_windows_database(path):
    """Open an owner-checked database under the caller's exclusive state lock."""
    from .windows_security import verify
    path = state_path(path)
    with checked_parents(path):
        verify(path.parent, directory=True)
        return _open_windows_database(path)


def _open_windows_database(path):
    # Validate existing recovery data before SQLite can read or modify it.
    journal = Path(str(path) + "-journal")
    for sidecar in (journal, Path(str(path) + "-wal"), Path(str(path) + "-shm")):
        try:
            check(sidecar)
        except FileNotFoundError:
            pass
    ensure_private_database(path)
    db = sqlite3.connect(path.absolute().as_uri() + "?mode=rw", uri=True, isolation_level=None)
    try:
        _memory_temp_store(db)
        # Let SQLite recover a hot journal first. Recovery may remove that file.
        db.execute("PRAGMA user_version").fetchone()
        if db.execute("PRAGMA journal_mode=TRUNCATE").fetchone() != ("truncate",):
            raise StoreError("Cannot retain a private Windows rollback journal")
        # DELETE mode would recreate this with the token's default owner on
        # every transaction. TRUNCATE retains the verified file and its ACL.
        ensure_private_database(journal)
        return db
    except BaseException:
        db.close()
        raise


def _open_existing(path, *, writable=False):
    mode = "r+b" if writable else "rb"
    path = state_path(path)
    with checked_parents(path) as parent:
        if os.name == "nt":
            from .windows_security import open_file
            fd = open_file(path, read_write=writable)
        else:
            fd = posix_state.open_state_file(path, os.O_RDWR if writable else os.O_RDONLY, dir_fd=parent)
    return os.fdopen(fd, mode)


def read_config(path):
    with _open_existing(path) as file:
        raw = file.read(65537)
    if len(raw) > 65536:
        raise StoreError("Private configuration exceeds limit")
    return raw


def read_json(path):
    return decode(read_config(path))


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
    with _open_existing(target, writable=True) as file:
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
