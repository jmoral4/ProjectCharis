"""Build a standalone stdlib Relay zipapp; no Core, owner client or SQLite store code."""
from pathlib import Path
import shutil
import tempfile
import zipapp

ROOT = Path(__file__).resolve().parents[1]
MODULES = ("__init__", "relay", "relay_protocol", "relay_files", "wire", "errors", "openssl_tool",
           "certificates", "keyvault", "windows_security", "windows_contained", "local_provider", "provider",
           "posix_state", "macos_menu")


def main():
    target = ROOT / "relay/dist/charis-relay.pyz"
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as directory:
        source = Path(directory)
        (source / "charis").mkdir()
        for name in MODULES:
            shutil.copyfile(ROOT / "charis" / (name + ".py"), source / "charis" / (name + ".py"))
        shutil.copyfile(ROOT / "charis/macos_menu.js", source / "charis/macos_menu.js")
        (source / "__main__.py").write_text("from charis.relay import main\nraise SystemExit(main())\n")
        zipapp.create_archive(source, target, compressed=True)
    print(target)


if __name__ == "__main__":
    main()
