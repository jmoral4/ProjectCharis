"""Windows Core storage uses private ACLs and an exclusive byte-range lock."""
import msvcrt
import os

from .errors import StoreError
from .relay_files import check as check_file, directory


def acquire(path, files):
    directory(path)
    lock = path / "core.lock"
    try:
        fd = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        check_file(lock)
        fd = os.open(lock, os.O_RDWR)
    try:
        check_file(lock)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            raise StoreError("Another Charis Core owns this state directory.") from None
        for name in files:
            try:
                check_file(path / name)
            except FileNotFoundError:
                pass
        return fd
    except BaseException:
        os.close(fd)
        raise
