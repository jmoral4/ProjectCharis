"""Crash recovery must work with the same private-store checks as normal startup."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from charis.relay_files import check
from charis.store import DATABASE, STATE_FILES, Store


class StoreCrashTests(unittest.TestCase):
    def test_uncommitted_journal_can_be_recovered_without_owner_repair(self):
        for spill in (False, True):
            with self.subTest(spill=spill):
                self.exercise_crash(spill)

    def exercise_crash(self, spill):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "core"
            with Store(state) as store:
                store.new("Synthetic committed assignment")

            program = """
import os
import sys
from charis.store import Store
with Store(sys.argv[1]) as store:
    objective = "Synthetic uncommitted assignment"
    if sys.argv[2] == "spill":
        store.connection.execute("PRAGMA cache_size=1")
        objective += "x" * 60000
    store.new(objective, _before_commit=lambda: os._exit(42))
"""
            result = subprocess.run(
                [sys.executable, "-c", program, str(state), "spill" if spill else "buffered"],
                cwd=Path(__file__).resolve().parents[1],
                capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(result.returncode, 42, result.stderr)
            journal = state / (DATABASE + "-journal")
            self.assertTrue(journal.is_file())
            check(journal)
            if spill:
                # A nonzero journal header confirms pages spilled to the database,
                # so this case requires actual rollback rather than just cleanup.
                self.assertNotEqual(journal.read_bytes()[:8], b"\0" * 8)

            # Do not repair permissions, ownership or SQLite files before reopening.
            with Store(state) as store:
                objectives = [row[0] for row in store.connection.execute("SELECT objective FROM tasks")]
                self.assertEqual(objectives, ["Synthetic committed assignment"])
                store.new("Synthetic post-recovery assignment")
            with Store(state) as store:
                self.assertEqual(store.connection.execute("SELECT count(*) FROM tasks").fetchone()[0], 2)
            for name in STATE_FILES:
                if (state / name).exists():
                    check(state / name)
