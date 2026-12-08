"""Owner-only Windows state ACLs. Imported only on Windows; no pywin32 required."""
from contextlib import contextmanager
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


def create_file(path, *, read_write=False, exclusive=False):
    """Return a new binary descriptor. CREATE_NEW never opens an existing file."""
    import msvcrt
    advapi, kernel = api()
    create = kernel.CreateFileW
    create.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, C.POINTER(Attributes), W.DWORD, W.DWORD, W.HANDLE]
    create.restype = W.HANDLE
    access = 0xC0000000 if read_write else 0x40000000  # GENERIC_READ | WRITE, or WRITE
    with private_attributes(advapi, kernel) as attrs:
        handle = create(str(path), access, 0 if exclusive else 3, C.byref(attrs), 1, 0x80, None)
        if handle == W.HANDLE(-1).value:
            raise C.WinError(C.get_last_error())
    try:
        flags = os.O_RDWR if read_write else os.O_WRONLY
        return msvcrt.open_osfhandle(handle, flags | os.O_BINARY | os.O_NOINHERIT)
    except BaseException:
        kernel.CloseHandle(handle)
        raise


def verify(path):
    advapi, kernel = api()
    current = user_sid(advapi, kernel)
    owner, acl, descriptor = C.c_void_p(), C.c_void_p(), C.c_void_p()
    advapi.GetNamedSecurityInfoW.argtypes = [W.LPWSTR, C.c_int, W.DWORD, C.POINTER(C.c_void_p),
        C.c_void_p, C.POINTER(C.c_void_p), C.c_void_p, C.POINTER(C.c_void_p)]
    advapi.GetNamedSecurityInfoW.restype = W.DWORD
    if advapi.GetNamedSecurityInfoW(str(path), 1, 5, C.byref(owner), None, C.byref(acl), None, C.byref(descriptor)) != 0:
        raise StoreError("Cannot verify Windows state ACL")
    try:
        if not acl.value or sid_string(owner, advapi, kernel) != current:
            raise StoreError("Windows state must be owned by the current user with an explicit ACL")
        # ACL header: revision, reserved, size, ACE count, reserved.
        count = C.c_uint16.from_address(acl.value + 4).value
        advapi.GetAce.argtypes = [C.c_void_p, W.DWORD, C.POINTER(C.c_void_p)]
        advapi.GetAce.restype = W.BOOL
        for index in range(count):
            ace = C.c_void_p()
            if not advapi.GetAce(acl, index, C.byref(ace)):
                raise StoreError("Cannot inspect Windows access entry")
            if C.c_ubyte.from_address(ace.value).value != 0:
                raise StoreError("Unsupported Windows state access entry")
            sid = sid_string(ace.value + 8, advapi, kernel)
            if sid not in (current, "S-1-5-18", "S-1-5-32-544"):
                raise StoreError("Windows state grants access to another account")
    finally: kernel.LocalFree(descriptor)
