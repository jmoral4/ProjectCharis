"""Private-state ACL checks; no credentials, other accounts or live services."""
from contextlib import contextmanager, redirect_stderr, redirect_stdout
import ctypes
import errno
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from charis import posix_state
from charis.errors import StoreError
from charis.ipc import check_socket
from charis.providers import ProviderRegistry
from charis.relay import Relay, main as relay_main
from charis.relay_files import check, lock, read_json
from charis.store import STATE_FILES, Store


class ACLPolicyTests(unittest.TestCase):
    def test_only_confirmed_absence_is_accepted(self):
        with patch.object(sys, "platform", "darwin"), patch.object(posix_state, "_acl_library") as library:
            lib = library.return_value
            lib.acl_get_fd.return_value = 123
            with self.assertRaisesRegex(StoreError, "must not have"):
                posix_state.check_acl(7)
            lib.acl_free.assert_called_once_with(123)

            def absent(_):
                ctypes.set_errno(errno.ENOENT)
                return None

            lib.acl_get_fd.side_effect = absent
            posix_state.check_acl(7)
            for error in (0, errno.EPERM, errno.EIO, errno.ENOTSUP):
                def unavailable(_, code=error):
                    ctypes.set_errno(code)
                    return None
                lib.acl_get_fd.side_effect = unavailable
                with self.subTest(error=error), self.assertRaisesRegex(StoreError, "Cannot verify"):
                    posix_state.check_acl(7)

    def test_non_darwin_does_not_consult_libsystem(self):
        with patch.object(sys, "platform", "linux"), patch.object(posix_state, "_acl_library") as library:
            posix_state.check_acl(7)
            library.assert_not_called()


@contextmanager
def simulated_acl(path):
    """Report one ACL by inode so these reader checks can also run on Linux."""
    identity = path.lstat()

    def result(info):
        if os.path.samestat(identity, info):
            return 123
        ctypes.set_errno(errno.ENOENT)
        return None

    with patch.object(sys, "platform", "darwin"), patch.object(posix_state, "_acl_library") as library:
        lib = library.return_value
        lib.acl_get_fd.side_effect = lambda fd: result(os.fstat(fd))
        lib.acl_get_link_np.side_effect = lambda name, _: result(os.lstat(name))
        yield


@unittest.skipUnless(os.name == "posix", "uses POSIX state descriptors")
class ReaderTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)

    def private_file(self, name, data=b"synthetic"):
        path = self.state / name
        path.write_bytes(data)
        path.chmod(0o600)
        return path

    def test_borrowed_parent_is_checked_and_used_for_the_open(self):
        target = self.private_file("sample")
        # The supplied fd, not the path's parent, identifies the directory.
        name = self.state / "not-the-parent" / target.name
        parent = os.open(self.state, os.O_RDONLY | os.O_DIRECTORY)
        try:
            with simulated_acl(self.state), self.assertRaisesRegex(StoreError, "extended ACL"):
                posix_state.open_state_file(name, os.O_RDONLY, dir_fd=parent)
            fd = posix_state.open_state_file(name, os.O_RDONLY, dir_fd=parent)
            with os.fdopen(fd, "rb") as stream:
                self.assertEqual(stream.read(), b"synthetic")
        finally:
            os.close(parent)

    def test_core_refuses_before_sqlite_opens(self):
        for name in (None, *STATE_FILES, "providers.json", "mesh.json"):
            target = self.private_file(name) if name else self.state
            with self.subTest(name=name), simulated_acl(target), patch("sqlite3.connect") as connect:
                with self.assertRaisesRegex(StoreError, "extended ACL"), Store(self.state):
                    self.fail("Unsafe state opened")
                connect.assert_not_called()
            if name:
                self.assertEqual(target.read_bytes(), b"synthetic")
                target.unlink()

    def test_config_readers_refuse_before_parsing_or_printing(self):
        providers = self.private_file("providers.json")
        mesh = self.private_file("mesh.json")
        relay = self.private_file("relay.json", b'{"device":"id","fingerprint":"f","host":"h","port":1,"model":"m"}')
        for target in (providers, self.state):
            with simulated_acl(target), self.assertRaisesRegex(StoreError, "extended ACL"):
                ProviderRegistry(self.state)
        with simulated_acl(mesh), self.assertRaisesRegex(StoreError, "extended ACL"):
            read_json(mesh)
        for target in (relay, self.state):
            with simulated_acl(target), redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
                self.assertEqual(relay_main(["--state-dir", str(self.state), "status"]), 1)
                self.assertEqual(out.getvalue(), "")

    def test_relay_attempt_database_and_recovery_files_refused_before_sqlite(self):
        device = "1" * 32
        config = {"device": device, "v": 1, "host": "127.0.0.1", "port": 1, "endpoint": "http://127.0.0.1:1/v1",
                  "model": "fixture", "core_fingerprint": "2" * 64, "certificate": "fixture", "ca": "fixture",
                  "fingerprint": "3" * 64, "key": "unused"}
        self.private_file("relay.json", json.dumps(config).encode())
        for suffix in ("", "-journal", "-wal", "-shm"):
            target = self.private_file("attempts-" + device + ".sqlite3" + suffix)
            with self.subTest(suffix=suffix), simulated_acl(target), patch("charis.relay.context"), \
                    patch("sqlite3.connect") as connect, self.assertRaisesRegex(StoreError, "extended ACL"):
                Relay(self.state)
            connect.assert_not_called()
            self.assertEqual(target.read_bytes(), b"synthetic")
            target.unlink()

    def test_relay_lock_is_checked_on_the_opened_file(self):
        target = self.private_file("relay.lock", b"0")
        with simulated_acl(target), self.assertRaisesRegex(StoreError, "extended ACL"), lock(self.state):
            self.fail("Unsafe Relay lock acquired")
        self.assertEqual(target.read_bytes(), b"0")

    def test_owner_ipc_checks_directory_and_socket(self):
        path = self.state / "s"
        with socket.socket(socket.AF_UNIX) as sock:
            sock.bind(str(path))
            path.chmod(0o600)
            for target in (self.state, path):
                with simulated_acl(target), self.assertRaisesRegex(StoreError, "extended ACL"):
                    check_socket(path)


