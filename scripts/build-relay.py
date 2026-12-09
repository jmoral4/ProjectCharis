"""Build a standalone stdlib Relay zipapp; no Core, owner client or SQLite store code."""
from pathlib import Path
from contextlib import contextmanager
import io
import os
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
MODULES = ("__init__", "relay", "relay_protocol", "relay_files", "wire", "errors", "openssl_tool",
           "certificates", "keyvault", "windows_security", "windows_contained", "local_provider", "provider",
           "posix_state", "macos_menu", "windows_tray")
RESOURCES = ("relay.png", "macos_menu.js")


def archive_bytes(root=ROOT):
    """Fixed ordering, metadata and uncompressed bytes across builds."""
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        def add(name, data):
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data)
        add("__main__.py", b"from charis.relay import main\nraise SystemExit(main())\n")
        for module in MODULES:
            name = f"charis/{module}.py"
            add(name, (root / name).read_bytes())
        for resource in RESOURCES:
            name = f"charis/{resource}"
            add(name, (root / name).read_bytes())
    return output.getvalue()


@contextmanager
def verified_archive(path):
    """Check before importing executable code, retaining the exact Windows file."""
    from charis import windows_contained as cpu, windows_security as security
    with security.parent_handles(path), cpu.locked(path) as stream:
        cpu.require_plain_file(path)
        expected = archive_bytes()
        if stream.read(len(expected) + 1) != expected:
            raise ValueError("Rebuild Relay from the trusted checkout before use")
        yield


def interpreter():
    from charis import windows_contained as cpu
    # A Windows app execution alias or uv shim may not be the running image.
    return str(cpu.image_path(None).resolve(strict=True))


def main():
    target = ROOT / "relay/dist/charis-relay.pyz"
    target.parent.mkdir(parents=True, exist_ok=True)
    data = archive_bytes()
    if target.is_file() and not target.is_symlink():
        with target.open("rb") as current:
            if current.read(len(data) + 1) == data:
                print(target)
                return
    with tempfile.TemporaryDirectory(dir=target.parent) as directory:
        staged = Path(directory) / target.name
        staged.write_bytes(data)
        os.replace(staged, target)
    print(target)


if __name__ == "__main__":
    main()
