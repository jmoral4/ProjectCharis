"""CLI/socket and killed-Core review recovery using only scripted providers."""
import json
from pathlib import Path
import tempfile
import time
import unittest
from charis.client import call
from tests.service_helpers import CoreProcess, cli, requires_owner_socket


@requires_owner_socket
class ReviewProcessTests(unittest.TestCase):
    def test_killed_core_interrupts_queued_child_and_cli_explicit_retry_completes(self):
        with tempfile.TemporaryDirectory(prefix="charis-review-test-", dir="/tmp") as directory:
            state = Path(directory)
            core = CoreProcess(state)
            try:
                core.start()
                def cmd(name, **args): return call(state, name, args)
                busy = cmd("new", objective="Synthetic unrelated work occupying reviewer capacity")
                cmd("configure", task_id=busy, provider="scripted-b", model="scripted-v1", device="local")
                cmd("run", task_id=busy, script="slow")
                created = cli(state, "new-demo", "delegation")
                self.assertEqual(created.returncode, 0, created.stderr)
                parent = json.loads(created.stdout)
                configured = cli(state, "configure-reviewer", str(parent), "--provider", "scripted-b", "--model", "scripted-v1")
                self.assertEqual(configured.returncode, 0, configured.stderr)
                submitted = cli(state, "run", str(parent))
                self.assertEqual(submitted.returncode, 0, submitted.stderr)
                review = cmd("review", task_id=parent)
                self.assertEqual(review["delegation"]["state"], "queued")
                child = review["child"]["id"]
                self.assertEqual(cmd("show", task_id=child)["requests"], [])
                core.process.kill(); core.process.wait(timeout=5); core.stop(); core.start()
                recovered = cmd("review", task_id=parent)
                self.assertEqual(recovered["delegation"]["state"], "interrupted")
                self.assertEqual(cmd("status", task_id=parent)["remaining_calls"], 11)
                self.assertEqual(cmd("status", task_id=parent)["state"], "blocked")
                time.sleep(0.1)
                self.assertEqual(cmd("show", task_id=child)["requests"], [])
                decision = recovered["delegation"]
                retried = cli(state, "review-decision", str(parent), decision["id"], "retry", "--revision", str(decision["revision"]))
                self.assertEqual(retried.returncode, 0, retried.stderr)
                deadline = time.monotonic() + 5
                while cmd("status", task_id=parent)["state"] != "waiting" and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertEqual(cmd("status", task_id=parent)["state"], "waiting")
                self.assertEqual(cmd("status", task_id=parent)["remaining_calls"], 9)
                self.assertEqual(len(cmd("show", task_id=child)["requests"]), 1)
            finally:
                core.stop()
