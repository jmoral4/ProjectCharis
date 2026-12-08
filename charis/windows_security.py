"""Owner-only Windows state ACLs. Imported only on Windows; no pywin32 required."""
from contextlib import contextmanager, ExitStack
import ctypes as C
import os
from ctypes import wintypes as W
from .errors import StoreError


def api():
    advapi = C.WinDLL("advapi32", use_last_error=True)
    kernel = C.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = W.HANDLE
    kernel.CloseHandle.argtypes = [W.HANDLE]
    kernel.LocalFree.argtypes = [C.c_void_p]
    advapi.ConvertSidToStringSidW.argtypes = [C.c_void_p, C.POINTER(W.LPWSTR)]
    advapi.ConvertSidToStringSidW.restype = W.BOOL
    return advapi, kernel


def sid_string(pointer, advapi, kernel):
    value = W.LPWSTR()
    if not advapi.ConvertSidToStringSidW(pointer, C.byref(value)):
        raise StoreError("Cannot inspect Windows state ownership")
    try: return value.value
    finally: kernel.LocalFree(C.cast(value, C.c_void_p))


def user_sid(advapi, kernel):
    token = W.HANDLE()
    advapi.OpenProcessToken.argtypes = [W.HANDLE, W.DWORD, C.POINTER(W.HANDLE)]
    advapi.OpenProcessToken.restype = W.BOOL
    advapi.GetTokenInformation.argtypes = [W.HANDLE, C.c_int, C.c_void_p, W.DWORD, C.POINTER(W.DWORD)]
    advapi.GetTokenInformation.restype = W.BOOL
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 8, C.byref(token)):
        raise StoreError("Cannot inspect Windows account")
    try:
        length = W.DWORD()
        advapi.GetTokenInformation(token, 1, None, 0, C.byref(length))
        data = C.create_string_buffer(length.value)
        if not advapi.GetTokenInformation(token, 1, data, length, C.byref(length)):
            raise StoreError("Cannot inspect Windows account token")
        return sid_string(C.c_void_p.from_buffer(data).value, advapi, kernel)
    finally: kernel.CloseHandle(token)


class Attributes(C.Structure):
    _fields_ = [("size", W.DWORD), ("descriptor", C.c_void_p), ("inherit", W.BOOL)]


@contextmanager
def private_attributes(advapi, kernel, *, directory=False):
    # TokenOwner may be Administrators on elevated runners. Supply TokenUser
    # and a protected DACL at creation, never change an existing object's owner.
    sid = user_sid(advapi, kernel)
    acl = f"(A;OICI;FA;;;{sid})(A;OICI;FA;;;SY)" if directory else f"(A;;FA;;;{sid})"
    descriptor = C.c_void_p()
    convert = advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert.argtypes = [W.LPCWSTR, W.DWORD, C.POINTER(C.c_void_p), C.c_void_p]
    convert.restype = W.BOOL
    if not convert(f"O:{sid}D:P{acl}", 1, C.byref(descriptor), None):
        raise StoreError("Cannot create private Windows state ACL")
    try:
        yield Attributes(C.sizeof(Attributes), descriptor, False)
    finally:
        kernel.LocalFree(descriptor)


def create_directory(path):
    advapi, kernel = api()
    kernel.CreateDirectoryW.argtypes = [W.LPCWSTR, C.POINTER(Attributes)]
    kernel.CreateDirectoryW.restype = W.BOOL
    with private_attributes(advapi, kernel, directory=True) as attrs:
        if not kernel.CreateDirectoryW(str(path), C.byref(attrs)):
            raise C.WinError(C.get_last_error())


class FileInformation(C.Structure):
    _fields_ = [("attributes", W.DWORD), ("creation", W.FILETIME), ("access", W.FILETIME),
                ("write", W.FILETIME), ("volume", W.DWORD), ("size_high", W.DWORD),
                ("size_low", W.DWORD), ("links", W.DWORD), ("index_high", W.DWORD), ("index_low", W.DWORD)]


def _handle(kernel, path, access, *, attrs=None, exclusive=False):
    create = kernel.CreateFileW
    create.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, C.POINTER(Attributes), W.DWORD, W.DWORD, W.HANDLE]
    create.restype = W.HANDLE
    # OPEN_REPARSE_POINT inspects the final component; BACKUP_SEMANTICS permits
    # directory handles. Never share deletion/rename of an object being checked.
    handle = create(str(path), access, 0 if exclusive else 3, C.byref(attrs) if attrs else None,
                    1 if attrs else 3, 0x00200000 | 0x02000000, None)
    if handle == W.HANDLE(-1).value:
        raise C.WinError(C.get_last_error())
    return handle


def _check_type(handle, kernel, directory):
    info = FileInformation()
    kernel.GetFileType.argtypes = [W.HANDLE]
    kernel.GetFileInformationByHandle.argtypes = [W.HANDLE, C.POINTER(FileInformation)]
    if (kernel.GetFileType(handle) != 1 or not kernel.GetFileInformationByHandle(handle, C.byref(info))
            or info.attributes & 0x400 or bool(info.attributes & 0x10) != directory
            or (not directory and info.links != 1)):
        raise StoreError("Windows state must use ordinary files/directories, without links or reparse points")


