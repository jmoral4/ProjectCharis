"""Select the certificate tool before handing it any owner input."""
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys

from .errors import StoreError


_SETUP = "Set CHARIS_OPENSSL to the full path of a trusted local openssl.exe."


def _windows_defaults():
    import winreg
    # Read the machine install roots, not caller-provided environment variables.
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion",
                        access=winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
        for name in ("ProgramFilesDir", "ProgramFilesDir (x86)"):
            try:
                root, kind = winreg.QueryValueEx(key, name)
            except FileNotFoundError:
                continue
            if kind != winreg.REG_SZ:
                raise StoreError(_SETUP)
            for install in (r"Git\usr\bin", r"OpenSSL-Win64\bin", r"OpenSSL-Win32\bin"):
                yield Path(root) / install / "openssl.exe"


def _windows_executable(path):
    import ctypes
    if (not path.is_absolute() or len(path.drive) != 2 or not path.drive[0].isascii()
            or not path.drive[0].isalpha() or path.name.lower() != "openssl.exe"
            or any(":" in part or part.endswith((".", " ")) for part in path.parts[1:])):
        raise StoreError(_SETUP)
    drive_type = ctypes.windll.kernel32.GetDriveTypeW
    drive_type.argtypes = [ctypes.c_wchar_p]
    if drive_type(path.anchor) != 3:  # DRIVE_FIXED
        raise StoreError(_SETUP)
    for parent in reversed(path.parents):
        if parent.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise StoreError(_SETUP)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise StoreError(_SETUP)
    return path


def openssl_executable():
    if sys.platform == "darwin":
        # macOS ships this on the signed system volume. Never search PATH or
        # fall back to an owner-writable installation for certificate secrets.
        return "/usr/bin/openssl"
    if os.name != "nt":
        executable = shutil.which("openssl")
        if executable is None:
            raise StoreError("Install OpenSSL and put its executable on PATH")
        return executable

    try:
        if "CHARIS_OPENSSL" in os.environ:
            return str(_windows_executable(Path(os.environ["CHARIS_OPENSSL"])))
        found = set()
        for path in _windows_defaults():
            try:
                found.add(_windows_executable(path))
            except FileNotFoundError:
                continue
    except (OSError, ValueError):
        raise StoreError(_SETUP) from None
    if len(found) != 1:
        raise StoreError("No unique Windows OpenSSL installation. " + _SETUP)
    return str(found.pop())


def openssl(*args, input=None):
    executable = openssl_executable()
    environment = {key: os.environ[key] for key in ("PATH", "SystemRoot", "TEMP", "TMP") if key in os.environ}
    cwd = None
    if sys.platform == "darwin":
        cwd = "/"
        environment = {"PATH": "/usr/bin:/bin"}
    elif os.name == "nt":
        # Also keep an unrelated directory or PATH entry out of dependency lookup.
        cwd = str(Path(executable).parent)
        environment["PATH"] = cwd
    try:
        return subprocess.run([executable, *map(str, args)], capture_output=True, check=True,
                              # Never let OpenSSL inherit the owner's live command pipe.
                              timeout=10, cwd=cwd, env=environment, input=input if input is not None else b"").stdout
    except (subprocess.SubprocessError, OSError):
        raise StoreError("Certificate operation failed; verify OpenSSL and certificate input") from None
