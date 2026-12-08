"""Store private PEM keys in the current user's OS credential store.

No plaintext fallback. Test suites inject an in-memory vault instead.
"""
import ctypes as C
import os
import sys
import threading
from .errors import StoreError


_KEYCHAIN_LOCK = threading.Lock()


class KeyVault:
    def put(self, identity, secret):
        self._operation("put", identity, secret)

    def get(self, identity):
        return self._operation("get", identity)

    def delete(self, identity):
        self._operation("delete", identity)

    def _operation(self, operation, identity, secret=None):
        if sys.platform == "darwin":
            with _KEYCHAIN_LOCK:
                return self._mac(operation, identity, secret)
        if os.name == "nt":
            return self._windows(operation, identity, secret)
        raise StoreError("An OS credential backend is required; this build supports macOS and Windows")

    def _mac(self, operation, identity, secret):
        security = C.CDLL("/System/Library/Frameworks/Security.framework/Security")
        core = C.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        release = core.CFRelease
        release.argtypes = [C.c_void_p]
        release.restype = None
        find = security.SecKeychainFindGenericPassword
        find.argtypes = [C.c_void_p, C.c_uint32, C.c_char_p, C.c_uint32, C.c_char_p,
                         C.POINTER(C.c_uint32), C.POINTER(C.c_void_p), C.POINTER(C.c_void_p)]
        find.restype = C.c_int32
        add = security.SecKeychainAddGenericPassword
        add.argtypes = [C.c_void_p, C.c_uint32, C.c_char_p, C.c_uint32, C.c_char_p,
                        C.c_uint32, C.c_void_p, C.POINTER(C.c_void_p)]
        add.restype = C.c_int32
        delete = security.SecKeychainItemDelete
        delete.argtypes = [C.c_void_p]
        delete.restype = C.c_int32
        free = security.SecKeychainItemFreeContent
        free.argtypes = [C.c_void_p, C.c_void_p]
        free.restype = C.c_int32

        service, account = b"org.project-charis.keys", identity.encode("ascii")
        length, data, item = C.c_uint32(), C.c_void_p(), C.c_void_p()
        status = find(None, len(service), service, len(account), account, C.byref(length), C.byref(data), C.byref(item))
        if operation == "put" and status == -25300:  # errSecItemNotFound
            if add(None, len(service), service, len(account), account, len(secret), secret, None) != 0:
                raise StoreError("Cannot save private key in Keychain")
            return
        if status != 0:
            raise StoreError("Private key is unavailable in Keychain")
        try:
            if operation == "put":
                raise StoreError("Credential already exists in Keychain")
            if operation == "get":
                return C.string_at(data, length.value)
            if delete(item) != 0:
                raise StoreError("Cannot remove private key from Keychain")
        finally:
            free(None, data)
            release(item)

    def _windows(self, operation, identity, secret):
        from ctypes import wintypes as W
        class Credential(C.Structure):
            _fields_ = [("Flags", W.DWORD), ("Type", W.DWORD), ("TargetName", W.LPWSTR),
                        ("Comment", W.LPWSTR), ("LastWritten", W.FILETIME),
                        ("CredentialBlobSize", W.DWORD), ("CredentialBlob", C.POINTER(C.c_ubyte)),
                        ("Persist", W.DWORD), ("AttributeCount", W.DWORD), ("Attributes", C.c_void_p),
                        ("TargetAlias", W.LPWSTR), ("UserName", W.LPWSTR)]
        api = C.WinDLL("Advapi32.dll", use_last_error=True)
        target = "ProjectCharis/" + identity
        pointer = C.POINTER(Credential)()
        api.CredReadW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, C.POINTER(C.POINTER(Credential))]
        api.CredReadW.restype = W.BOOL
        api.CredFree.argtypes = [C.c_void_p]
        found = api.CredReadW(target, 1, 0, C.byref(pointer))
        if operation == "put":
            if found:
                api.CredFree(pointer)
                raise StoreError("Credential already exists")
            if C.get_last_error() != 1168 or len(secret) > 2560:
                raise StoreError("Windows Credential Manager unavailable")
            blob = (C.c_ubyte * len(secret)).from_buffer_copy(secret)
            credential = Credential(Type=1, TargetName=target, CredentialBlobSize=len(secret),
                                    CredentialBlob=blob, Persist=2, UserName="Charis")
            api.CredWriteW.argtypes = [C.POINTER(Credential), W.DWORD]
            api.CredWriteW.restype = W.BOOL
            if not api.CredWriteW(C.byref(credential), 0):
                raise StoreError("Cannot save private key in Windows Credential Manager")
            return
        if not found:
            raise StoreError("Private key is unavailable in Windows Credential Manager")
        try:
            if operation == "get":
                return C.string_at(pointer.contents.CredentialBlob, pointer.contents.CredentialBlobSize)
        finally:
            api.CredFree(pointer)
        api.CredDeleteW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD]
        api.CredDeleteW.restype = W.BOOL
        if not api.CredDeleteW(target, 1, 0):
            raise StoreError("Cannot remove private key from Windows Credential Manager")
