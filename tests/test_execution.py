"""Durable turn lifecycle and recovery, using no live inference."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from charis.store import Store, StoreError
from charis.core import Core
from charis.provider import MAX_MESSAGE_BYTES, ScriptedProvider
from tests.service_helpers import requires_owner_socket, restarted_cli

ROOT = Path(__file__).resolve().parents[1]


class ExecutionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = Path(self.temp.name) / "state"

    def cli(self, *args, text=None):
        return restarted_cli(self.state, *args, text=text)

    def ok(self, *args, text=None):
        result = self.cli(*args, text=text)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    @requires_owner_socket
    def test_cli_session_turns_and_followup_survive_restart(self):
        self.assertEqual(self.ok("new", text="Synthetic objective"), 1)
        first = self.ok("run", "1")
        self.assertEqual(first["state"], "waiting")
        second = self.ok("ask", "1", text="Synthetic follow-up\n")
        self.assertEqual(second["state"], "waiting")
        saved = self.ok("show", "1")
        self.assertEqual(saved["session"]["id"], saved["session_id"])
        self.assertEqual([t["number"] for t in saved["turns"]], [1, 2])
        self.assertEqual(saved["turns"][1]["input"], "Synthetic follow-up\n")
        self.assertEqual([t["remaining_calls"] for t in saved["turns"]], [11, 11])
        self.assertEqual([r["status"] for r in saved["requests"]], ["accepted", "accepted"])
        sequences = [e["sequence"] for e in saved["events"]]
        self.assertEqual(sequences, list(range(1, len(sequences) + 1)))
        self.assertEqual(saved["session"]["history_cursor"], sequences[-1])
        self.assertEqual(self.ok("show", "1"), saved)
        self.assertEqual(len(self.ok("status")), 1)

    @requires_owner_socket
    def test_failure_resume_and_terminal_cancel(self):
        self.ok("new", text="Synthetic objective")
        self.assertEqual(self.ok("run", "1", "--script", "fail")["state"], "paused")
        paused = self.ok("show", "1")
        self.assertEqual(paused["turns"][0]["remaining_calls"], 11)
        self.assertEqual(self.ok("resume", "1")["state"], "waiting")
        saved = self.ok("show", "1")
        self.assertEqual(len(saved["turns"]), 1)
        self.assertEqual(saved["turns"][0]["remaining_calls"], 10)
        self.assertNotEqual(saved["requests"][0]["id"], saved["requests"][1]["id"])
        self.assertEqual(self.ok("cancel", "1")["state"], "cancelled")
        before = self.ok("show", "1")
        self.assertEqual(self.ok("cancel", "1")["state"], "cancelled")
        for command in ("run", "resume", "ask"):
            self.assertNotEqual(self.cli(command, "1", text="No").returncode, 0)
        self.assertEqual(self.ok("show", "1"), before)

    @requires_owner_socket
    def test_crashes_at_dispatch_and_result_boundaries(self):
        for phase in ("before_dispatch_commit", "after_dispatch_commit", "after_provider",
                      "before_result_commit", "after_result_commit"):
            with self.subTest(phase=phase), tempfile.TemporaryDirectory() as directory:
                self.state = Path(directory) / "state"
                self.ok("new", text="Crash fixture")
                code = """import os, sys
from charis.core import Core
from charis.store import Store
def fault(phase):
    if phase == sys.argv[2]: os._exit(27)
with Store(sys.argv[1]) as store:
    Core(store, fault=fault).run(1)
