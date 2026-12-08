"""Private state paths and SQLite recovery metadata in disposable directories."""
from contextlib import closing
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from charis.errors import StoreError
from charis.relay import Relay
from charis.relay_files import check, directory, save_json
from charis.store import Store


class PrivateStorageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def relay_state(self):
        state = directory(self.root / "relay")
        device = "1" * 32
        save_json(state / "relay.json", {
            "device": device, "v": 1, "host": "127.0.0.1", "port": 1,
            "endpoint": "http://127.0.0.1:1/v1", "model": "fixture",
            "core_fingerprint": "2" * 64, "certificate": "fixture", "ca": "fixture",
            "fingerprint": "3" * 64, "key": "unused",
        })
        return state, state / ("attempts-" + device + ".sqlite3")

    def test_new_intermediate_directories_are_private(self):
        parent = self.root / "private"
        state = directory(parent / "state")
        for path in (parent, state):
            check(path, directory=True)

    def test_directory_alias_is_not_followed_to_create_state(self):
        target = self.root / "ordinary"
        target.mkdir()
        alias = self.root / "alias"
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(target), str(alias))
        else:
            alias.symlink_to(target, target_is_directory=True)
        with self.assertRaises(StoreError):
            directory(alias / "relay")
        with self.assertRaises(StoreError), Store(alias / "core"):
            self.fail("Aliased Core path accepted")
        self.assertEqual(list(target.iterdir()), [])

    def test_temporary_tables_stay_in_memory_on_both_connections(self):
        state, _ = self.relay_state()
        with Store(self.root / "core") as store, patch("charis.relay.context"), closing(Relay(state).db) as attempts:
            for db in (store.connection, attempts):
                db.execute("CREATE TEMP TABLE scratch AS SELECT 1 AS n")
                self.assertEqual(db.execute("PRAGMA temp_store").fetchone()[0], 2)
                self.assertEqual(db.execute("SELECT n FROM scratch").fetchone()[0], 1)

    @unittest.skipUnless(os.name == "posix", "POSIX file modes")
    def test_attempts_and_active_rollback_journal_are_private_with_permissive_umask(self):
        state, path = self.relay_state()
        old = os.umask(0)
        try:
            with patch("charis.relay.context"), closing(Relay(state).db) as db:
                db.execute("BEGIN")
                db.execute("INSERT INTO attempts VALUES('example','in_flight')")
                check(path)
                check(path.with_name(path.name + "-journal"))
                db.rollback()
        finally:
            os.umask(old)

    @unittest.skipUnless(os.name == "posix", "POSIX metadata preflight")
    def test_unsafe_attempt_database_or_sidecar_refused_before_sqlite_opens(self):
        state, path = self.relay_state()
        for suffix in ("", "-journal", "-wal", "-shm"):
            file = path.with_name(path.name + suffix)
            for kind in ("permissions", "dangling link"):
                with self.subTest(suffix=suffix, kind=kind), patch("sqlite3.connect") as connect:
                    if kind == "permissions":
                        file.write_bytes(b"fixture")
                        file.chmod(0o644)
                    else:
                        file.symlink_to(state / "absent")
                    with patch("charis.relay.context"), self.assertRaises(StoreError):
                        Relay(state)
                    connect.assert_not_called()
                    file.unlink()
