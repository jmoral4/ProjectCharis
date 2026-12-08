"""Windows Core storage uses private ACLs and an exclusive byte-range lock."""
import msvcrt
import os
from pathlib import Path

from .errors import StoreError
from .relay_files import check as check_file, checked_parents, directory


def export_invite(filename, mesh):
    """Create a new local file with a protected DACL before writing any token."""
    from ctypes import wintypes as w
    from .windows_security import api, create_file, delete_on_close
    from .wire import encode

    path = Path(filename)
    _, kernel = api()
    kernel.GetDriveTypeW.argtypes = [w.LPCWSTR]
    if (not path.is_absolute() or len(path.drive) != 2 or kernel.GetDriveTypeW(path.anchor) != 3
            or path.suffix.lower() != ".json" or any(":" in part or part == ".." for part in path.parts[1:])):
        raise StoreError("Choose a new .json file on a local fixed disk.")
    try:
        with checked_parents(path):
            if any((parent / ".git").exists() for parent in path.parents):
                raise StoreError("Save outside repositories and linked folders.")
            fd = create_file(path, exclusive=True)
            try:
                # Closing on failure (including process death) discards this
                # exact file; no path-based cleanup can delete a replacement.
                delete_on_close(fd, True)
                with os.fdopen(fd, "wb", closefd=False) as file:
                    invitation = mesh.invite()
                    file.write(encode(invitation, 4096))
                    file.flush()
                    os.fsync(fd)
                delete_on_close(fd, False)
            finally:
                os.close(fd)
        return {"expires_at": invitation["expires_at"]}
    except (OSError, ValueError):
        raise StoreError("Cannot write a private invitation. Choose a new local file.") from None


def acquire(path, files):
    from .windows_security import create_file, open_file
    path = directory(path)
    lock = path / "core.lock"
    with checked_parents(lock):
        try:
            fd = create_file(lock, read_write=True)
        except FileExistsError:
            fd = open_file(lock, read_write=True)
    try:
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            raise StoreError("Another Charis Core owns this state directory.") from None
        for name in files:
            if name == lock.name:
                continue
            try:
                check_file(path / name)
            except FileNotFoundError:
                pass
        return fd
    except BaseException:
        os.close(fd)
        raise
