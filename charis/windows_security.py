"""Owner-only Windows state ACLs. Imported only on Windows; no pywin32 required."""
import ctypes as C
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


def restrict_new_directory(path):
    advapi, kernel = api()
    sid = user_sid(advapi, kernel)
    # Protected, inheritable full control for the user and LocalSystem only.
    descriptor = C.c_void_p()
    advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [W.LPCWSTR, W.DWORD, C.POINTER(C.c_void_p), C.c_void_p]
    advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = W.BOOL
    if not advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            f"D:P(A;OICI;FA;;;{sid})(A;OICI;FA;;;SY)", 1, C.byref(descriptor), None):
        raise StoreError("Cannot create private Windows state ACL")
    try:
        advapi.SetFileSecurityW.argtypes = [W.LPCWSTR, W.DWORD, C.c_void_p]
        advapi.SetFileSecurityW.restype = W.BOOL
        if not advapi.SetFileSecurityW(str(path), 0x80000004, descriptor):
            raise StoreError("Cannot protect Windows state directory")
    finally: kernel.LocalFree(descriptor)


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
