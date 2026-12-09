import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class RelayPackagingTests(unittest.TestCase):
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
