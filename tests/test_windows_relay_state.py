import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from charis.errors import StoreError
from charis.relay_files import check, directory, lock, write_new


@unittest.skipUnless(os.name == "nt", "Windows ACL and locking behavior")
class WindowsStateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = directory(Path(temp.name) / "test state")
        self.file = self.state / "probe"
        write_new(self.file, b"synthetic")
        check(self.file)

    def test_duplicate_writer_denied_then_lock_released(self):
        with lock(self.state):
            with self.assertRaises(StoreError), lock(self.state):
                self.fail("Concurrent Relay acquired the state lock")
        with lock(self.state):
            check(self.state, directory=True)

    def test_hardlink_rejected(self):
        (self.state / "alias").hardlink_to(self.file)
        with self.assertRaises(StoreError):
            check(self.file)

    def test_extra_reader_rejected(self):
        subprocess.run(["icacls.exe", str(self.file), "/grant", "*S-1-1-0:R"],
                       check=True, capture_output=True)
        with self.assertRaisesRegex(StoreError, "another account"):
            check(self.file)