def _check_acl(handle, advapi, kernel):
    current = user_sid(advapi, kernel)
    owner, acl, descriptor = C.c_void_p(), C.c_void_p(), C.c_void_p()
    advapi.GetSecurityInfo.argtypes = [W.HANDLE, C.c_int, W.DWORD, C.POINTER(C.c_void_p),
        C.c_void_p, C.POINTER(C.c_void_p), C.c_void_p, C.POINTER(C.c_void_p)]
    advapi.GetSecurityInfo.restype = W.DWORD
    if advapi.GetSecurityInfo(handle, 1, 5, C.byref(owner), None, C.byref(acl), None, C.byref(descriptor)) != 0:
        raise StoreError("Cannot verify Windows state ACL")
    try:
        if not owner.value or not acl.value or sid_string(owner, advapi, kernel) != current:
            raise StoreError("Windows state must be owned by the current user with an explicit ACL")
        control, revision = W.WORD(), W.DWORD()
        advapi.GetSecurityDescriptorControl.argtypes = [C.c_void_p, C.POINTER(W.WORD), C.POINTER(W.DWORD)]
        if (not advapi.GetSecurityDescriptorControl(descriptor, C.byref(control), C.byref(revision))
                or control.value & 0x1004 != 0x1004):  # SE_DACL_PRESENT | SE_DACL_PROTECTED
            raise StoreError("Windows state requires a protected DACL")
        # ACL header: revision, reserved, size, ACE count, reserved.
        count = C.c_uint16.from_address(acl.value + 4).value
        advapi.GetAce.argtypes = [C.c_void_p, W.DWORD, C.POINTER(C.c_void_p)]
        advapi.GetAce.restype = W.BOOL
        for index in range(count):
            ace = C.c_void_p()
            if not advapi.GetAce(acl, index, C.byref(ace)):
                raise StoreError("Cannot inspect Windows access entry")
            if C.c_ubyte.from_address(ace.value + 1).value & 0x10:  # INHERITED_ACE
                raise StoreError("Windows state must not have inherited access entries")
            if C.c_ubyte.from_address(ace.value).value != 0:
                raise StoreError("Unsupported Windows state access entry")
            sid = sid_string(ace.value + 8, advapi, kernel)
            if sid not in (current, "S-1-5-18", "S-1-5-32-544"):
                raise StoreError("Windows state grants access to another account")
    finally: kernel.LocalFree(descriptor)


@contextmanager
def parent_handles(path, *, create=False):
    """Keep ordinary ancestor directories open without delete sharing during lookup."""
    _, kernel = api()
    with ExitStack() as stack:
        for parent in reversed(path.parents):
            try:
                handle = _handle(kernel, parent, 0x80)  # FILE_READ_ATTRIBUTES
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    create_directory(parent)
                except FileExistsError:
                    pass
                handle = _handle(kernel, parent, 0x80)
            stack.callback(kernel.CloseHandle, handle)
            _check_type(handle, kernel, True)
        yield


def verify(path, *, directory=False):
    advapi, kernel = api()
    handle = _handle(kernel, path, 0x20080)  # READ_CONTROL | FILE_READ_ATTRIBUTES
    try:
        _check_type(handle, kernel, directory)
        _check_acl(handle, advapi, kernel)
    finally:
        kernel.CloseHandle(handle)


def _file_descriptor(handle, flags, advapi, kernel):
    import msvcrt
    try:
        _check_type(handle, kernel, False)
        _check_acl(handle, advapi, kernel)
        return msvcrt.open_osfhandle(handle, flags | os.O_BINARY | os.O_NOINHERIT)
    except BaseException:
        kernel.CloseHandle(handle)
        raise


def create_file(path, *, read_write=False, exclusive=False):
    """CREATE_NEW with an explicit ACL, verified on the handle returned to the caller."""
    advapi, kernel = api()
    access = 0xC0000000 if read_write else 0x40000000  # GENERIC_READ | WRITE, or WRITE
    with private_attributes(advapi, kernel) as attrs:
        handle = _handle(kernel, path, access | 0x80 | (0x10000 if exclusive else 0),
                         attrs=attrs, exclusive=exclusive)
    return _file_descriptor(handle, os.O_RDWR if read_write else os.O_WRONLY, advapi, kernel)


def open_file(path, *, read_write=False):
    advapi, kernel = api()
    handle = _handle(kernel, path, 0xC0000000 if read_write else 0x80000000)
    return _file_descriptor(handle, os.O_RDWR if read_write else os.O_RDONLY, advapi, kernel)


def delete_on_close(fd, enabled):
    """Change disposition on the exclusive invite handle, never unlink a pathname."""
    import msvcrt
    _, kernel = api()
    kernel.SetFileInformationByHandle.argtypes = [W.HANDLE, C.c_int, C.c_void_p, W.DWORD]
    disposition = C.c_ubyte(enabled)
    if not kernel.SetFileInformationByHandle(msvcrt.get_osfhandle(fd), 4, C.byref(disposition), C.sizeof(disposition)):
        raise C.WinError(C.get_last_error())
