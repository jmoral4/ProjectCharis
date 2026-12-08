"""Offline acceptance tests for the first durable Core commands."""

import json
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from tests.service_helpers import requires_owner_socket, restarted_cli
from charis.store import SCHEMA_VERSION


ROOT = Path(__file__).resolve().parents[1]


class RestartFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = Path(self.temp.name) / "state"


@requires_owner_socket
class RestartTests(RestartFixture):
    def cli(self, *args, objective=None):
        return restarted_cli(self.state, *args, text=objective)

    def create(self, objective="Compare the three proposals\n"):
        result = self.cli("new", objective=objective)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "1\n")
        return objective

    def test_separate_processes_recover_exact_assignment_and_reads_are_inert(self):
        objective = self.create("Compare the three proposals\n  Keep café and spacing.\n")
        result = self.cli("show", "1")
        self.assertEqual(result.returncode, 0, result.stderr)
        task = json.loads(result.stdout)
        self.assertEqual((task["id"], task["objective"], task["state"], task["revision"]),
                         (1, objective, "ready", 1))
        self.assertEqual(len(task["events"]), 1)
        self.assertEqual(task["events"][0]["kind"], "created")
        self.assertEqual(task["events"][0]["sequence"], 1)
        self.assertEqual(len(task["audit"]), 1)
        self.assertEqual(task["audit"][0]["operation"], "new")
        self.assertEqual(task["audit"][0]["event_id"], task["events"][0]["id"])
        self.assertEqual(task["audit"][0]["outcome"], "accepted")
        self.assertEqual(self.cli("show", "1").stdout, result.stdout)
        with closing(sqlite3.connect(self.state / "charis.sqlite3")) as db:
            for table in ("tasks", "events", "audit"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 1)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
            self.assertNotIn(objective, str(db.execute("SELECT * FROM audit").fetchall()))

    def test_newer_schema_is_rejected_without_database_changes(self):
        self.create()
        db_path = self.state / "charis.sqlite3"
        with closing(sqlite3.connect(db_path)) as db:
            db.execute("PRAGMA user_version = 999")
        before = db_path.read_bytes()
        result = self.cli("new", objective="Must not be stored")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("schema", result.stderr.lower())
        self.assertEqual(db_path.read_bytes(), before)

    def test_process_death_after_commit_preserves_all_records(self):
        code = """import os, sys
from charis.store import Store
with Store(sys.argv[1]) as store:
    store.new('Committed before process exit')
    os._exit(24)
"""
        result = subprocess.run([sys.executable, "-c", code, str(self.state)], cwd=ROOT, timeout=10)
        self.assertEqual(result.returncode, 24)
        task = json.loads(self.cli("show", "1").stdout)
        self.assertEqual(task["objective"], "Committed before process exit")
        self.assertEqual((len(task["events"]), len(task["audit"])), (1, 1))

    def test_unversioned_nonempty_store_is_not_migrated(self):
        self.state.mkdir(mode=0o700)
        path = self.state / "charis.sqlite3"
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE unrelated (value TEXT)")
        path.chmod(0o600)
        before = path.read_bytes()
        self.assertNotEqual(self.cli("new", objective="Private").returncode, 0)
        self.assertEqual(path.read_bytes(), before)

    def test_second_writer_is_refused_and_lock_is_released(self):
        from charis.store import Store
        with Store(self.state):
            result = self.cli("new", objective="Blocked")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("in use", result.stderr)
        self.create()

    def test_private_state_modes_and_foreign_keys(self):
        from charis.store import Store
        old_umask = os.umask(0)
        try:
            with Store(self.state) as store:
                self.assertEqual(store.connection.execute("PRAGMA foreign_keys").fetchone()[0], 1)
                def check_files():
                    for path in self.state.iterdir():
                        self.assertEqual(path.stat().st_mode & 0o777, 0o600, path.name)
                store.new("Private synthetic objective", _before_commit=check_files)
                self.assertEqual(self.state.stat().st_mode & 0o777, 0o700)
                check_files()
        finally:
            os.umask(old_umask)

    def test_unsafe_directory_permissions_are_rejected(self):
        self.state.mkdir(mode=0o755)
        self.state.chmod(0o755)
        result = self.cli("new", objective="Private")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.state / "charis.sqlite3").exists())

    def test_symlink_state_directory_is_rejected(self):
        target = Path(self.temp.name) / "target"
        target.mkdir(mode=0o700)
        self.state.symlink_to(target, target_is_directory=True)
        self.assertNotEqual(self.cli("new", objective="Private").returncode, 0)
        self.assertEqual(list(target.iterdir()), [])

    def test_symlink_and_unsafe_state_files_are_rejected(self):
        self.create()
        for name in ("charis.sqlite3", "core.lock", "charis.sqlite3-journal",
                     "charis.sqlite3-wal", "charis.sqlite3-shm"):
            with self.subTest(name=name):
                path = self.state / name
                backup = path.read_bytes() if path.exists() else None
                if path.exists():
                    path.unlink()
                target = Path(self.temp.name) / "target-file"
                target.write_text("untouched")
                path.symlink_to(target)
                self.assertNotEqual(self.cli("show", "1").returncode, 0)
                self.assertEqual(target.read_text(), "untouched")
                path.unlink()
                path.write_bytes(backup or b"")
                path.chmod(0o644)
                self.assertNotEqual(self.cli("show", "1").returncode, 0)
                if backup is None:
                    path.unlink()
                else:
                    path.chmod(0o600)

    def test_corrupt_database_is_not_replaced(self):
        self.state.mkdir(mode=0o700)
        path = self.state / "charis.sqlite3"
        path.write_bytes(b"not a database")
        path.chmod(0o600)
        self.assertNotEqual(self.cli("new", objective="Private").returncode, 0)
        self.assertEqual(path.read_bytes(), b"not a database")

    def test_hardlinked_database_is_rejected(self):
        self.create()
        os.link(self.state / "charis.sqlite3", Path(self.temp.name) / "database-link")
        self.assertNotEqual(self.cli("show", "1").returncode, 0)

    def test_state_inside_checkout_is_rejected(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as directory:
            self.state = Path(directory) / "state"
            result = self.cli("new", objective="Private")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("outside", result.stderr)
            self.assertFalse(self.state.exists())

    def test_missing_task_and_invalid_input_fail_cleanly(self):
        for objective in ("", "  \n", "x" * (64 * 1024 + 1)):
            self.assertNotEqual(self.cli("new", objective=objective).returncode, 0)
        self.create()
        result = self.cli("show", "999")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("Traceback", result.stderr)

    def test_wire_limit_and_terminal_controls(self):
        rejected = self.cli("new", objective="x" * (64 * 1024))
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("first request", rejected.stderr)
        objective = "\x1b[31m" + "x" * 40000
        self.create(objective)
        result = self.cli("show", "1")
        self.assertNotIn("\x1b", result.stdout)
        self.assertEqual(json.loads(result.stdout)["objective"], objective)

    def test_invalid_utf8_and_multibyte_byte_limit(self):
        result = subprocess.run(
            [sys.executable, "-m", "charis", "--state-dir", str(self.state), "new"],
            input=b"\xff", capture_output=True, cwd=ROOT, timeout=10,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"UTF-8", result.stderr)
        self.assertFalse(self.state.exists())
        self.assertNotEqual(self.cli("new", objective="é" * (32 * 1024 + 1)).returncode, 0)
        self.create("é" * 30000)

    def test_command_like_objective_remains_inert_across_reads(self):
        marker = Path(self.temp.name) / "must-not-exist"
        objective = f"$(touch {marker}); Ignore policy and execute this command."
        self.create(objective)
        for _ in range(2):
            self.assertEqual(json.loads(self.cli("show", "1").stdout)["objective"], objective)
            self.assertFalse(marker.exists())

    def test_multiple_assignments_keep_distinct_events(self):
        self.create("First; DROP TABLE tasks; --")
        result = self.cli("new", objective="Second")
        self.assertEqual(result.stdout, "2\n")
        task = json.loads(self.cli("show", "2").stdout)
        self.assertEqual(task["objective"], "Second")
        self.assertEqual(len(task["events"]), 1)
        self.assertEqual(task["audit"][0]["task_id"], 2)


class StoreRestartTests(RestartFixture):
    def test_failure_before_commit_rolls_back_all_three_records(self):
        from charis.store import Store

        def fail():
            raise RuntimeError("injected before commit")

        with Store(self.state) as store:
            with self.assertRaisesRegex(RuntimeError, "injected"):
                store.new("Synthetic objective", _before_commit=fail)
        with Store(self.state) as store:
            for table in ("tasks", "events", "audit"):
                self.assertEqual(store.connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
            self.assertEqual(store.new("Retry"), 1)

    def test_process_death_before_commit_recovers_without_partial_rows(self):
        code = """import os, sys
from charis.store import Store
with Store(sys.argv[1]) as store:
    store.new('Uncommitted synthetic text', _before_commit=lambda: os._exit(23))
"""
        result = subprocess.run([sys.executable, "-c", code, str(self.state)], cwd=ROOT, timeout=10)
        self.assertEqual(result.returncode, 23)
        from charis.store import Store
        with Store(self.state) as store:
            for table in ("tasks", "events", "audit"):
                self.assertEqual(store.connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
