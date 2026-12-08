"""Windows Core storage uses private ACLs and an exclusive byte-range lock."""
import msvcrt
import os
from pathlib import Path

from .errors import StoreError
from .relay_files import check as check_file, directory


def export_invite(filename, mesh):
    """Create a new local file with a protected DACL before writing any token."""
    import ctypes as c
    from ctypes import wintypes as w
    from .windows_security import api, user_sid
    from .wire import encode

    class Attributes(c.Structure):
        _fields_ = [("size", w.DWORD), ("descriptor", c.c_void_p), ("inherit", w.BOOL)]

    path = Path(filename)
    advapi, kernel = api()
    kernel.GetDriveTypeW.argtypes = [w.LPCWSTR]
    if (not path.is_absolute() or len(path.drive) != 2 or kernel.GetDriveTypeW(path.anchor) != 3
            or path.suffix.lower() != ".json" or any(":" in part or part == ".." for part in path.parts[1:])):
        raise StoreError("Choose a new .json file on a local fixed disk.")
    try:
        for parent in reversed(path.parents):
            if parent.lstat().st_file_attributes & 0x400 or (parent / ".git").exists():
                raise StoreError("Save outside repositories and linked folders.")
        descriptor = c.c_void_p()
        convert = advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW
        convert.argtypes = [w.LPCWSTR, w.DWORD, c.POINTER(c.c_void_p), c.c_void_p]
        if not convert(f"D:P(A;;FA;;;{user_sid(advapi, kernel)})", 1, c.byref(descriptor), None):
            raise StoreError("Cannot create a private invitation ACL.")
        try:
            attrs = Attributes(c.sizeof(Attributes), descriptor, False)
            create = kernel.CreateFileW
            create.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, c.POINTER(Attributes), w.DWORD, w.DWORD, w.HANDLE]
            create.restype = w.HANDLE
            handle = create(str(path), 0x40000000, 0, c.byref(attrs), 1, 0x80, None)
            if handle == w.HANDLE(-1).value:
                raise StoreError("Choose a new invitation filename in a writable folder.")
        finally:
            kernel.LocalFree(descriptor)
        try:
            fd = msvcrt.open_osfhandle(handle, os.O_WRONLY | os.O_BINARY)
        except BaseException:
            kernel.CloseHandle(handle)
            raise
        with os.fdopen(fd, "wb") as file:
            check_file(path)
            invitation = mesh.invite()
            file.write(encode(invitation, 4096))
        return {"expires_at": invitation["expires_at"]}
    except (OSError, ValueError):
        raise StoreError("Cannot write a private invitation. Choose a new local file.") from None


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