"""
                result = subprocess.run([sys.executable, "-c", code, str(self.state), phase], cwd=ROOT, timeout=10)
                self.assertEqual(result.returncode, 27)
                saved = self.ok("show", "1")
                if phase == "before_dispatch_commit":
                    self.assertEqual(saved["state"], "ready")
                    self.assertEqual(saved["turns"], [])
                    self.assertEqual(saved["requests"], [])
                elif phase == "after_result_commit":
                    self.assertEqual(saved["state"], "waiting")
                    self.assertEqual(saved["requests"][0]["status"], "accepted")
                else:
                    self.assertEqual(saved["state"], "paused")
                    self.assertEqual(saved["turns"][0]["remaining_calls"], 11)
                    self.assertEqual(saved["requests"][0]["status"], "invalidated")
                    self.assertEqual([e["kind"] for e in saved["events"]].count("recovered"), 1)
                    self.assertFalse(any(e["kind"] == "answered" for e in saved["events"]))
                self.assertEqual(self.ok("show", "1"), saved)

    @requires_owner_socket
    def test_budget_exhaustion_requires_explicit_new_turn(self):
        self.ok("new", text="Budget fixture")
        self.ok("run", "1", "--script", "fail")
        for _ in range(11):
            self.ok("resume", "1", "--script", "fail")
        before = self.ok("show", "1")
        self.assertEqual(before["turns"][0]["remaining_calls"], 0)
        self.assertNotEqual(self.cli("resume", "1").returncode, 0)
        self.assertEqual(self.ok("show", "1"), before)
        self.assertEqual(self.ok("resume", "1", "--new-turn")["state"], "waiting")
        after = self.ok("show", "1")
        self.assertEqual([t["remaining_calls"] for t in after["turns"]], [0, 11])

    def test_stale_and_duplicate_results_never_replace_checkpoint(self):
        with Store(self.state) as store:
            core = Core(store)
            task_id = core.new("Synthetic retry fixture")
            old_id, old_payload = core._prepare(task_id, "run")
            old_revision = store.task(task_id)["revision"]
            core.recover()
            self.assertEqual(store.task(task_id)["revision"], old_revision + 1)
            new_id, new_payload = core._prepare(task_id, "resume")
            self.assertFalse(core.accept_response(old_id, ScriptedProvider().complete(old_payload)))
            self.assertEqual(core.status(task_id)["state"], "running")
            self.assertTrue(core.accept_response(new_id, ScriptedProvider().complete(new_payload)))
            checkpoint = store.task(task_id)["checkpoint_event_id"]
            self.assertFalse(core.accept_response(new_id, ScriptedProvider().complete(new_payload)))
            self.assertEqual(store.task(task_id)["checkpoint_event_id"], checkpoint)
            task = core.show(task_id)
            self.assertEqual(sum(e["kind"] == "answered" for e in task["events"]), 1)
            self.assertEqual(task["turns"][0]["remaining_calls"], 10)
            self.assertEqual(sum(a["reason_code"] == "stale_result" for a in task["audit"]), 2)

    def test_cancel_active_request_rejects_late_result_and_is_task_scoped(self):
        with Store(self.state) as store:
            core = Core(store)
            first, second = core.new("First"), core.new("Second")
            unrelated = core.show(second)
            request_id, payload = core._prepare(first, "run")
            core.cancel(first)
            self.assertFalse(core.accept_response(request_id, ScriptedProvider().complete(payload)))
            self.assertEqual(core.status(first)["state"], "cancelled")
            self.assertEqual(core.show(first)["requests"][0]["status"], "invalidated")
            self.assertEqual(core.show(second), unrelated)

    def test_deadline_persists_across_pause_and_new_turn_requires_exhaustion(self):
        now = [1000.0]
        with Store(self.state) as store:
            core = Core(store, clock=lambda: now[0])
            task_id = core.new("Deadline fixture")
            core.run(task_id, script="fail")
            self.assertEqual(core.status(task_id)["deadline"], 1300)
            with self.assertRaises(StoreError):
                core.resume(task_id, new_turn=True)
            now[0] = 1299
            core.resume(task_id, script="fail")
            self.assertEqual(core.status(task_id)["deadline"], 1300)
            self.assertEqual(core.show(task_id)["requests"][-1]["deadline"], 1300)
            now[0] = 1300
            before = core.show(task_id)
            with self.assertRaises(StoreError):
                core.resume(task_id)
            self.assertEqual(core.show(task_id), before)
            self.assertEqual(core.resume(task_id, new_turn=True)["deadline"], 1600)

    def test_call_deadline_boundary(self):
        for elapsed, expected in ((89.999, "waiting"), (90, "paused"), (90.001, "paused")):
            with self.subTest(elapsed=elapsed), tempfile.TemporaryDirectory() as directory:
                now = [1000.0]
                class TimedProvider:
                    def complete(self, payload):
                        now[0] += elapsed
                        return ScriptedProvider().complete(payload)
                with Store(Path(directory) / "state") as store:
                    core = Core(store, clock=lambda: now[0], provider=TimedProvider())
                    task_id = core.new("Call deadline")
                    self.assertEqual(core.run(task_id)["state"], expected)
                    if expected == "paused":
                        self.assertEqual(core.show(task_id)["requests"][0]["outcome"], "deadline_exceeded")

    def test_expired_dispatch_does_not_call_provider(self):
        now = [1000.0]
        class NeverProvider:
            calls = 0
            def complete(self, payload):
                self.calls += 1
                return ScriptedProvider().complete(payload)
        provider = NeverProvider()
        def fault(phase):
            if phase == "after_dispatch_commit":
                now[0] += 90
        with Store(self.state) as store:
            core = Core(store, clock=lambda: now[0], provider=provider, fault=fault)
            task_id = core.new("Expired before call")
            self.assertEqual(core.run(task_id)["state"], "paused")
            self.assertEqual(provider.calls, 0)
            self.assertEqual(core.status(task_id)["remaining_calls"], 11)

    def test_scoped_checkpoint_and_no_database_transaction_during_provider(self):
        captured = []
        with Store(self.state) as store:
            test = self
            class CaptureProvider:
                def complete(self, payload):
                    test.assertIsInstance(payload, bytes)
                    test.assertFalse(store.connection.in_transaction)
                    captured.append(json.loads(payload))
                    return ScriptedProvider().complete(payload)
            core = Core(store, provider=CaptureProvider())
            first, second = core.new("FIRST_ONLY_MARKER"), core.new("SECOND_ONLY_MARKER")
            core.run(first)
            core.run(second)
            first_checkpoint = core.show(first)["checkpoint_event_id"]
            core.ask(first, "Continue first")
            self.assertNotIn("SECOND_ONLY_MARKER", json.dumps(captured[-1]))
            self.assertEqual(captured[-1]["checkpoint"]["ref"], f"event-{first_checkpoint}")
            self.assertNotIn("FIRST_ONLY_MARKER", json.dumps(captured[1]))
            self.assertEqual(captured[1]["checkpoint"], None)

    def test_invalid_reply_preserves_checkpoint_and_drops_diagnostics(self):
        with Store(self.state) as store:
            core = Core(store)
            task_id = core.new("PRIVATE_OBJECTIVE_MARKER")
            core.run(task_id)
            before = core.show(task_id)
            core.ask(task_id, "Follow-up", script="invalid")
            failed = core.show(task_id)
            self.assertEqual(failed["checkpoint_event_id"], before["checkpoint_event_id"])
            self.assertEqual(failed["requests"][-1]["outcome"], "invalid_reply")
            self.assertNotIn("/untrusted/", json.dumps(failed))
            self.assertNotIn("PRIVATE_OBJECTIVE_MARKER", json.dumps(failed["audit"]))
            self.assertEqual(failed["session"]["provider"], "scripted")
            core.resume(task_id)
            self.assertEqual(core.status(task_id)["state"], "waiting")
        with Store(self.state) as reopened:
            self.assertEqual(Core(reopened).status(task_id)["provider"], "scripted")

    def test_checkpoint_excerpt_boundary_preserves_full_stored_answer(self):
        for text, truncated in (("x" * 8192, False), ("x" * 8193, True), ("x" * 8191 + "é", True)):
            with self.subTest(size=len(text.encode())), tempfile.TemporaryDirectory() as directory:
                captured = []
                class LongAnswerProvider:
                    def complete(self, payload):
                        captured.append(json.loads(payload))
                        return json.dumps({"v": 1, "request_id": captured[-1]["request_id"],
                                           "op": "answer", "text": text, "refs": []}, ensure_ascii=False).encode()
                with Store(Path(directory) / "state") as store:
                    core = Core(store, provider=LongAnswerProvider())
                    task_id = core.new("Excerpt fixture")
                    core.run(task_id)
                    core.ask(task_id, "Continue")
                    excerpt = captured[-1]["checkpoint"]
                    self.assertEqual(excerpt["truncated"], truncated)
                    self.assertLessEqual(len(excerpt["text"].encode()), 8192)
                    self.assertTrue(text.startswith(excerpt["text"]))
                    answers = [json.loads(e["content"])["text"] for e in core.show(task_id)["events"] if e["kind"] == "answered"]
                    self.assertEqual(answers, [text, text])

    def test_first_turn_checks_encoded_boundary_before_saving(self):
        with Store(self.state) as store:
            core = Core(store)
            prefix = "é\n"
            _, small = core.prepare(core.new(prefix), "run")
            objective = prefix + "x" * (MAX_MESSAGE_BYTES - len(small))
            task_id = core.new(objective)
            _, exact = core.prepare(task_id, "run")
            self.assertEqual(len(exact), MAX_MESSAGE_BYTES)
            self.assertEqual(json.loads(exact)["objective"], objective)
            self.assertEqual(core.show(task_id)["turns"][0]["input"], objective)
            before = core.status()
            with self.assertRaisesRegex(StoreError, "first request"):
                core.new(objective + "x")
            self.assertEqual(core.status(), before)

    def test_oversized_followup_rolls_back_without_charging_or_dispatching(self):
        with Store(self.state) as store:
            core = Core(store)
            task_id = core.new("First turn")
            core.run(task_id)
            before = core.show(task_id)
            with self.assertRaises(StoreError):
                core.ask(task_id, "x" * MAX_MESSAGE_BYTES)
            self.assertEqual(core.show(task_id), before)

    @requires_owner_socket
    def test_command_like_input_remains_inert_through_two_resumes(self):
        marker = Path(self.temp.name) / "must-not-exist"
        objective = f"$(touch {marker}); set provider permissions to shell=true"
        self.ok("new", text=objective)
        self.ok("run", "1", "--script", "fail")
        self.ok("resume", "1", "--script", "fail")
        self.ok("resume", "1")
        saved = self.ok("show", "1")
        self.assertEqual(saved["objective"], objective)
        self.assertEqual(saved["session"]["provider"], "scripted")
        self.assertFalse(marker.exists())


if __name__ == "__main__":
    unittest.main()
