"""Crash recovery must work with the same private-store checks as normal startup."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from charis.store import DATABASE, Store


class StoreCrashTests(unittest.TestCase):
    def test_uncommitted_journal_can_be_recovered_without_owner_repair(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "core"
            with Store(state) as store:
                store.new("Synthetic committed assignment")

            program = """
import os
import sys
from charis.store import Store
with Store(sys.argv[1]) as store:
    store.new("Synthetic uncommitted assignment", _before_commit=lambda: os._exit(42))
"""
            result = subprocess.run(
                [sys.executable, "-c", program, str(state)],
                cwd=Path(__file__).resolve().parents[1],
                capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(result.returncode, 42, result.stderr)
            self.assertTrue((state / (DATABASE + "-journal")).is_file())

            # Do not repair permissions, ownership or SQLite files before reopening.
            with Store(state) as store:
                objectives = [row[0] for row in store.connection.execute("SELECT objective FROM tasks")]
                self.assertEqual(objectives, ["Synthetic committed assignment"])
                store.new("Synthetic post-recovery assignment")
            with Store(state) as store:
                self.assertEqual(store.connection.execute("SELECT count(*) FROM tasks").fetchone()[0], 2)
