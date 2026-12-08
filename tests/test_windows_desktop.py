import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(os.name == "nt", "Windows Desktop")
class WindowsDesktopTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name) / "Desktop"
        self.command = [sys.executable, "-m", "charis.windows_desktop", str(self.state)]

    def batch(self, *commands):
        lines = "".join(json.dumps({"command": name, "args": args}) + "\n" for name, args in commands)
        result = subprocess.run(self.command, input=lines, capture_output=True, text=True,
                                timeout=15, check=True)
        return [json.loads(line) for line in result.stdout.splitlines()]

    def test_detach_complete_and_reopen(self):
        self.batch(("new", {"objective": "Scripted test"}), ("run", {"task_id": 1, "script": "slow"}))
        status, history = self.batch(("status", {}), ("events", {"task_id": 1}))
        self.assertEqual(status["result"][0]["state"], "waiting")
        kinds = [event["kind"] for event in history["result"]["events"]]
        self.assertIn("stream", kinds)
        self.assertEqual(kinds.count("answered"), 1)

    def test_cancel_and_restrict_commands(self):
        created, run, cancelled, forbidden = self.batch(
            ("new", {"objective": "Scripted test"}), ("run", {"task_id": 1, "script": "slow"}),
            ("cancel", {"task_id": 1}), ("invite", {}))
        self.assertEqual(created["result"], 1)
        self.assertEqual(run["result"]["state"], "running")
        self.assertEqual(cancelled["result"]["state"], "cancelled")
        self.assertIn("error", forbidden)
        events = self.batch(("events", {"task_id": 1}))[0]["result"]["events"]
        self.assertNotIn("answered", [event["kind"] for event in events])

    def test_exclusive_writer_and_link_rejection(self):
        from charis.store import Store, StoreError
        with Store(self.state):
            result = subprocess.run(self.command, input="", capture_output=True, text=True, timeout=10)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Another Charis Core", result.stderr)
        os.link(self.state / "charis.sqlite3", self.state / "alias")
        with self.assertRaises(StoreError), Store(self.state):
            self.fail("Hard-linked database accepted")