@unittest.skipUnless(sys.platform == "darwin", "requires native macOS ACLs")
class DarwinACLTests(unittest.TestCase):
    def test_native_private_file_and_inheritable_directory_acl(self):
        import pwd
        owner = pwd.getpwuid(os.getuid()).pw_name
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            path = state / "mesh.json"
            path.write_bytes(b"{}")
            path.chmod(0o600)
            self.assertEqual(read_json(path), {})
            for target, rights in ((path, "read"), (state, "list,file_inherit,directory_inherit,only_inherit")):
                # Grant only to the fixture's owner. Preserve 0600/0700 mode bits.
                subprocess.run(["/bin/chmod", "+a", f"user:{owner} allow {rights}", str(target)], check=True)
                try:
                    self.assertEqual(target.stat().st_mode & 0o777, 0o600 if target == path else 0o700)
                    with self.assertRaisesRegex(StoreError, "extended ACL"):
                        check(target, directory=target == state)
                    with self.assertRaisesRegex(StoreError, "extended ACL"):
                        read_json(path)
                finally:
                    subprocess.run(["/bin/chmod", "-N", str(target)], check=True)
                self.assertEqual(read_json(path), {})

    def test_native_database_sidecar_and_socket_acl_rejected_before_use(self):
        import pwd
        owner = pwd.getpwuid(os.getuid()).pw_name
        with tempfile.TemporaryDirectory(dir="/private/tmp") as directory:
            state = Path(directory)
            with Store(state) as store:
                task = store.new("Synthetic ACL recovery")
            for name in ("charis.sqlite3", "charis.sqlite3-journal", "charis.sqlite3-wal", "charis.sqlite3-shm"):
                path = state / name
                if name != "charis.sqlite3":
                    path.write_bytes(b"synthetic sidecar")
                    path.chmod(0o600)
                before = path.read_bytes()
                with self.subTest(name=name):
                    subprocess.run(["/bin/chmod", "+a", f"user:{owner} allow read", path], check=True)
                    with patch("sqlite3.connect") as connect, self.assertRaisesRegex(StoreError, "extended ACL"), Store(state):
                        self.fail("SQLite opened a store with an extended ACL")
                    connect.assert_not_called()
                    self.assertEqual(path.read_bytes(), before)
                    subprocess.run(["/bin/chmod", "-N", path], check=True)
                    if name != "charis.sqlite3":
                        path.unlink()
            with Store(state) as store:
                self.assertEqual(store.task(task)["objective"], "Synthetic ACL recovery")
            with socket.socket(socket.AF_UNIX) as sock:
                path = state / "core.sock"
                sock.bind(str(path))
                path.chmod(0o600)
                check_socket(path)
                subprocess.run(["/bin/chmod", "+a", f"user:{owner} allow read", path], check=True)
                with self.assertRaisesRegex(StoreError, "extended ACL"):
                    check_socket(path)
                subprocess.run(["/bin/chmod", "-N", path], check=True)
                check_socket(path)
