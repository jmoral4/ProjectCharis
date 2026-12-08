import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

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

    def test_new_objects_explicitly_select_token_user(self):
        import ctypes as c
        from ctypes import wintypes as w
        from charis.windows_security import api, private_attributes, sid_string, user_sid

        advapi, kernel = api()
        owner_of = advapi.GetSecurityDescriptorOwner
        owner_of.argtypes = [c.c_void_p, c.POINTER(c.c_void_p), c.POINTER(w.BOOL)]
        expected = user_sid(advapi, kernel)
        for is_directory in (True, False):
            with private_attributes(advapi, kernel, directory=is_directory) as attrs:
                owner, defaulted = c.c_void_p(), w.BOOL()
                self.assertTrue(owner_of(attrs.descriptor, c.byref(owner), c.byref(defaulted)))
                self.assertTrue(owner.value)
                self.assertFalse(defaulted.value)
                self.assertEqual(sid_string(owner, advapi, kernel), expected)

    def test_preexisting_state_is_never_reowned_or_replaced(self):
        from charis.relay_files import ensure_private_database
        with patch("charis.windows_security.user_sid", return_value="S-1-5-32-544"):
            with self.assertRaisesRegex(StoreError, "owned by the current user"):
                directory(self.state)
            with self.assertRaisesRegex(StoreError, "owned by the current user"):
                ensure_private_database(self.file)
        self.assertEqual(self.file.read_bytes(), b"synthetic")
        check(self.state, directory=True)
        check(self.file)

    def test_admin_owned_state_is_rejected_when_elevated(self):
        import ctypes as c
        from charis.windows_security import create_directory
        if not c.windll.shell32.IsUserAnAdmin():
            self.skipTest("Only elevated tokens can assign the Administrators group as owner")
        target = self.state / "admin-owned"
        with patch("charis.windows_security.user_sid", return_value="S-1-5-32-544"):
            create_directory(target)
        for _ in range(2):
            with self.assertRaisesRegex(StoreError, "owned by the current user"):
                directory(target)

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
