from contextlib import closing
import os
import sys
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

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

    def test_attempt_journal_survives_forced_exit(self):
        from charis.relay_files import open_windows_database
        db_path = self.state / "attempts-test.sqlite3"
        journal = Path(str(db_path) + "-journal")
        with closing(open_windows_database(db_path)) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone(), ("truncate",))
            identity = journal.stat().st_ino
            db.execute("CREATE TABLE attempts(id TEXT PRIMARY KEY, state TEXT NOT NULL) STRICT")
            db.execute("INSERT INTO attempts VALUES ('committed', 'in_flight')")
        self.assertEqual(journal.stat().st_size, 0)
        program = """
import os, sys
from pathlib import Path
from charis.relay_files import open_windows_database
db = open_windows_database(Path(sys.argv[1]))
db.execute('PRAGMA cache_size=1')
db.execute('BEGIN IMMEDIATE')
db.execute("INSERT INTO attempts VALUES ('uncommitted', hex(zeroblob(100000)))")
os._exit(42)
"""
        result = subprocess.run([sys.executable, "-c", program, str(db_path)],
                                cwd=Path(__file__).resolve().parents[1], timeout=15)
        self.assertEqual(result.returncode, 42)
        self.assertGreater(journal.stat().st_size, 0)
        self.assertEqual(journal.stat().st_ino, identity)
        check(journal)
        with closing(open_windows_database(db_path)) as db:
            self.assertEqual(db.execute("SELECT id FROM attempts").fetchall(), [("committed",)])
            db.execute("UPDATE attempts SET state='finished_or_uncertain'")
        check(journal)
        self.assertEqual(journal.stat().st_size, 0)

    def test_insecure_sidecar_rejected_before_sqlite_touches_it(self):
        from charis.relay_files import open_windows_database
        db_path = self.state / "attempts-test.sqlite3"
        for suffix in ("-journal", "-wal", "-shm"):
            sidecar = Path(str(db_path) + suffix)
            write_new(sidecar, b"synthetic")
            subprocess.run(["icacls.exe", str(sidecar), "/grant", "*S-1-1-0:R"],
                           check=True, capture_output=True)
            with self.assertRaisesRegex(StoreError, "another account"):
                open_windows_database(db_path)
            self.assertFalse(db_path.exists())
            self.assertEqual(sidecar.read_bytes(), b"synthetic")
            sidecar.unlink()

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

    def test_owner_only_but_inheriting_file_is_refused(self):
        from charis.relay_files import read_config
        # All inherited trustees are allowed; it is inheritance itself that is unsafe.
        subprocess.run(["icacls.exe", str(self.file), "/inheritance:e"], check=True, capture_output=True)
        with self.assertRaisesRegex(StoreError, "protected DACL"):
            read_config(self.file)

    def test_inherited_entry_is_refused_even_on_protected_dacl(self):
        import ctypes as c
        from ctypes import wintypes as w
        from charis.windows_security import api, user_sid
        advapi, kernel = api()
        convert = advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW
        convert.argtypes = [w.LPCWSTR, w.DWORD, c.POINTER(c.c_void_p), c.c_void_p]
        advapi.SetFileSecurityW.argtypes = [w.LPCWSTR, w.DWORD, c.c_void_p]
        descriptor = c.c_void_p()
        self.assertTrue(convert(f"D:P(A;ID;FA;;;{user_sid(advapi, kernel)})", 1, c.byref(descriptor), None))
        try:
            self.assertTrue(advapi.SetFileSecurityW(str(self.file), 0x80000004, descriptor))
        finally:
            kernel.LocalFree(descriptor)
        with self.assertRaisesRegex(StoreError, "inherited access"):
            check(self.file)

    def test_private_export_discards_failed_write_without_touching_existing_file(self):
        from charis.windows_store import export_invite
        from charis.relay_files import read_json
        path = self.state / "invite.json"
        mesh = Mock()
        mesh.invite.return_value = {"token": "synthetic", "expires_at": 123}
        with patch("os.fsync", side_effect=OSError()), self.assertRaises(StoreError):
            export_invite(path, mesh)
        self.assertFalse(path.exists())
        self.assertEqual(export_invite(path, mesh), {"expires_at": 123})
        with self.assertRaises(StoreError):
            export_invite(path, mesh)
        self.assertEqual(read_json(path), mesh.invite.return_value)
