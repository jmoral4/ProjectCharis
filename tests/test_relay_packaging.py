import hashlib
import os
import runpy
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
builder = runpy.run_path(str(ROOT / "scripts/build-relay.py"))


class RelayPackagingTests(unittest.TestCase):
    def test_build_is_reproducible_and_includes_transport(self):
        expected = builder["archive_bytes"]()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "charis").mkdir()
            for resource in builder["RESOURCES"]:
                name = f"charis/{resource}"
                (root / name).write_bytes((ROOT / name).read_bytes())
            for module in reversed(builder["MODULES"]):
                name = f"charis/{module}.py"
                (root / name).write_bytes((ROOT / name).read_bytes())
                os.utime(root / name, (1, 1))
            self.assertEqual(builder["archive_bytes"](root), expected)
            menu = root / "charis/macos_menu.js"
            menu.write_bytes(b"substituted")
            self.assertNotEqual(builder["archive_bytes"](root), expected)
            menu.write_bytes((ROOT / "charis/macos_menu.js").read_bytes())
            with (root / "charis/relay_protocol.py").open("ab") as output:
                output.write(b"\n# changed\n")
            self.assertNotEqual(builder["archive_bytes"](root), expected)

    @unittest.skipUnless(os.name == "nt", "Windows file sharing and Python images")
    def test_packaged_host_locks_archive_and_requires_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "agent.pyz"
            data = builder["archive_bytes"]()
            path.write_bytes(data)
            script = """
import sys, contextlib
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from charis import windows_contained as cpu
with contextlib.ExitStack() as stack:
    host = cpu.host_binding(stack)
    print(host['archive_sha256'])
    try:
        Path(sys.argv[1]).write_bytes(b'substituted')
    except OSError:
        pass
    else:
        raise AssertionError('unlocked archive')
"""
            for flags in (["-I"], ["-S"], ["-I", "-S", "-O"], ["-I", "-S"]):
                result = subprocess.run([builder["interpreter"](), *flags, "-c", script, str(path)],
                                        cwd=tmp, capture_output=True, text=True, timeout=10)
                if flags == ["-I", "-S"]:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout.strip(), hashlib.sha256(data).hexdigest())
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("requires isolated", result.stderr)
                self.assertEqual(path.read_bytes(), data)
            path.write_bytes(data + b"trailing bytes")
            with self.assertRaises(ValueError), builder["verified_archive"](path):
                self.fail("unreviewed archive reached execution")

    def test_standalone_archive_excludes_core_and_preserves_failure_exit(self):
        subprocess.run([sys.executable, "scripts/build-relay.py"], cwd=ROOT, capture_output=True, check=True)
        archive = ROOT / "relay/dist/charis-relay.pyz"
        with zipfile.ZipFile(archive) as file:
            for resource in ("windows_tray.py", "relay.png", "macos_menu.py", "macos_menu.js"):
                self.assertEqual(file.read("charis/" + resource), (ROOT / "charis" / resource).read_bytes())
            for name in ("core", "store", "client"):
                self.assertNotIn("charis/" + name + ".py", file.namelist())
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run([sys.executable, str(archive), "--state-dir", directory, "status"],
                                    cwd=directory, capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            help_result = subprocess.run([sys.executable, str(archive), "--help"], cwd=directory,
                                         capture_output=True, text=True, timeout=5)
            self.assertEqual(help_result.returncode, 0)
            self.assertIn("disconnect", help_result.stdout)
